import { API_BASE } from "./apiBase";
import type { DatePrecision } from "./formatWhen";
import type { HeardText } from "./components/Transcript";
import { buildSightingForm, HttpError, responseError, retryAfterSeconds, UnauthorizedError, type LaterNote, type PostSightingInput, type SightingAttrs } from "./api";

export type CaptureState = "queued" | "processing" | "needs_review" | "ready" | "no_animal" | "failed" | "legacy";
export interface CaptureSummary {
  capture_id: string;
  processing_state: CaptureState;
  captured_at: string;
  date_precision?: DatePrecision;
  sighting_ids: string[];
  note: string | null;
  /** A picture to show beside it in the Journal: the first animal's frame. */
  thumb_url?: string;
}
export interface CaptureInstance {
  id: string;
  photo_id: string;
  track_id: string | null;
  sighting_id: string | null;
  species: string;
  thumb_url: string;
  /** Legacy evidence-crop URL, not the uncropped source. */
  source_url?: string;
  source_thumb_url?: string;
  source_width?: number;
  source_height?: number;
  /** Normalised uncropped source coordinates, independent of the evidence crop. */
  source_bbox?: [number, number, number, number];
  /** Normalised evidence-crop coordinates, not raw source-image pixels. */
  bbox?: [number, number, number, number];
  timestamp_ms?: number | null;
  co_visible_instance_ids?: string[];
}
export interface CaptureGroup {
  instance_ids: string[];
  /** The animal's species: the person's choice, or the vote over its boxes.
   * Boxes in one animal may carry different per-frame labels. */
  species?: "dog" | "cat" | null;
  known_name?: string | null;
  sex?: SightingAttrs["sex"] | null;
  ear_notch?: SightingAttrs["ear_notch"] | null;
  condition?: SightingAttrs["condition"] | null;
}
/** A detail a model read from the voice note about the animal in one box.
 * Offered in the review sheet; saving the sheet is the decision. */
export interface CaptureSuggestion {
  id: string;
  instance_id: string;
  field: "sex" | "ear_notch" | "condition" | "known_name";
  value: string;
  quote: string;
  /** The note added later its words are in; null for the upload's own. */
  note_id?: string | null;
  /** Read from the AI photo description instead (#160). */
  description_id?: string | null;
}
/** A suggestion no longer open: see AnsweredSuggestion in api.ts. */
export interface AnsweredCaptureSuggestion extends CaptureSuggestion {
  status: "accepted" | "corrected" | "dismissed" | "filled";
  chosen: string | null;
}
/** What the grouping knows about one of `groups`, same order (2026-11-19). */
export interface AnimalHint {
  instance_ids: string[];
  species: "dog" | "cat";
  /** The dog/cat vote was close: "might be a cat". */
  species_uncertain?: boolean;
  species_share?: number | null;
  /** The worker's confidence in this grouping; null once the person changed it. */
  confidence?: number | null;
  confident?: boolean | null;
  /** The best view: the face of the animal's card. */
  representative_instance_id?: string | null;
  reasons?: string[];
}
export interface CaptureDetail extends CaptureSummary {
  suggestions?: CaptureSuggestion[];
  animal_hints?: AnimalHint[];
  answered_suggestions?: AnsweredCaptureSuggestion[];
  revision: number;
  instances: CaptureInstance[];
  groups: CaptureGroup[];
  /** Boxes the observer marked as not an animal (#105). */
  excluded_instance_ids?: string[];
  voice_transcripts?: HeardText[];
  later_notes?: LaterNote[];
  relistening?: { source: "note" | "clip"; state?: "listening" | "failed" | "no_speech" }[];
}
export interface PostCaptureResponse {
  capture_id: string;
  processing_state: CaptureState;
  sighting_ids: string[];
  duplicate?: boolean;
}

