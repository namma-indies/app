/**
 * Old photos on their way in: copied onto this device first, then described,
 * then sent (see uploader.ts).
 *
 * Separate from the live queue (offline/queue.ts) on purpose. That queue loads
 * every waiting photo's bytes each time it looks at itself, which is right for
 * the handful a walk produces and would run a phone out of memory at a hundred.
 * Here the list and the bytes are different stores, so only one photo is ever
 * held at a time, and a photo spotted today never queues behind an album.
 *
 * Everything is on disk as soon as it is copied, so closing the app halfway
 * through loses nothing: not the photos, not the answers already given.
 */
import { openDB, type DBSchema, type IDBPDatabase } from "idb";
import type { PhotoMetadata } from "../api";
import type { GivenDate } from "../capture/roughDate";
import { originFromExif, originFromPerson, resolveCapturedAt, type ImportOrigin } from "../capture/importOrigin";

type Bytes = { bytes: ArrayBuffer; type: string };

export interface OldPhoto {
  id: string;
  /** Named after the photo's own bytes, so the same photo is the same upload
   * however often it is picked, and the server can say it already has it. */
  token: string;
  /** Whose photo this is. A shared phone must not send one person's to another. */
  owner: string | null;
  order: number;
  size: number;
  thumb?: Bytes;
  /** What the file says about itself. Null until it has been read: "not read
   * yet" and "says nothing" look the same offline and must not be confused. */
  md: PhotoMetadata | null;
  /** What the person filled in, kept apart from `md` so it can be undone. */
  when?: GivenDate;
  place?: { lat: number; lng: number };
  placeless?: boolean;
  state: "draft" | "queued" | "failed";
  attempts?: number;
}

export interface Progress { total: number; saved: number; already: number }

interface Schema extends DBSchema {
  items: { key: string; value: OldPhoto };
  bytes: { key: string; value: Bytes };
  meta: { key: string; value: unknown };
}

let dbPromise: Promise<IDBPDatabase<Schema>> | null = null;
function getDb() {
  dbPromise ??= openDB<Schema>("indiedex-old-photos", 1, {
    upgrade(db) {
      db.createObjectStore("items", { keyPath: "id" });
      db.createObjectStore("bytes");
      db.createObjectStore("meta");
    },
  }).catch((err) => { dbPromise = null; throw err; });
  return dbPromise;
}

const listeners = new Set<() => void>();
export function onOldPhotosChanged(listener: () => void): () => void {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}
export function changed(): void {
  for (const listener of [...listeners]) listener();
}

export async function getMeta<T>(key: string): Promise<T | undefined> {
  return (await (await getDb()).get("meta", key)) as T | undefined;
}
export async function setMeta(key: string, value: unknown): Promise<void> {
  await (await getDb()).put("meta", value, key);
}

/** The signed-in person's photos, in the order they were picked. */
export async function listOldPhotos(): Promise<OldPhoto[]> {
  const db = await getDb();
  const owner = (await db.get("meta", "owner")) ?? null;
  return (await db.getAll("items")).filter((p) => p.owner === owner).sort((a, b) => a.order - b.order);
}

export async function getProgress(): Promise<Progress> {
  return (await getMeta<Progress>("progress")) ?? { total: 0, saved: 0, already: 0 };
}

export async function clearProgress(): Promise<void> {
  await (await getDb()).delete("meta", "progress");
  changed();
}

export async function bytesOf(id: string): Promise<Blob | null> {
  const stored = await (await getDb()).get("bytes", id);
  return stored ? new Blob([stored.bytes], { type: stored.type }) : null;
}

export async function hasPhoto(id: string): Promise<boolean> {
  return (await (await getDb()).getKey("items", id)) !== undefined;
}

export async function addPhoto(photo: OldPhoto, bytes: Bytes): Promise<void> {
  const tx = (await getDb()).transaction(["items", "bytes"], "readwrite");
  // Both or neither: an entry without its photo could never be sent.
  await Promise.all([tx.objectStore("items").put(photo), tx.objectStore("bytes").put(bytes, photo.id), tx.done]);
}

