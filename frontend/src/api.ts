// Typed fetch wrappers for the IndieDex API. Always send credentials so the
// httpOnly session cookie set by /auth/magic-link/consume is included.

import type { DatePrecision } from "./formatWhen";
import { API_BASE } from "./apiBase";
import { coarsenPlaceBias } from "./precision";
import { requestConsent } from "./consentEvents";
import { speciesNoun, speciesWithArticle } from "./species";

// "exif" is a camera-roll import: coordinates read out of the file rather than
// observed live. It exists as its own value because "device_gps" would claim an
// accuracy we don't have and "pin" would claim a human placed it on a map --
// and `resolve_sighting` filters candidates on a 1km radius, so where a
// sighting claims to be is load-bearing for re-identification.
export type GeoSource = "device_gps" | "pin" | "none" | "exif";
export type Sex = "male" | "female" | "unsure";
export type EarNotch = "none" | "left" | "right" | "unsure";
export type Condition = "healthy" | "injured" | "unsure";

export interface Photo {
  url: string;
  thumb_url: string;
}

export interface SightingAttrs {
  note?: string;
  sex?: Sex;
  ear_notch?: EarNotch;
  condition?: Condition;
}

/** Where a sighting stands with the shared surfaces. `pending` means someone
 * reported it and no moderator has looked yet; `rejected` means one has.
 * `valid` is necessary but not sufficient to appear on /map, /dogs and
 * /proposals -- a sighting also has to clear the animal predicate
 * (animal_override, or animal_confidence >= animal_confidence_min). All of
 * them stay in your own dex, because it is your photograph. */
export type ReviewStatus = "valid" | "pending" | "rejected";
export type ProcessingState = "legacy" | "queued" | "processing" | "ready" | "no_animal" | "failed";

export type SuggestedField = "sex" | "ear_notch" | "condition" | "known_name";

export interface Suggestion {
  id: string;
  field: SuggestedField;
  value: string;
  /** The words in the note that prompted it, in the note's own language. */
  quote: string;
  /** The note added later those words are in (#156); null for the upload's own note or clip. */
  note_id?: string | null;
  /** Set when read from the AI photo description instead of a note (#160): its words are in that. */
  description_id?: string | null;
}

/** An AI-written line about the animal in a sighting with nothing noted (#160).
 * Only ever its observer's to see. `open` until they use, edit or dismiss it;
 * `describing` (no text yet) while the model is still looking. */
export type PhotoDescription =
  | { id: string; text: string; status: "open" | "accepted" | "edited" }
  | { id: string; text: null; status: "describing" };

/** A suggestion that is no longer open. `accepted` and `filled` (never answered, but the field
 * holds the suggested value) are "used": what it suggested is saved. `corrected` and `dismissed`
 * were wrong, so nothing marks them. `chosen` is what the field was set to. */
export interface AnsweredSuggestion extends Suggestion {
  status: "accepted" | "corrected" | "dismissed" | "filled";
  chosen: string | null;
}

export const isUsed = (a: AnsweredSuggestion) => a.status === "accepted" || a.status === "filled";

/** A voice note added after the upload (#156), and how far along it is:
 * on the GPU worker's whisper, then read by the model for details. */
export interface LaterNote {
  id: string;
  /** The animal it was recorded about; null when added to a whole capture. */
  sighting_id?: string | null;
  added_at: string;
  audio_url: string;
  state: "transcribing" | "reading" | "done" | "no_speech" | "failed";
}

/** Still being worked on, so worth checking back for. */
export const notePending = (n: LaterNote) => n.state === "transcribing" || n.state === "reading";

export interface Sighting {
  id: string;
  capture_id?: string | null;
  /** The capture has per-animal details to edit. False for a /sighting
   * upload, whose capture is a stand-in with no animals in it. */
  details_editable?: boolean;
  species?: "dog" | "cat" | null;
  captured_at: string;
  /** Older servers omit it: exact. */
  date_precision?: DatePrecision;
  processing_state?: ProcessingState;
  /** Present on /dex only, so you can be told when one of yours has been taken
   * off the shared map rather than wondering why nobody can see it. */
  review_status?: ReviewStatus;
  lat: number | null;
  lng: number | null;
  geo_accuracy_m: number | null;
  attrs: SightingAttrs;
  photos: Photo[];
  /** Present on /dex only. The voice note recorded with it, to play back. */
  audio_url?: string | null;
  /** Present on /dex only. What the GPU worker heard in the voice note or the
   * clip's sound, shown with the words behind each suggestion marked (#112). */
  voice_transcripts?: {
    source: "note" | "clip"; language: string; text: string; english?: string | null;
    /** Set for a note added later (#156). */
    note_id?: string | null; added_at?: string | null; audio_url?: string | null;
    /** The transcript, and the language to offer "Redo in" (#169), if any. */
    id?: string | null; redo_language?: string | null;
    /** Transcribed again, and not yet read for details (#169). */
    reading?: boolean;
  }[];
  /** Present on /dex only. The upload's own note or clip, being transcribed again (#169). */
  relistening?: { source: "note" | "clip"; state?: "listening" | "failed" | "no_speech" }[];
  /** Present on /dex only. Notes added after the upload, oldest first (#156). */
  later_notes?: LaterNote[];
  /** Present on /dex only. The animal this sighting has been recognised as, or
   * null while nobody has matched it. The number is the one on their card. */
  individual?: { id: string; number: number; name: string | null } | null;
  /** Present on /dex only. The neighbourhood, in words ("Indiranagar,
   * Bengaluru"); null until the server has looked it up, or with no GPS. */
  place?: string | null;
  /** Present on /dex only, for your own sightings with nothing noted (#160). */
  photo_description?: PhotoDescription | null;
  /** Present on /dex only. Details a model read from the voice note, for
   * blank details only. Nothing is saved until the observer picks an option. */
  suggestions?: Suggestion[];
  /** Present on /dex only. A multi-animal capture's open suggestions for this
   * animal: answered in its details sheet, listed here to highlight and to
   * point there. */
  review_suggestions?: Suggestion[];
  /** Present on /dex only, beside the open lists above (which stay open-only): the ones already
   * answered, so the transcript can keep marking where a saved detail came from. */
  answered_suggestions?: AnsweredSuggestion[];
  /** Present on /dex only. Offered to the team for the daily X post. */
  shared_with_team?: boolean;
  /** Present on /dex only. Whether this appears on the shared map at all. */
  on_map?: boolean;
  /** Why it does not: a person reported it, a moderator hid it, or the
   * detector found no animal in the frame. */
  /** `checking`: not screened yet; `held`: screening is waiting for a
   * moderator (#181). Either way only its owner can see it. */
  off_map_reason?: "reported" | "hidden" | "no_animal" | "checking" | "held" | null;
}

export interface DexResponse {
  sightings: Sighting[];
}