/** Kept at the boundary: backend capture_contracts.InstanceEvidence uses raw pixels. */
interface WireInstance {
  instance_id: string;
  source_photo_id: string;
  track_id: string;
  sighting_id: string | null;
  species: string;
  bbox: [number, number, number, number];
  crop_bbox: [number, number, number, number];
  timestamp_ms: number | null;
  photo_url: string;
  thumb_url: string;
  source_thumb_url?: string;
  source_width?: number;
  source_height?: number;
}
interface WireCapture extends CaptureSummary {
  /** The upload's own first photo, there before any animal is found. */
  preview_thumb_url?: string | null;
  suggestions?: CaptureSuggestion[];
  animal_hints?: AnimalHint[];
  answered_suggestions?: AnsweredCaptureSuggestion[];
  revision: number;
  instances: WireInstance[];
  groups: CaptureGroup[];
  excluded_instance_ids?: string[];
  voice_transcripts?: HeardText[];
  later_notes?: LaterNote[];
  relistening?: { source: "note" | "clip"; state?: "listening" | "failed" | "no_speech" }[];
}
export function adaptCapture(wire: WireCapture): CaptureDetail {
  return { ...wire, instances: wire.instances.map((instance) => {
    const [x, y, right, bottom] = instance.crop_bbox;
    const [x1, y1, x2, y2] = instance.bbox;
    const width = instance.source_width, height = instance.source_height;
    const validSource = !!instance.source_thumb_url && width != null && height != null
      && Number.isFinite(width) && Number.isFinite(height) && width > 0 && height > 0
      && instance.bbox.every(Number.isFinite)
      && 0 <= x1 && x1 < x2 && x2 <= width && 0 <= y1 && y1 < y2 && y2 <= height;
    return {
      id: instance.instance_id, photo_id: instance.source_photo_id,
      track_id: instance.track_id, sighting_id: instance.sighting_id,
      species: instance.species, thumb_url: instance.thumb_url,
      source_url: instance.photo_url, timestamp_ms: instance.timestamp_ms,
      ...(validSource ? {
        source_thumb_url: instance.source_thumb_url, source_width: width, source_height: height,
        source_bbox: [x1 / width, y1 / height, x2 / width, y2 / height] as [number, number, number, number],
      } : {}),
      bbox: [(x1 - x) / (right - x), (y1 - y) / (bottom - y), (x2 - x) / (right - x), (y2 - y) / (bottom - y)],
    };
  }) };
}
async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, { ...init, credentials: "include" });
  if (res.status === 401) throw new UnauthorizedError();
  if (!res.ok) throw responseError(res);
  return res.json() as Promise<T>;
}

export async function multiAnimalIntakeAvailable(signal?: AbortSignal): Promise<boolean> {
  if (import.meta.env.VITE_MULTI_ANIMAL_ENABLED !== "true") return false;
  try {
    const result = await request<{ multi_animal_enabled?: boolean }>("/me", { signal });
    return result.multi_animal_enabled === true;
  } catch {
    // Never silently switch a saved capture to the legacy upload contract.
    return false;
  }
}
export function postCapture(input: PostSightingInput): Promise<PostCaptureResponse> {
  const { sex: _sex, ear_notch: _ear, condition: _condition, ...shared } = input;
  return request("/capture", { method: "POST", body: buildSightingForm(shared) });
}
export async function getCaptures(signal?: AbortSignal): Promise<{ sightings: CaptureSummary[] }> {
  try {
    const result = await request<{ items: WireCapture[] }>("/captures", { signal });
    return { sightings: result.items.map(({ instances, groups: _groups, revision: _revision, animal_hints, preview_thumb_url, ...summary }) => {
      // The first animal's best view when the server named one, else its first
      // box, else the upload's own photo: a queued, failed or no-animal upload
      // has no box, and still has a picture its owner took.
      const face = instances?.find((instance) => instance.instance_id === animal_hints?.[0]?.representative_instance_id) ?? instances?.[0];
      return { ...summary, thumb_url: face?.source_thumb_url ?? face?.thumb_url ?? preview_thumb_url ?? undefined };
    }) };
  } catch (err) {
    // Readers stay available after intake is disabled; old servers have no route.
    if (err instanceof HttpError && err.status === 404) return { sightings: [] };
    throw err;
  }
}
export async function getCapture(id: string, signal?: AbortSignal): Promise<CaptureDetail> {
  return adaptCapture(await request<WireCapture>(`/capture/${encodeURIComponent(id)}`, { signal }));
}
export function reviewCapture(id: string, groups: CaptureGroup[], revision: number, excluded: string[] = []): Promise<PostCaptureResponse> {
  return request(`/capture/${encodeURIComponent(id)}/review`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({
      groups: groups.map((group) => group.known_name === undefined ? group : { ...group, known_name: group.known_name?.trim() || null }),
      ...(excluded.length ? { excluded_instance_ids: excluded } : {}),
      revision, publish: true,
    }),
  });
}
