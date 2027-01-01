/** Getting picked photos onto this device, and reading what each says about itself. */
import { API_BASE } from "../apiBase";
import { fetchPhotoMetadata, getMe, HttpError, NO_METADATA, responseError, UnauthorizedError, type Me } from "../api";
import { addPhoto, bytesOf, changed, getMeta, hasPhoto, listOldPhotos, removePhotos, setMeta, updatePhotos } from "./store";

/** About a day's worth of what the server takes from one person's old photos. */
export const MAX_PER_PICK = 150;
/** The server's own ceiling for one photo (media_max_photo_bytes). */
const MAX_PHOTO_BYTES = 20 * 1024 * 1024;
/** Photos held in memory at once while copying. */
const CHUNK = 6;
const READERS = 4;
const THUMB = 160;

export type PhotoSource = () => Promise<File | null>;
export interface Picked {
  added: number;
  /** Already picked, or already in this person's Journal. */
  repeats: number;
  /** Not a photo we can read: HEIC, a video, too large, or gone. */
  unusable: number;
  heic: boolean;
  /** The phone ran out of room partway. */
  full: boolean;
  /** More were picked than one go takes. */
  more: boolean;
}

/** Who is signed in, remembered for when there is no signal to ask. */
export async function refreshOwner(): Promise<Me> {
  const me = await getMe();
  if ((await getMeta("owner")) !== me.id) {
    await setMeta("owner", me.id);
    changed();
  }
  return me;
}

async function tokenFor(bytes: ArrayBuffer): Promise<string> {
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
  return `import-${Array.from(digest, (b) => b.toString(16).padStart(2, "0")).join("")}`;
}

/** iPhones' own format, which the server cannot decode. Browsers and the iOS
 * picker normally convert it; a computer's file picker does not. */
export function isHeic(bytes: ArrayBuffer): boolean {
  const head = String.fromCharCode(...new Uint8Array(bytes.slice(4, 12)));
  return /^ftyp(hei|hev|mif1|msf1)/.test(head);
}

/** A small picture for the grid: decoding a hundred full photos to show them
 * an inch wide would run a phone out of memory. None is fine. */
async function thumbnail(blob: Blob) {
  try {
    const image = await createImageBitmap(blob, { resizeWidth: THUMB, resizeQuality: "medium" });
    const canvas = document.createElement("canvas");
    canvas.width = image.width;
    canvas.height = image.height;
    canvas.getContext("2d")!.drawImage(image, 0, 0);
    image.close();
    const small = await new Promise<Blob | null>((done) => canvas.toBlob(done, "image/jpeg", 0.7));
    return small ? { bytes: await small.arrayBuffer(), type: small.type } : undefined;
  } catch {
    return undefined;
  }
}

async function alreadyAdded(tokens: string[]): Promise<Set<string>> {
  if (!tokens.length) return new Set();
  const res = await fetch(`${API_BASE}/imports/known`, {
    method: "POST", credentials: "include",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify({ tokens }),
  });
  if (res.status === 401) throw new UnauthorizedError();
  if (!res.ok) throw responseError(res);
  return new Set(((await res.json()) as { known: string[] }).known);
}

export async function copyPhotos(sources: PhotoSource[], onProgress: (done: number) => void): Promise<Picked> {
  const result: Picked = { added: 0, repeats: 0, unusable: 0, heic: false, full: false, more: false };
  const owner = (await getMeta<string>("owner")) ?? null;
  // Asks the browser not to clear these under storage pressure. Best effort.
  void navigator.storage?.persist?.().catch(() => {});
  const started = Date.now() * 1000;
  for (let i = 0; i < sources.length; i += CHUNK) {
    const chunk: { order: number; token: string; id: string; bytes: ArrayBuffer; type: string }[] = [];
    for (const [j, source] of sources.slice(i, i + CHUNK).entries()) {
      try {
        const file = await source();
        if (!file || (file.type && !file.type.startsWith("image/")) || !file.size || file.size > MAX_PHOTO_BYTES) throw new Error("unusable");
        const bytes = await file.arrayBuffer();
        if (isHeic(bytes)) { result.heic = true; throw new Error("unusable"); }
        const token = await tokenFor(bytes);
        const id = `${owner ?? ""}|${token}`;
        if (chunk.some((c) => c.id === id) || await hasPhoto(id)) result.repeats++;
        else chunk.push({ order: started + i + j, token, id, bytes, type: file.type || "image/jpeg" });
      } catch {
        result.unusable++;
      }
    }
    // Asked before storing, so picking a whole album again reaches the photos
    // that didn't fit last time. Offline, readDetails asks later instead.
    const known = await alreadyAdded(chunk.map((c) => c.token)).catch(() => new Set<string>());
    for (const { order, token, id, bytes, type } of chunk) {
      if (known.has(token)) { result.repeats++; continue; }
      if (result.added >= MAX_PER_PICK) { result.more = true; break; }
      try {
        await addPhoto({ id, token, owner, order, size: bytes.byteLength, md: null, state: "draft",
          thumb: await thumbnail(new Blob([bytes], { type })) }, { bytes, type });
        result.added++;
      } catch {
        result.full = true; // Quota: what is already copied stays usable.
        break;
      }
    }
    onProgress(Math.min(sources.length, i + CHUNK));
    if (result.more || result.full) break;
  }
  changed();
  return result;
}

let reading: Promise<number> | null = null;

/** Read every photo not read yet; returns how many turned out to be in the
 * Journal already. Without signal it stops and leaves the rest for next time,
 * rather than asking someone for a date the file has. */
export function readDetails(): Promise<number> {
  reading ??= readAll().finally(() => { reading = null; });
  return reading;
}

async function readAll(): Promise<number> {
  let todo = (await listOldPhotos()).filter((p) => p.state === "draft" && p.md === null);
  if (!todo.length) return 0;
  let repeats = 0;
  try {
    const known = new Set<string>();
    for (let i = 0; i < todo.length; i += 200) {
      for (const token of await alreadyAdded(todo.slice(i, i + 200).map((p) => p.token))) known.add(token);
    }
    const gone = todo.filter((p) => known.has(p.token));
    if (gone.length) await removePhotos(gone.map((p) => p.id));
    repeats = gone.length;
    todo = todo.filter((p) => !known.has(p.token));
  } catch (err) {
    if (err instanceof UnauthorizedError) throw err;
    if (!(err instanceof HttpError) || err.status >= 500 || err.status === 428) return 0;
  }
  let stop: unknown = null;
  async function reader() {
    for (let photo = todo.shift(); photo && !stop; photo = todo.shift()) {
      try {
        const blob = await bytesOf(photo.id);
        await updatePhotos([photo.id], { md: blob ? await fetchPhotoMetadata(blob) : NO_METADATA });
      } catch (err) {
        if (err instanceof HttpError && err.status < 500 && ![408, 428, 429].includes(err.status)) {
          await updatePhotos([photo.id], { md: NO_METADATA });
        } else stop = err;
      }
    }
  }
  await Promise.all(Array.from({ length: READERS }, reader));
  if (stop instanceof UnauthorizedError) throw stop;
  return repeats;
}