/** The subset of a sighting the map actually renders. `/dex` and `/map` return
 * different payloads -- the grid needs full-resolution originals, the map needs
 * thumbnails and nothing else -- so `DogMap` is typed on what it reads rather
 * than on either response. */
export interface MappableSighting {
  id: string;
  processing_state?: ProcessingState;
  /** For someone else's sighting, only the start of its `day`: never show it
   * as a time. */
  captured_at: string;
  /** `YYYY-MM-DD`, set when the day is all the server will say: everyone
   * else's sightings. Null on your own; absent on /dex and older servers. */
  day?: string | null;
  /** Older servers omit it: exact. */
  date_precision?: DatePrecision;
  lat: number | null;
  lng: number | null;
  attrs: SightingAttrs;
  photos: { thumb_url: string }[];
  species?: "dog" | "cat" | null;
  /** Absent on /dex responses, where every sighting is the viewer's. */
  observer?: string;
  mine?: boolean;
  /** What the coordinate above actually means. "exact" for animals you
   * photographed; "area" for everyone else's, where the server has collapsed
   * the point to the centre of a `cell_m`-wide grid cell. Absent on /dex,
   * where every sighting is your own and therefore exact.
   *
   * The map must not draw an "area" point as a pin: the cell centre is the one
   * place in the cell the dog demonstrably is not. */
  precision?: Precision;
  cell_m?: number | null;
}

export type Precision = "exact" | "area" | "none";

export interface MapSighting extends MappableSighting {
  /** Null for another observer's sighting: a 6 m accuracy beside a
   * kilometre-wide cell is a contradiction, and the sharper of the two is the
   * one a reader would believe. */
  geo_accuracy_m: number | null;
  observer: string;
  mine: boolean;
  precision: Precision;
  cell_m: number | null;
}

export interface MapResponse {
  sightings: MapSighting[];
}

/** Everyone's sightings, not just the viewer's. One request serves both sides
 * of the Mine/Everyone toggle: each sighting carries `mine`, so the toggle is a
 * filter over what we already have rather than another round trip. */
export async function getMap(signal?: AbortSignal): Promise<MapResponse> {
  const res = await fetch(`${API_BASE}/map`, { credentials: "include", signal });
  return handle<MapResponse>(res);
}

/** A sighting nobody has matched to an animal yet. Someone else's carries the
 * day and its grid cell, never a time or an exact place. */
export interface UnmatchedSighting {
  mine: boolean;
  observer: string | null;
  day: string;
  date_precision?: DatePrecision;
  species: "dog" | "cat" | null;
  thumb_url: string | null;
  lat: number;
  lng: number;
  precision: Precision;
  cell_m: number | null;
  place: string | null;
}

/** All of them the viewer may see. What is near is decided on the device, so
 * the request never says where the person is. */
export async function getUnmatched(): Promise<{ sightings: UnmatchedSighting[] }> {
  const res = await fetch(`${API_BASE}/unmatched`, { credentials: "include" });
  return handle(res);
}

export interface PhotoMetadata {
  captured_at_local: string | null;
  utc_offset_minutes: number | null;
  lat: number | null;
  lng: number | null;
  has_date: boolean;
  has_location: boolean;
}

export const NO_METADATA: PhotoMetadata = {
  captured_at_local: null,
  utc_offset_minutes: null,
  lat: null,
  lng: null,
  has_date: false,
  has_location: false,
};

/** Bytes of the file to send for the EXIF preflight. EXIF's APP1 segment is
 * capped at 64KB by the spec and sits at the front of the file, so this always
 * contains it -- and the preflight costs a slice instead of a second upload of
 * a 4MB photo. Kept in sync with MAX_HEAD_BYTES in
 * backend/app/routes/photo_metadata.py. */
export const EXIF_HEAD_BYTES = 131_072;

/** The same question as readPhotoMetadata, but it throws when it could not be
 * asked. "The file says nothing" and "there was no signal" need different
 * handling when a hundred photos are read at once. */
export async function fetchPhotoMetadata(file: Blob): Promise<PhotoMetadata> {
  const form = new FormData();
  form.append("head", file.slice(0, EXIF_HEAD_BYTES), "head.jpg");
  const res = await fetch(`${API_BASE}/photo/metadata`, {
    method: "POST",
    credentials: "include",
    body: form,
  });
  return handle<PhotoMetadata>(res);
}

/** Ask the server what a camera-roll photo already knows about itself.
 *
 * Resolves to NO_METADATA rather than rejecting when the call fails: the
 * IndexedDB queue exists because the network is unreliable on the street, and a
 * failed preflight should fall through to asking the person, not strand them
 * mid-import. A 401 is the exception -- an expired session needs surfacing, or
 * the user picks photos into a void.
 */
export async function readPhotoMetadata(file: Blob): Promise<PhotoMetadata> {
  try {
    return await fetchPhotoMetadata(file);
  } catch (err) {
    if (err instanceof UnauthorizedError) throw err;
    if (err instanceof HttpError && err.status === 428) throw err;
    return NO_METADATA;
  }
}

export interface PostSightingInput {
  /** Identifies the capture, not the attempt. Minted once when the sighting is
   * queued and resent unchanged on every retry, so the server can recognise a
   * repeat of a request that already landed. Without it a lost *response* --
   * ordinary on mobile data mid-upload -- makes the queue post the same capture
   * again and the server create a second sighting. */
  client_token?: string;
  photos?: Blob[];
  video?: Blob;
  /** A spoken note recorded with photos. Never sent with a clip, whose own
   * sound is its note. */
  audio?: Blob;
  /** The language picked on the recorder for this note (#167). Left out, the
   * observer's usual language is the hint. */
  note_language?: NoteLanguage;
  /** The usual language the app showed when the note was recorded: a hint,
   * and kept if the server has none yet (its own save may have failed). */
  usual_language?: NoteLanguage;
  lat?: number;
  lng?: number;
  geo_accuracy_m?: number;
  geo_source: GeoSource;
  captured_at: string;
  /** Older servers omit it: exact. */
  date_precision?: DatePrecision;
  reported_at?: string;
  note?: string;
  sex?: Sex;
  ear_notch?: EarNotch;
  condition?: Condition;
  /** Offer this sighting to the Namma Indies team for the daily @nammaindies
   * post. Only sent when ticked; the server ignores it without consent. */
  share_with_team?: boolean;
}

export interface PostSightingResponse {
  sighting_id: string;
  processing_state?: ProcessingState;
  photo_ids: string[];
  /** True when the server recognised this as a repeat and returned the
   * sighting the first attempt created, rather than making another. */
  duplicate?: boolean;
}

export class UnauthorizedError extends Error {
  constructor() {
    super("unauthorized");
  }
}

// Carries the HTTP status as a real field rather than embedding it in the
// message string, so callers (queue.ts's failure classification) don't have
// to regex-parse prose that could change independently of this file.
export class HttpError extends Error {
  constructor(public status: number, public retryAfterS: number | null = null) {
    super(`request failed: ${status}`);
  }
}

