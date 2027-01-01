/**
 * Sends queued old photos, one at a time, behind everything else.
 *
 * Live sightings go first: the live queue is drained before each old photo, and
 * the server gives old photos their own smaller allowance, so a big album can
 * neither delay nor use up the room for a dog seen today. When that allowance
 * runs out the rest wait here, on the device, until the server says when.
 */
import { API_BASE } from "../apiBase";
import { buildSightingForm, HttpError, responseError, UnauthorizedError } from "../api";
import { flush } from "../offline/queue";
import { refreshOwner } from "./intake";
import { bytesOf, changed, finishPhoto, getMeta, listOldPhotos, originOf, setMeta, updatePhotos, type OldPhoto } from "./store";

/** Server errors before a photo is set aside for the person to decide. */
const MAX_ATTEMPTS = 5;
const RETRY_MS = 60_000;

let running = false;
let again = false;
let timer: ReturnType<typeof setTimeout> | undefined;
let onUnauthorized: () => void = () => {};

function later(ms: number) {
  clearTimeout(timer);
  timer = setTimeout(() => void sendOldPhotos(), Math.max(1000, ms));
}

/** Resolves to whether the server already had it. */
async function send(photo: OldPhoto, blob: Blob, multiAnimal: boolean): Promise<boolean> {
  const origin = originOf(photo);
  if (!origin) throw new HttpError(422);
  const res = await fetch(`${API_BASE}/${multiAnimal ? "capture" : "sighting"}?source=import`, {
    method: "POST", credentials: "include",
    body: buildSightingForm({ photos: [blob], client_token: photo.token, ...origin }),
  });
  if (res.status === 401) throw new UnauthorizedError();
  if (res.status === 409) return true; // Accepted earlier through the other door.
  if (!res.ok) throw responseError(res);
  return ((await res.json()) as { duplicate?: boolean }).duplicate === true;
}

export async function sendOldPhotos(): Promise<void> {
  if (running) { again = true; return; }
  running = true;
  clearTimeout(timer);
  try {
    do {
      again = false;
      await drain();
    } while (again);
  } catch {
    // No IndexedDB (private browsing): there is nothing to send either.
  } finally {
    running = false;
    changed();
  }
}

async function drain(): Promise<void> {
  const waiting = async () => (await listOldPhotos()).filter((p) => p.state === "queued");
  if (!(await waiting()).length) return;
  const pausedUntil = (await getMeta<number>("retry_at")) ?? 0;
  if (pausedUntil > Date.now()) { later(pausedUntil - Date.now()); return; }

  let multiAnimal: boolean;
  try {
    // Asked, not remembered: it says who is signed in now and which door is open.
    const me = await refreshOwner();
    multiAnimal = import.meta.env.VITE_MULTI_ANIMAL_ENABLED === "true" && me.multi_animal_enabled === true;
  } catch (err) {
    if (err instanceof UnauthorizedError) onUnauthorized();
    else later(RETRY_MS);
    return;
  }

  const skipped = new Set<string>();
  for (;;) {
    const photo = (await waiting()).find((p) => !skipped.has(p.id));
    if (!photo) break;
    await flush().catch(() => {});
    const blob = await bytesOf(photo.id);
    if (!blob) { await updatePhotos([photo.id], { state: "failed" }); continue; }
    try {
      await finishPhoto(photo.id, await send(photo, blob, multiAnimal));
    } catch (err) {
      if (err instanceof UnauthorizedError) { onUnauthorized(); return; }
      if (!(err instanceof HttpError)) { later(RETRY_MS); return; } // No signal.
      if (err.status === 428) return; // The policy dialog is up; accepting it resumes.
      if (err.status === 429) {
        const at = Date.now() + Math.max(1, err.retryAfterS ?? 60) * 1000;
        await setMeta("retry_at", at);
        later(at - Date.now());
        return;
      }
      if (err.status === 404 || err.status === 408) { later(RETRY_MS); return; }
      const attempts = (photo.attempts ?? 0) + 1;
      if (err.status < 500 || attempts >= MAX_ATTEMPTS) {
        await updatePhotos([photo.id], { state: "failed", attempts });
      } else {
        // One bad photo must not hold up the rest, but a server that is down
        // shouldn't be asked a hundred times either.
        await updatePhotos([photo.id], { attempts });
        skipped.add(photo.id);
        if (skipped.size >= 3) break;
      }
    }
  }
  if (skipped.size) later(RETRY_MS);
}

/** Keep sending for as long as the app is open. */
export function startOldPhotos(unauthorized: () => void): () => void {
  onUnauthorized = unauthorized;
  const wake = () => { if (document.visibilityState === "visible") void sendOldPhotos(); };
  wake();
  window.addEventListener("online", wake);
  document.addEventListener("visibilitychange", wake);
  return () => {
    window.removeEventListener("online", wake);
    document.removeEventListener("visibilitychange", wake);
    clearTimeout(timer);
    onUnauthorized = () => {};
  };
}