export async function updatePhotos(ids: string[], change: Partial<OldPhoto>): Promise<void> {
  const tx = (await getDb()).transaction("items", "readwrite");
  for (const id of ids) {
    const photo = await tx.store.get(id);
    if (photo) await tx.store.put({ ...photo, ...change });
  }
  await tx.done;
  changed();
}

export async function removePhotos(ids: string[]): Promise<void> {
  const tx = (await getDb()).transaction(["items", "bytes"], "readwrite");
  for (const id of ids) {
    void tx.objectStore("items").delete(id);
    void tx.objectStore("bytes").delete(id);
  }
  await tx.done;
  changed();
}

/** Hand photos over to be sent. A batch that starts from nothing waiting
 * counts from zero; one added to a running batch joins its count. */
export async function queuePhotos(ids: string[]): Promise<void> {
  const db = await getDb();
  const tx = db.transaction(["items", "meta"], "readwrite");
  const items = tx.objectStore("items");
  const running = (await items.getAll()).some((p) => p.state === "queued");
  const before = running ? ((await tx.objectStore("meta").get("progress")) as Progress | undefined) : undefined;
  const progress = before ?? { total: 0, saved: 0, already: 0 };
  let queued = 0;
  for (const id of ids) {
    const photo = await items.get(id);
    if (!photo || photo.state === "queued") continue;
    await items.put({ ...photo, state: "queued", attempts: 0 });
    queued++;
  }
  await tx.objectStore("meta").put({ ...progress, total: progress.total + queued }, "progress");
  await tx.done;
  changed();
}

/** The server has it: drop the local copy and count it, once. */
export async function finishPhoto(id: string, already: boolean): Promise<void> {
  const tx = (await getDb()).transaction(["items", "bytes", "meta"], "readwrite");
  if (await tx.objectStore("items").get(id)) {
    await tx.objectStore("items").delete(id);
    await tx.objectStore("bytes").delete(id);
    const p = ((await tx.objectStore("meta").get("progress")) as Progress | undefined) ?? { total: 1, saved: 0, already: 0 };
    await tx.objectStore("meta").put({ ...p, saved: p.saved + (already ? 0 : 1), already: p.already + (already ? 1 : 0) }, "progress");
  }
  await tx.done;
  changed();
}

/** Nobody has a phone photo from before this; a camera whose clock was never
 * set says 1970 or 1980. */
const EARLIEST = Date.UTC(1990, 0, 1);

/** The file's own date, or null when it has none worth believing. */
export function fileDate(md: PhotoMetadata | null): string | null {
  const at = md && resolveCapturedAt(md.captured_at_local, md.utc_offset_minutes);
  if (!at) return null;
  const ms = Date.parse(at);
  return ms < EARLIEST || ms > Date.now() ? null : at;
}

/** When it was taken: the person's answer, else the file's. */
export function takenAt(photo: OldPhoto): string | null {
  return photo.when ? resolveCapturedAt(photo.when.local, null) : fileDate(photo.md);
}

function filePlace(md: PhotoMetadata | null): { lat: number; lng: number } | null {
  return md?.has_location && md.lat != null && md.lng != null ? { lat: md.lat, lng: md.lng } : null;
}

export function hasPlace(photo: OldPhoto): boolean {
  return !!photo.place || !!filePlace(photo.md);
}

/** What to record, or null while something is still missing. Never filled in
 * with here-and-now: these feed the 1 km search that matches dogs. */
export function originOf(photo: OldPhoto): ImportOrigin | null {
  const origin = exactOriginOf(photo);
  return origin && photo.when ? { ...origin, date_precision: photo.when.precision } : origin;
}

function exactOriginOf(photo: OldPhoto): ImportOrigin | null {
  const at = photo.md && takenAt(photo);
  if (!at) return null;
  // A place set by hand wins over the file's, as in the single import.
  if (photo.place) return originFromPerson(at, photo.place);
  const place = filePlace(photo.md);
  if (place) return originFromExif(at, place.lat, place.lng);
  return photo.placeless ? originFromPerson(at, null) : null;
}