export function retryAfterSeconds(res: Response): number | null {
  const raw = res.headers?.get("Retry-After");
  if (!raw) return null;
  const seconds = /^\d+$/.test(raw) ? Number(raw) : (Date.parse(raw) - Date.now()) / 1000;
  return Number.isFinite(seconds) ? Math.min(86400, Math.max(1, Math.ceil(seconds))) : null;
}

/** Shared by both upload contracts and ordinary API calls. */
export function responseError(res: Response): HttpError {
  if (res.status === 428) requestConsent();
  return new HttpError(res.status, retryAfterSeconds(res));
}

async function handle<T>(res: Response): Promise<T> {
  if (res.status === 401) throw new UnauthorizedError();
  if (!res.ok) throw responseError(res);
  return (await res.json()) as T;
}

export async function getDex(signal?: AbortSignal): Promise<DexResponse> {
  const res = await fetch(`${API_BASE}/dex`, { credentials: "include", signal });
  return handle<DexResponse>(res);
}

function audioExtension(type: string): string {
  const base = type.split(";")[0];
  if (base === "audio/webm") return "webm";
  if (base === "audio/ogg") return "ogg";
  return "m4a";
}

/** Add a voice note to your own sighting (it is about that animal) or to a
 * whole capture from its details sheet (#156). 409 when it already has as
 * many as it can take, 429 when you have added a lot in the last hour. */
export async function addVoiceNote(
  target: { sightingId: string } | { captureId: string },
  note: Blob,
  /** The recording's own id: a retry of the same one gets the note it already made. */
  clientToken: string,
  /** The language picked for this note on the recorder, if any (#167). */
  noteLanguage?: NoteLanguage | null,
  /** The usual language shown when it was recorded, if answered. */
  usualLanguage?: NoteLanguage | null,
): Promise<{ note_id: string; duplicate?: boolean }> {
  const path = "sightingId" in target
    ? `/sighting/${encodeURIComponent(target.sightingId)}/voice-note`
    : `/capture/${encodeURIComponent(target.captureId)}/voice-note`;
  const form = new FormData();
  form.append("audio", note, `note.${audioExtension(note.type)}`);
  form.append("client_token", clientToken);
  if (noteLanguage) form.append("note_language", noteLanguage);
  if (usualLanguage) form.append("usual_language", usualLanguage);
  const res = await fetch(`${API_BASE}${path}`, { method: "POST", credentials: "include", body: form });
  return handle(res);
}

/** Delete a note you added later, for good: its recording, its words and the
 * suggestions read from it. Details already filled in from it stay (#158). */
export async function deleteVoiceNote(noteId: string): Promise<void> {
  const res = await fetch(`${API_BASE}/voice-note/${encodeURIComponent(noteId)}`, { method: "DELETE", credentials: "include" });
  if (res.status === 401) throw new UnauthorizedError();
  if (!res.ok && res.status !== 404) throw responseError(res);   // already gone is gone
}

/** The signed-in account, and whether it is scheduled for deletion (#179). */
export interface Account {
  status: "active" | "pending_deletion";
  purge_after: string | null;
  can_cancel: boolean;
  has_email: boolean;
  grace_days: number;
  /** Banned by a moderator (#180): the app is closed to them, but deleting is not. */
  suspended?: boolean;
  counts: { uploads: number; sightings: number; voice_notes: number };
}

/** Reachable while deletion is pending, unlike everything else (403 there). */
export async function getAccount(): Promise<Account> {
  return handle(await fetch(`${API_BASE}/account`, { credentials: "include" }));
}

export async function requestAccountDeletion(): Promise<Account> {
  return handle(await sendJson("/account/delete", "POST", { confirm: "delete" }));
}

export async function cancelAccountDeletion(): Promise<Account> {
  return handle(await sendJson("/account/delete/cancel", "POST", {}));
}

/** What every other endpoint answers while the account is scheduled for deletion or suspended. */
export function isAccountRestricted(err: unknown): boolean {
  return err instanceof HttpError && err.status === 403;
}

/** Block whoever logged this sighting (#180). Both ways, silently. */
export async function blockSighting(sightingId: string): Promise<void> {
  await handle(await sendJson(`/sighting/${encodeURIComponent(sightingId)}/block`, "POST"));
}

export interface Block { id: string; name: string; created_at: string }

export async function getBlocks(): Promise<{ blocks: Block[] }> {
  return handle(await fetch(`${API_BASE}/blocks`, { credentials: "include" }));
}

export async function unblock(blockId: string): Promise<void> {
  const res = await fetch(`${API_BASE}/blocks/${encodeURIComponent(blockId)}`, { method: "DELETE", credentials: "include" });
  if (res.status === 401) throw new UnauthorizedError();
  if (!res.ok && res.status !== 404) throw responseError(res);
}

/** A moderator's ban (#180): hides everything they logged from everyone. */
export async function banObserver(observerId: string, reason: string): Promise<void> {
  await handleWithDetail(await sendJson(`/moderation/observer/${encodeURIComponent(observerId)}/ban`, "POST", { reason }));
}

export async function unbanObserver(observerId: string, reason: string): Promise<void> {
  await handleWithDetail(await sendJson(`/moderation/observer/${encodeURIComponent(observerId)}/unban`, "POST", { reason }));
}

/** Delete an upload: the photo or clip, every animal in it, its notes (#54). */
export async function deleteCapture(captureId: string): Promise<void> {
  const res = await fetch(`${API_BASE}/capture/${encodeURIComponent(captureId)}`, { method: "DELETE", credentials: "include" });
  if (res.status === 401) throw new UnauthorizedError();
  if (!res.ok && res.status !== 404) throw responseError(res);   // already gone is gone
}

/** Remove one animal from an upload that has others in it (#54). */
export async function deleteSighting(sightingId: string): Promise<void> {
  const res = await fetch(`${API_BASE}/sighting/${encodeURIComponent(sightingId)}`, { method: "DELETE", credentials: "include" });
  if (res.status === 401) throw new UnauthorizedError();
  if (!res.ok && res.status !== 404) throw responseError(res);
}

/** The observer's answer to an AI photo description. */
export async function decideDescription(
  id: string,
  decision: { verdict: "use" } | { verdict: "edit"; text: string } | { verdict: "dismiss" },
): Promise<{ status: "accepted" | "edited" | "dismissed"; text: string | null }> {
  const res = await fetch(`${API_BASE}/description/${encodeURIComponent(id)}`, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(decision),
  });
  return handle(res);
}

/** Transcribe one recording again in the language given, once (#169). 503
 * while the worker cannot honour a language yet; 409 if already redone. */
export async function redoTranscript(id: string, language: string): Promise<void> {
  const res = await fetch(`${API_BASE}/voice-transcript/${encodeURIComponent(id)}/redo`, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ language }),
  });
  if (res.status === 401) throw new UnauthorizedError();
  if (!res.ok) throw responseError(res);
}

/** The observer's answer to a suggestion: the option they tapped, or no. */
export async function decideSuggestion(
  id: string,
  decision: { verdict: "choose"; value: string } | { verdict: "dismiss" },
): Promise<{ status: "accepted" | "corrected" | "dismissed" }> {
  const res = await fetch(`${API_BASE}/suggestion/${encodeURIComponent(id)}`, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(decision),
  });
  return handle(res);
}

export function buildSightingForm(input: PostSightingInput): FormData {
  const form = new FormData();
  if (input.video) {
    form.append("video", input.video, "clip.mp4");
  } else {
    (input.photos ?? []).forEach((p, i) => form.append("photos", p, `photo-${i}.jpg`));
    if (input.audio) form.append("audio", input.audio, `note.${audioExtension(input.audio.type)}`);
    if (input.audio && input.note_language) form.append("note_language", input.note_language);

  }
  if (input.lat !== undefined) form.append("lat", String(input.lat));
  if (input.lng !== undefined) form.append("lng", String(input.lng));
  if (input.geo_accuracy_m !== undefined)
    form.append("geo_accuracy_m", String(input.geo_accuracy_m));
  if (input.client_token) form.append("client_token", input.client_token);
  // With a note or a clip alike: a clip's sound is transcribed with it as the hint.
  if (input.usual_language) form.append("usual_language", input.usual_language);
  form.append("geo_source", input.geo_source);
  form.append("captured_at", input.captured_at);
  if (input.date_precision && input.date_precision !== "exact") form.append("date_precision", input.date_precision);
  if (input.reported_at) form.append("reported_at", input.reported_at);
  if (input.note) form.append("note", input.note);
  if (input.sex) form.append("sex", input.sex);
  if (input.ear_notch) form.append("ear_notch", input.ear_notch);
  if (input.condition) form.append("condition", input.condition);
  if (input.share_with_team) form.append("share_with_team", "true");
  return form;
}

export async function postSighting(
  input: PostSightingInput,
): Promise<PostSightingResponse> {
  const res = await fetch(`${API_BASE}/sighting`, {
    method: "POST",
    credentials: "include",
    body: buildSightingForm(input),
  });
  return handle<PostSightingResponse>(res);
}

/** A named, identified animal -- the thing a sighting is evidence *of*.
 * Produced only when a human confirms two sightings are the same dog, so a
 * dog with a single sighting cannot exist. */
export interface Dog {
  id: string;
  /** Set only when every sighting of it agrees; otherwise null. */
  species?: "dog" | "cat" | null;
  /** Null until a name is settled (issue #4); the card falls back to a number. */
  name: string | null;
  /** Theirs for good, and the same for everyone looking. See `dogLabel.ts`. */
  number: number;
  first_seen: string;
  last_seen: string;
  first_seen_precision?: DatePrecision;
  last_seen_precision?: DatePrecision;
  sighting_count: number;
  /** How many different people have logged this animal. */
  observer_count: number;
  seen_by_me: boolean;
  /** Display names of everyone else who logged this dog. Empty when only the
   * viewer has seen it, matching how `/map` omits attribution on your own
   * sightings. User-supplied at /join, so treat as untrusted text. */
  observers: string[];
  photos: string[];
  lat: number | null;
  lng: number | null;
  /** Exact only for a dog you have photographed yourself. */
  precision: Precision;
  cell_m: number | null;
  /** Where they were last seen, in words, named for the same map cell either
   * way. Null until looked up. Absent from an older server. */
  place?: string | null;
  tags: string[];
  /** Nearest visual neighbours, best first. A ranked shortlist for a human to
   * review -- explicitly NOT a claim that these are the same animal. On this
   * population look-alikes outscore genuine matches, so no cut-off separates
   * them; the ordering is the part that holds. */
  looks_like: LookAlike[];
  /** Other animals photographed in the same frame as this one, most often
   * first. A fact about uploads -- one camera saw both -- unlike `looks_like`,
   * which is a guess for a human to check. */
  company: Companion[];
  /** What people who have logged them call them, oldest suggestion first. None
   * of these is the animal's name. Absent from an older server. */
  suggested_names?: SuggestedName[];
}

export interface SuggestedName {
  /** Untrusted text, like `by`. */
  name: string;
  /** You are one of the people suggesting it. */
  mine: boolean;
  /** How many people, you included. */
  people: number;
  /** Display names of the others. */
  by: string[];
}

export interface Companion {
  /** Another dog's id, resolvable against the same `dogs` list when they are
   * in it; the number is carried here for when they are not. */
  id: string;
  number: number;
  /** Absent from an older server. */
  name?: string | null;
  /** How many separate uploads show the two together. */
  together: number;
}

export interface LookAlike {
  /** Another dog's id, resolvable against the same `dogs` list. */
  id: string;
  /** Cosine similarity in [-1, 1]. Shown, not thresholded on. */
  similarity: number;
}

export interface DogsResponse {
  dogs: Dog[];
  /** Where the system would engage a human. A review hint, never a verdict. */
  propose_min: number;
}

/** One sighting on an animal's page. Your own carry their moment and place;
 * anyone else's only the day and the photograph, so the page is never a
 * schedule of where the animal is when. */
export interface DogPageSighting {
  /** Your own sighting's id; null for anyone else's. */
  id: string | null;
  mine: boolean;
  /** Who logged it, for anyone else's. Untrusted text. */
  observer: string | null;
  /** Yours only. */
  captured_at: string | null;
  date_precision?: DatePrecision;
  /** `YYYY-MM-DD`, always. */
  day: string;
  /** Yours only, once named. */
  place: string | null;
  thumb_url: string | null;
}

export interface DogPage extends Dog {
  /** Newest first, capped. */
  sightings: DogPageSighting[];
  /** Moderators only: may take a suggested name off this animal. */
  can_remove_names?: boolean;
  /** Why you may choose their name from the suggestions: you know them best,
   * or nobody does and you are a moderator. Null when it is not yours to. */
  settles_name?: "knows_best" | "moderator" | null;
}

export async function getDog(id: string): Promise<DogPage> {
  const res = await fetch(`${API_BASE}/dogs/${encodeURIComponent(id)}`, { credentials: "include" });
  return handle<DogPage>(res);
}

export type NameAction = "suggest" | "withdraw" | "remove" | "settle";

/** Suggest a name, take your own back, settle one as theirs, or (moderators,
 * with a reason for the audit log) remove one. Resolves to their name and the
 * suggestions as they now stand. */
export async function changeNames(
  id: string, action: NameAction, name: string, reason?: string,
): Promise<Pick<Dog, "name" | "suggested_names">> {
  const path = `/dogs/${encodeURIComponent(id)}/names${action === "suggest" ? "" : `/${action}`}`;
  return handleWithDetail(await sendJson(path, "POST", { name, reason }));
}

/** Tell the moderators about a name. It stays up until one of them rules. */
export async function reportName(id: string, name: string, note: string): Promise<void> {
  await handleWithDetail(await sendJson(`/dogs/${encodeURIComponent(id)}/names/report`, "POST", { name, note }));
}

export interface ReportedName {
  individual_id: string;
  number: number;
  name: string;
  /** It is the animal's name, not only a suggestion. */
  settled: boolean;
  suggested_by: string[];
  reports: number;
  notes: string[];
  response_due_at: string;
  overdue: boolean;
}

export async function getReportedNames(): Promise<{ items: ReportedName[] }> {
  return handle(await fetch(`${API_BASE}/moderation/names`, { credentials: "include" }));
}

/** Moderators: a reported name is fine. */
export async function keepName(id: string, name: string, reason: string): Promise<void> {
  await handleWithDetail(await sendJson(`/dogs/${encodeURIComponent(id)}/names/keep`, "POST", { name, reason }));
}

/** Your own photograph of this animal, full size and without metadata, to put
 * on a picture you send. 404 for anyone else's. */
export async function getSharePhoto(dogId: string, sightingId: string): Promise<Blob> {
  const res = await fetch(
    `${API_BASE}/dogs/${encodeURIComponent(dogId)}/share-photo/${encodeURIComponent(sightingId)}`,
    { credentials: "include" },
  );
  if (res.status === 401) throw new UnauthorizedError();
  if (!res.ok) throw responseError(res);
  return res.blob();
}

export async function getDogs(): Promise<DogsResponse> {
  const res = await fetch(`${API_BASE}/dogs`, { credentials: "include" });
  return handle<DogsResponse>(res);
}

/** A photo supporting a proposed match. */
export interface MatchPhoto {
  photo_id: string;
  instance_id: string | null;
  thumb_url: string;
  photo_url: string;
}

/** One side of a proposed match. */
export interface MatchSide {
  sighting_id: string;
  date: string;
  date_precision?: DatePrecision;
  thumb_url: string | null;
  photo_url?: string | null;
  photo_id?: string | null;
  instance_id?: string | null;
  /** True only when this is the gallery photo recorded with the score. */
  matched?: boolean;
  /** The photo recorded with the score has been deleted; another photo of
   * this sighting is shown instead. */
  matched_removed?: boolean;
  /** All contributing query views; one matched photo on the gallery side. */
  photos?: MatchPhoto[];
  species?: "dog" | "cat" | null;
  /** The viewer logged this side. */
  mine?: boolean;
  /** Where this side was taken, at exactly the precision /map gives this
   * viewer (issue #45): exact for their own sighting, the grid cell centre for
   * anyone else's, and null when there is no location or none they may see.
   * Older servers omit it. */
  location?: PairLocation | null;
}

/** A shown coordinate and what it means; mirrors app/precision.py `Located`. */
export interface PairLocation {
  lat: number;
  lng: number;
  precision: "exact" | "area";
  /** Width of the cell an "area" point stands for; null when exact. */
  cell_m: number | null;
}

/** A pair the model thinks might be one dog, awaiting a human. */
export interface Proposal {
  id: string;
  /** Cosine similarity. Shown so a reviewer can calibrate their own eye --
   * never used by the UI to decide anything. */
  score: number;
  a: MatchSide;
  b: MatchSide;
  /** Metres between the two locations *as shown*, never between exact points
   * the server withheld. Null when either side has no location. */
  distance_m?: number | null;
}

export interface ProposalsResponse {
  proposals: Proposal[];
  propose_min: number;
}

export async function getProposals(): Promise<ProposalsResponse> {
  const res = await fetch(`${API_BASE}/proposals`, { credentials: "include" });
  return handle<ProposalsResponse>(res);
}

/** Record a verdict. `same` merges the two sightings into one individual --
 * minting it if neither had an identity yet -- and is not undoable through the
 * app, which is why the caller confirms first. */
export async function resolveProposal(
  id: string,
  verdict: "same" | "different",
): Promise<{ number: number | null }> {
  const form = new FormData();
  form.append("verdict", verdict);
  const res = await fetch(`${API_BASE}/proposal/${id}`, {
    method: "POST",
    credentials: "include",
    body: form,
  });
  // `number`: who a "same" made or added to. Absent from an older server.
  const done = await handle<{ number?: number | null } | null>(res);
  return { number: done?.number ?? null };
}

// --- recognised -----------------------------------------------------------

/** One of your sightings turned out to be an animal with other sightings.
 * Carries no place: two photographs, two dates, and who took the other one. */
export interface Recognition {
  individual: { id: string; number: number; name: string | null; species: "dog" | "cat" | null };
  /** When the link was made. Passed back to `markRecognisedSeen` exactly as
   * received -- see there. */
  recognised_at: string;
  /** Your sighting that was recognised. */
  yours: { id: string; captured_at: string; date_precision?: DatePrecision; thumb_url: string | null };
  /** The other sighting of the same animal furthest from yours in time. */
  other: { captured_at: string; date_precision?: DatePrecision; thumb_url: string | null; mine: boolean; observer: string | null };
  /** How many of the animal's sightings are yours, this one included. */
  met_count: number;
  sighting_count: number;
  /** Display names of everyone else who has logged them. Untrusted text. */
  observers: string[];
}

export interface RecognisedResponse {
  /** Newest first, and only the latest few. */
  recognised: Recognition[];
  /** How many older ones were left out. */
  more: number;
}

export async function getRecognised(): Promise<RecognisedResponse> {
  const res = await fetch(`${API_BASE}/recognised`, { credentials: "include" });
  return handle<RecognisedResponse>(res);
}

/** Mark everything up to `recognisedAt` as read.
 *
 * The string goes back untouched. It carries microseconds and a `Date` keeps
 * milliseconds, so a round trip through one would land just before the
 * recognition it was read from, and that card would come back on every open. */
export async function markRecognisedSeen(recognisedAt: string): Promise<void> {
  const form = new FormData();
  form.append("as_of", recognisedAt);
  const res = await fetch(`${API_BASE}/recognised/seen`, {
    method: "POST",
    credentials: "include",
    body: form,
  });
  // 204: there is no body for `handle` to parse.
  if (res.status === 401) throw new UnauthorizedError();
  if (!res.ok) throw responseError(res);
}


// --- who am I ---------------------------------------------------------------

export interface Me {
  id: string;
  display_name: string | null;
  /** The name other people see; null when they see "someone". */
  shown_name?: string | null;
  /** The name they chose in the app; null until they have. */
  public_name?: string | null;
  /** They keep their name from other people; absent on an older server. */
  name_hidden?: boolean;
  is_moderator: boolean;
  multi_animal_enabled?: boolean;
  /** The language they speak their notes in (#167); null until asked and answered. */
  note_language?: NoteLanguage | null;
  /** Whether a voice note can be added after upload now, and how many each sighting takes (#156). */
  later_voice_notes_enabled?: boolean;
  later_voice_notes_max?: number;
  /** Has agreed to be posted on @nammaindies and has a handle to be credited
   * by. Decides whether "share with the Namma Indies team" is offered at all. */
  can_share_socially?: boolean;
}

/** The languages a note can be spoken in, as offered on the recorder (#167);
 * "auto" is mixed: let the app decide. */
export type NoteLanguage = "en" | "kn" | "hi" | "ta" | "te" | "ml" | "auto";

/** Keep the language someone usually speaks their notes in. */
export async function setNoteLanguage(language: NoteLanguage): Promise<{ note_language: NoteLanguage }> {
  const res = await fetch(`${API_BASE}/me/note-language`, {
    method: "PUT",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ language }),
  });
  return handle(res);
}

/** Choose the name other people see. Rejects with why, when it can't be used. */
export async function setPublicName(name: string): Promise<{ public_name: string }> {
  return handleWithDetail(await sendJson("/me/name", "PUT", { name }));
}

/** Keep your name off what other people see, or show it again. */
export async function setNameHidden(hidden: boolean): Promise<{ name_hidden: boolean }> {
  return handle(await sendJson("/me/name-hidden", "PUT", { hidden }));
}

/** Used only to decide whether to render the moderation tab. Every moderation
 * endpoint checks the tier itself -- a client-side flag is a suggestion. */
export async function getMe(signal?: AbortSignal): Promise<Me> {
  const res = await fetch(`${API_BASE}/me`, { credentials: "include", ...(signal ? { signal } : {}) });
  return handle<Me>(res);
}

/** Whether to offer sharing on the capture screen. Never throws: a failed
 * lookup just means the option isn't shown, which loses nothing. */
export async function canShareSocially(signal?: AbortSignal): Promise<boolean> {
  try {
    const res = await fetch(`${API_BASE}/me`, { credentials: "include", signal });
    if (!res.ok) return false;
    return ((await res.json()) as Me).can_share_socially === true;
  } catch {
    return false;
  }
}

/** Offer one of your sightings to the team, or take it back. */
export async function setSightingShared(sightingId: string, shared: boolean): Promise<{ shared: boolean }> {
  const res = await fetch(`${API_BASE}/sighting/${sightingId}/share`, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ shared }),
  });
  return handle<{ shared: boolean }>(res);
}

// --- the daily @nammaindies post (moderators) ------------------------------

export interface SocialShared {
  sighting_id: string;
  captured_at: string;
  /** Older servers omit it: exact. */
  date_precision?: DatePrecision;
  species: "dog" | "cat" | null;
  handle: string;
  /** Null when no ward covers the sighting: the caption then carries a literal
   * "{area}" that the moderator must replace before it can be queued. */
  area: string | null;
  default_caption: string;
  /** Full-size `url`: the moderator checks exactly what would be posted. */
  photos: { photo_id: string; url: string; thumb_url: string }[];
}

export interface SocialPick {
  id: string;
  sighting_id: string;
  photo_id: string;
  thumb_url: string;
  caption: string;
  status: "queued" | "posting" | "posted";
  picked_at: string;
  posted_at: string | null;
  x_post_id: string | null;
  last_error: string | null;
  /** Posted, and the sighting has since been taken down, hidden as a copy or
   * unshared. The app never deletes from X; this is the prompt to. */
  flagged: boolean;
}

export interface SocialQueue {
  queued: SocialPick[];
  attention: SocialPick[];
  posted: SocialPick[];
  /** Posts of photos their owners have since deleted, owed a delete on X (#54). */
  takedowns?: SocialTakedown[];
}

export interface SocialTakedown {
  id: string;
  /** Null when the post was started and never confirmed: someone checks X. */
  x_post_id: string | null;
  caption: string | null;
  unconfirmed: boolean;
  /** Owed because its observer was banned, not because the photo was erased. */
  banned?: boolean;
  attempts: number;
  last_error: string | null;
  created_at: string;
}

/** A refusal the moderator should read (409/422 carry a sentence in
 * `detail`), surfaced as the error's message. */
async function handleWithDetail<T>(res: Response): Promise<T> {
  if (res.status === 401) throw new UnauthorizedError();
  if (res.status === 428) throw responseError(res);
  if (!res.ok) {
    let detail: unknown;
    try {
      detail = ((await res.json()) as { detail?: unknown }).detail;
    } catch {
      /* no body */
    }
    throw new Error(typeof detail === "string" ? detail : `request failed: ${res.status}`);
  }
  return res.status === 204 ? (undefined as T) : ((await res.json()) as T);
}

function sendJson(path: string, method: string, body?: unknown): Promise<Response> {
  return fetch(`${API_BASE}${path}`, {
    method,
    credentials: "include",
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

export async function getSocialShared(): Promise<{ items: SocialShared[] }> {
  return handle(await fetch(`${API_BASE}/social/shared`, { credentials: "include" }));
}

export async function getSocialQueue(): Promise<SocialQueue> {
  return handle(await fetch(`${API_BASE}/social/queue`, { credentials: "include" }));
}

/** Settle an unconfirmed takedown: the post found on X, or null if none went out. */
export async function settleTakedown(id: string, xPostId: string | null): Promise<{ status: "owed" | "cleared" }> {
  return handleWithDetail(await sendJson(`/social/takedown/${encodeURIComponent(id)}`, "POST", { x_post_id: xPostId }));
}

export async function pickForSocial(sightingId: string, photoId: string, caption: string): Promise<{ id: string }> {
  return handleWithDetail(await sendJson("/social/pick", "POST",
    { sighting_id: sightingId, photo_id: photoId, caption }));
}

export async function passForSocial(sightingId: string): Promise<void> {
  await handleWithDetail(await sendJson("/social/pass", "POST", { sighting_id: sightingId }));
}

export async function removeSocialPick(pickId: string): Promise<void> {
  await handleWithDetail(await sendJson(`/social/pick/${pickId}`, "DELETE"));
}

// --- reporting --------------------------------------------------------------

/** Why someone is flagging a sighting. `endangers_dog` is first because it is
 * the one this app exists to take seriously: a photo that shows where a
 * specific animal sleeps is a different kind of problem from a blurry cat. */
export type ReportReason =
  | "endangers_dog"
  | "people_privacy"
  | "sexual_content"
  | "illegal_content"
  | "not_a_dog"
  | "wrong_place"
  | "offensive"
  | "other";

export const REPORT_REASONS: ReportReason[] = [
  "endangers_dog",
  "people_privacy",
  "sexual_content",
  "illegal_content",
  "offensive",
  "not_a_dog",
  "wrong_place",
  "other",
];

/** The reason as a person reads it. The two animal reasons name the species of
 * the sighting being reported ("animal" when it isn't known). */
export function reportReasonLabel(reason: ReportReason, species?: string | null): string {
  switch (reason) {
    case "endangers_dog": return `Puts this ${speciesNoun(species)} at risk`;
    case "people_privacy": return "People or private information";
    case "sexual_content": return "Sexual content";
    case "illegal_content": return "Illegal content";
    case "not_a_dog": return `Not ${speciesWithArticle(species)}`;
    case "offensive": return "Offensive or abusive";
    case "wrong_place": return "Wrong place or time";
    case "other": return "Something else";
  }
}

export const MAX_REPORT_NOTE = 500;

/** Flag a sighting. Idempotent per person per sighting on the server, so a
 * double tap on a slow connection cannot inflate the count a moderator reads. */
export async function reportSighting(
  sightingId: string,
  reason: ReportReason,
  note?: string,
): Promise<void> {
  const form = new FormData();
  form.append("reason", reason);
  if (note) form.append("note", note);
  const res = await fetch(`${API_BASE}/sighting/${sightingId}/report`, {
    method: "POST",
    credentials: "include",
    body: form,
  });
  await handle<unknown>(res);
}

// --- moderation -------------------------------------------------------------

export interface ModerationAlertStatus {
  pending_events: number;
  pending_mail: number;
  failed_mail: number;
  /** Given up after the configured number of attempts; needs an operator. */
  undeliverable_mail?: number;
  oldest_unsent_age_s?: number | null;
  recipient_count: number;
  email_sender: string;
  delivery_configured: boolean;
}

export type GrievanceKind = "takedown" | "privacy" | "intimate_imagery" | "government_order" | "other" | "appeal";
export interface Grievance {
  id: string;
  reference: string;
  kind: GrievanceKind;
  target: string;
  sighting_id: string | null;
  details: string;
  contact_email: string;
  status: "open" | "in_review" | "resolved" | "dismissed";
  received_at: string;
  acknowledge_due_at: string;
  resolve_due_at: string;
  removal_due_at: string | null;
  acknowledged_at: string | null;
  acknowledgement_error: string | null;
  removed_at: string | null;
  resolved_at: string | null;
  resolution_reason: string | null;
  age_seconds: number;
  acknowledgement_overdue: boolean;
  resolution_overdue: boolean;
  removal_overdue: boolean;
  next_due_at: string | null;
  legal_confirmation_required: boolean;
  photos?: { thumb_url: string; photo_url: string }[];
}

export async function getGrievances(options: { includeClosed?: boolean; reference?: string; offset?: number } = {}): Promise<{
  items: Grievance[]; legal_note: string; total?: number; next_offset?: number | null }> {
  const query = new URLSearchParams();
  if (options.includeClosed) query.set("include_closed", "true");
  if (options.reference) query.set("reference", options.reference);
  if (options.offset) query.set("offset", String(options.offset));
  return handle(await fetch(`${API_BASE}/moderation/grievances?${query}`, { credentials: "include" }));
}

export async function decideGrievance(id: string, action: "hide" | "resolve" | "dismiss", reason: string, sightingId?: string): Promise<void> {
  await handleWithDetail(await sendJson(`/moderation/grievances/${encodeURIComponent(id)}/action`, "POST", {
    action, reason, sighting_id: sightingId || null,
  }));
}

export interface ModerationAction {
  id: string;
  moderator_id: string;
  moderator: string | null;
  target_kind: "sighting" | "observer" | "capture" | "grievance";
  target_id: string;
  action: "hide" | "unhide" | "ban" | "unban" | "approve" | "reject" | "dismiss";
  reason: string;
  previous_state: string | null;
  new_state: string | null;
  created_at: string;
}

export async function getModerationAlertStatus(): Promise<ModerationAlertStatus> {
  return handle<ModerationAlertStatus>(await fetch(`${API_BASE}/moderation/alerts/status`, { credentials: "include" }));
}

export async function getModerationAudit(before?: string): Promise<{ items: ModerationAction[]; next_cursor: string | null }> {
  const query = before ? `?before=${encodeURIComponent(before)}` : "";
  return handle(await fetch(`${API_BASE}/moderation/audit${query}`, { credentials: "include" }));
}

export interface ModerationItem {
  sighting_id: string;
  captured_at: string;
  /** Older servers omit it: exact. */
  date_precision?: DatePrecision;
  review_status: ReviewStatus;
  /** Who logged it. User-supplied at /join, so untrusted text. */
  observer: string | null;
  report_count: number;
  reasons: ReportReason[];
  species?: "dog" | "cat" | null;
  /** Written by whoever reported it. Untrusted text; React escapes on render. */
  notes: string[];
  thumb_url: string | null;
  /** Who logged it, for a ban (#180). Moderators only. */
  observer_id?: string | null;
  /** Logged by an account a moderator has banned: hidden from everyone else,
   * still here to be ruled on. */
  observer_banned?: boolean;
  severe?: boolean;
  first_reported_at?: string;
  last_reported_at?: string;
  age_seconds?: number;
  response_due_at?: string;
  overdue?: boolean;
  reported_after_review?: boolean;
}

/** Moderators only. Answers 404 for everyone else, so a non-moderator sees the
 * same thing they would for a route that does not exist. */
export async function getModerationQueue(): Promise<{ items: ModerationItem[] }> {
  const res = await fetch(`${API_BASE}/moderation/queue`, { credentials: "include" });
  return handle<{ items: ModerationItem[] }>(res);
}

/** `rejected` hides the sighting everywhere shared and stops it seeding
 * identities. It deletes nothing -- the photograph is evidence of something
 * that happened, and this decision should be reversible. */
export async function reviewSighting(
  sightingId: string,
  verdict: "valid" | "rejected",
  reason: string,
  action?: "hide" | "unhide" | "approve" | "reject" | "dismiss",
): Promise<void> {
  const form = new FormData();
  form.append("verdict", verdict);
  form.append("reason", reason);
  if (action) form.append("action", action);
  const res = await fetch(`${API_BASE}/sighting/${sightingId}/review`, {
    method: "POST",
    credentials: "include",
    body: form,
  });
  await handle<unknown>(res);
}

export interface FlaggedItem {
  sighting_id: string;
  captured_at: string;
  /** Older servers omit it: exact. */
  date_precision?: DatePrecision;
  /** Who logged it. User-supplied at /join, so untrusted text. */
  observer: string | null;
  /** max(dog, cat) over the sighting's photos, under the current detector. */
  animal_confidence: number | null;
  /** Reported separately because "is there a dog in this" and "is there an
   * animal in this" are different questions, and the max cannot tell them
   * apart. */
  dog: number | null;
  cat: number | null;
  thumb_url: string | null;
}

/** Moderators only. Least animal-like first — which is also how the hiding
 * threshold gets chosen: walk it from the top until the photos start being
 * real dogs. */
export async function getFlaggedQueue(): Promise<{ items: FlaggedItem[] }> {
  const res = await fetch(`${API_BASE}/moderation/animals`, { credentials: "include" });
  return handle<{ items: FlaggedItem[] }>(res);
}

/** A person's verdict, which outranks the model's and survives a later change
 * to the threshold or the detector. Writes nothing to `review_status`: being
 * reported and having no animal in it are different questions. */
export async function ruleOnAnimal(
  sightingId: string,
  verdict: "animal" | "no_animal",
  reason: string,
): Promise<void> {
  const form = new FormData();
  form.append("verdict", verdict);
  form.append("reason", reason);
  const res = await fetch(`${API_BASE}/sighting/${sightingId}/animal`, {
    method: "POST",
    credentials: "include",
    body: form,
  });
  await handle<unknown>(res);
}

/** Why screening held an upload (#181). `not_screened`: screening never
 * finished, so nothing is known about it. */
export type HoldReason =
  | "person" | "indoor" | "new_account" | "unscreened" | "not_screened"
  // The local model's second look, when it is on.
  | "model_person" | "model_home" | "model_sexual" | "model_graphic" | "model_text";

export interface HeldItem {
  capture_id: string;
  created_at: string;
  kind: "photo" | "video";
  reasons: HoldReason[];
  /** Who logged it. User-supplied at /join, so untrusted text. */
  observer: string | null;
  /** Who logged it, for a ban (#180). Moderators only. */
  observer_id: string | null;
  /** Typed by the uploader and public once approved. Untrusted text. */
  note: string | null;
  known_names: string[];
  /** Whole frames, never the animal crops: the question is what the photo
   * shows. The frames that could have held it come first (`flagged`). */
  frames: HeldFrame[];
  /** Every whole frame of the upload; more than `frames` means the rest must
   * be opened (`getHeldFrames`) before it can be approved. */
  frame_count: number;
}

export interface HeldFrame {
  thumb_url: string;
  /** Full size, for detail the preview is too small to show. */
  url: string;
  /** This frame alone would have held the upload (a person, indoors, or unchecked). */
  flagged: boolean;
}

/** Moderators only. Uploads screening held back from everyone but their
 * owner, oldest first. */
export async function getHeldQueue(): Promise<{ items: HeldItem[] }> {
  const res = await fetch(`${API_BASE}/moderation/held`, { credentials: "include" });
  return handle<{ items: HeldItem[] }>(res);
}

/** Moderators only. Every whole frame of a held upload. */
export async function getHeldFrames(captureId: string): Promise<{ frames: HeldFrame[] }> {
  const res = await fetch(`${API_BASE}/moderation/capture/${encodeURIComponent(captureId)}/frames`, {
    credentials: "include",
  });
  return handle<{ frames: HeldFrame[] }>(res);
}

/** `approve` shows it to everyone; `reject` keeps it to its owner. Either can
 * be ruled again, and neither deletes anything. */
export async function ruleOnUpload(captureId: string, verdict: "approve" | "reject"): Promise<void> {
  await handleWithDetail(
    await sendJson(`/moderation/capture/${encodeURIComponent(captureId)}/screening`, "POST", { verdict }),
  );
}

// --- stats (moderator dashboard) --------------------------------------------

export interface StatsTotals {
  observers: number;
  sightings: number;
  confirmed_individuals: number;
}

export interface StatsMonth extends StatsTotals {
  month: string;
}

export interface StatsArea {
  id: string;
  name: string | null;
  ext_code: string | null;
  sightings: number;
  confirmed_individuals: number;
  observers: number;
  last_active_month: string | null;
}

export interface Stats {
  kind: string;
  totals: StatsTotals;
  months: StatsMonth[];
  areas_reported: number;
  areas_suppressed: number;
  unattributed_sightings: number;
}

export interface StatsAreas {
  kind: string;
  areas: StatsArea[];
  areas_suppressed: number;
  unattributed_sightings: number;
}

export interface StatsObserver {
  id: string;
  display_name: string | null;
  email: string | null;
  created_via: string | null;
  trust_tier: string | null;
  created_at: string;
  sightings: number;
  confirmed_individuals: number;
  last_sighting_at: string | null;
  /** How many people have blocked them (#180): something to read, never a trigger. */
  blocked_by?: number;
  banned?: boolean;
}

/** A place a typed search found, for the pick-on-a-map screen (#80). */
export interface FoundPlace {
  /** The first part of the place's name, e.g. "5th Cross Road". */
  name: string;
  /** Enough of the rest to tell two results apart, e.g. "Domlur, Bengaluru". */
  detail: string;
  lat: number;
  lng: number;
}

/** Search for a place by name. `near` (where the map is now) ranks nearby
 * results first without hiding the rest. Goes through our server, which
 * caches and paces requests to the geocoder for everyone. Only a shared-map
 * cell centre leaves the client; the server enforces coarsening again. */
export async function searchPlaces(
  q: string,
  near?: { lat: number; lng: number },
): Promise<FoundPlace[]> {
  const params = new URLSearchParams({ q });
  if (near) {
    const config = await fetch(`${API_BASE}/places/config`, { credentials: "include", cache: "no-store" });
    const { cell_m } = await handle<{ cell_m: number }>(config);
    const coarse = coarsenPlaceBias(near, cell_m);
    if (coarse) {
      params.set("lat", String(coarse.lat));
      params.set("lng", String(coarse.lng));
    }
  }
  const res = await fetch(`${API_BASE}/places?${params}`, { credentials: "include" });
  return (await handle<{ places: FoundPlace[] }>(res)).places;
}

export async function getStats(kind?: string): Promise<Stats> {
  const q = kind ? `?kind=${encodeURIComponent(kind)}` : "";
  const res = await fetch(`${API_BASE}/stats${q}`, { credentials: "include" });
  return handle<Stats>(res);
}

export async function getStatsAreas(kind?: string): Promise<StatsAreas> {
  const q = kind ? `?kind=${encodeURIComponent(kind)}` : "";
  const res = await fetch(`${API_BASE}/stats/areas${q}`, { credentials: "include" });
  return handle<StatsAreas>(res);
}

/** Moderator-gated, and 404s rather than 403s without the tier. */
export async function getStatsObservers(): Promise<{ observers: StatsObserver[] }> {
  const res = await fetch(`${API_BASE}/stats/observers`, { credentials: "include" });
  return handle<{ observers: StatsObserver[] }>(res);
}

export interface AbuseSignals {
  collection_started_at: string;
  hours: { hour: string; signups: number; failed_signins: number; auth_throttled: number;
    uploads: number; upload_throttled: number; email_throttled: number; email_failed: number;
    signup_spike: boolean; signin_spike: boolean; reviewer_signins?: number; passcode_escalated?: number }[];
  upload_spikes: { id: string; display_name: string | null; recent: number; previous: number }[];
  email_capacity: { daily_budget: number; reserved_last_24h: number; accepted_last_24h: number;
    send_interval_s: number; retry_at: string | null };
  thresholds: { signups_per_hour: number; failed_signins_per_hour: number; upload_spike_hour: number };
}

export async function getAbuseSignals(): Promise<AbuseSignals> {
  return handle(await fetch(`${API_BASE}/moderation/abuse`, { credentials: "include" }));
}
