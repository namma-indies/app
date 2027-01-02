import { useEffect, useMemo, useRef, useState } from "react";
import { UnauthorizedError } from "../api";
import type { GivenDate } from "../capture/roughDate";
import { resolveCapturedAt } from "../capture/importOrigin";
import { choosePhotosIfNative, isNative } from "../capture/takePhoto";
import LocationPicker from "../components/LocationPicker";
import WhenPicker from "../components/WhenPicker";
import { formatTakenDay, formatWhen } from "../formatWhen";
import { useReloadGuard } from "../update/reloadGuard";
import { copyPhotos, MAX_PER_PICK, readDetails, refreshOwner, type Picked, type PhotoSource } from "./intake";
import {
  clearProgress, getMeta, getProgress, hasPlace, listOldPhotos, onOldPhotosChanged, originOf, queuePhotos,
  removePhotos, takenAt, updatePhotos, type OldPhoto, type Progress,
} from "./store";
import { sendOldPhotos } from "./uploader";
import "./oldPhotos.css";

const count = (n: number) => `${n} ${n === 1 ? "photo" : "photos"}`;

function Thumb({ photo }: { photo: OldPhoto }) {
  const [url, setUrl] = useState<string>();
  const thumb = photo.thumb;
  useEffect(() => {
    if (!thumb) return;
    const made = URL.createObjectURL(new Blob([thumb.bytes], { type: thumb.type }));
    setUrl(made);
    return () => URL.revokeObjectURL(made);
  // The bytes never change for one photo; the object does on every refresh.
  }, [photo.id]);
  return url ? <img src={url} alt="" /> : <span className="old-blank" aria-hidden="true">?</span>;
}

/** Photos missing the same thing. Tap the ones that share an answer (or a whole
 * day at once), then give it once. */
function MissingSection({ title, hint, photos, children }: {
  title: string;
  hint: string;
  photos: OldPhoto[];
  children: (chosen: string[]) => React.ReactNode;
}) {
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const chosen = photos.filter((p) => picked.has(p.id)).map((p) => p.id);
  const all = chosen.length === photos.length;

  const days = useMemo(() => {
    const byDay = new Map<string, OldPhoto[]>();
    for (const photo of [...photos].sort((a, b) => (takenAt(a) ?? "").localeCompare(takenAt(b) ?? ""))) {
      const at = takenAt(photo);
      const day = at ? formatTakenDay(at, photo.when?.precision) : "";
      byDay.set(day, [...(byDay.get(day) ?? []), photo]);
    }
    return [...byDay];
  }, [photos]);

  function toggle(ids: string[]) {
    setPicked((prev) => {
      const next = new Set(prev);
      const on = ids.every((id) => next.has(id));
      for (const id of ids) { if (on) next.delete(id); else next.add(id); }
      return next;
    });
  }

  return (
    <section className="old-section">
      <h3>{title}</h3>
      <p className="hint">{hint}</p>
      {photos.length > 1 && (
        <button type="button" className="link-btn" onClick={() => toggle(photos.map((p) => p.id))}>
          {all ? "Select none" : `Select all ${photos.length}`}
        </button>
      )}
      {days.map(([day, members]) => (
        <div key={day}>
          {day && (
            <button type="button" className="old-day" onClick={() => toggle(members.map((p) => p.id))}
              aria-label={`Select ${day}`}>{day}</button>
          )}
          <div className="old-grid">
            {members.map((photo, i) => (
              <button type="button" key={photo.id} className="old-thumb" aria-pressed={picked.has(photo.id)}
                aria-label={`${day || "Undated"} photo ${i + 1}`} onClick={() => toggle([photo.id])}>
                <Thumb photo={photo} />
              </button>
            ))}
          </div>
        </div>
      ))}
      <div className="old-actions">
        {children(chosen)}
        <button type="button" className="link-btn old-remove" disabled={!chosen.length}
          onClick={() => void removePhotos(chosen)}>Leave out</button>
      </div>
    </section>
  );
}

function WhenForm({ chosen }: { chosen: string[] }) {
  const [when, setWhen] = useState<GivenDate | null>(null);
  const [error, setError] = useState<string | null>(null);
  function save() {
    const at = when && resolveCapturedAt(when.local, null);
    if (!at) { setError("Please give a date, even a rough one."); return; }
    if (Date.parse(at) > Date.now()) { setError("Please choose a time that isn't in the future."); return; }
    setError(null);
    void updatePhotos(chosen, { when: when! });
  }
  return (
    <>
      <WhenPicker id="old-when" label="When were these taken?" kind="month"
        onChange={(given) => { setWhen(given); setError(null); }} />
      <button type="button" className="btn btn-primary" disabled={!chosen.length || !when} onClick={save}>
        {chosen.length ? `Set for ${count(chosen.length)}` : "Tap photos first"}
      </button>
      {error && <p className="hint import-error" role="alert">{error}</p>}
    </>
  );
}

function pickedSummary(p: Picked): string | null {
  const parts = [
    p.repeats > 0 && `${count(p.repeats)} already added, so skipped.`,
    p.unusable > 0 && `${count(p.unusable)} couldn't be used.`,
    p.heic && "iPhone HEIC files need saving as JPEG first.",
    p.full && "This device ran out of room. Add these, then pick the rest.",
    p.more && `That's ${MAX_PER_PICK}, the most in one go. Add these, then pick the same album again for the rest.`,
  ].filter(Boolean);
  return parts.length ? parts.join(" ") : null;
}

/** "Add many old photos at once": its link on the capture screen, and its sheet. */
export default function OldPhotos() {
  const [photos, setPhotos] = useState<OldPhoto[]>([]);
  const [progress, setProgress] = useState<Progress>({ total: 0, saved: 0, already: 0 });
  const [pausedUntil, setPausedUntil] = useState(0);
  const [open, setOpen] = useState(false);
  const [copying, setCopying] = useState<{ done: number; of: number } | null>(null);
  const [reading, setReading] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [placing, setPlacing] = useState<string[] | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const alive = useRef(true);
  useReloadGuard(open || !!copying);

  useEffect(() => {
    alive.current = true;
    async function refresh() {
      try {
        const [list, done, paused] = await Promise.all([listOldPhotos(), getProgress(), getMeta<number>("retry_at")]);
        if (!alive.current) return;
        setPhotos(list);
        setProgress(done);
        setPausedUntil(paused ?? 0);
      } catch {
        // No IndexedDB here: nothing is waiting, and picking will say so.
      }
    }
    const stop = onOldPhotosChanged(() => void refresh());
    void refresh();
    // This screen appears right after signing in, when waiting photos can go.
    void sendOldPhotos();
    return () => { alive.current = false; stop(); };
  }, []);

  async function read() {
    setReading(true);
    try {
      const repeats = await readDetails();
      if (repeats && alive.current) setNotice(`${count(repeats)} already in your Journal, so skipped.`);
    } catch (err) {
      if (alive.current && err instanceof UnauthorizedError) setNotice("Session expired. Sign in again; your photos are kept here.");
    } finally {
      if (alive.current) setReading(false);
    }
  }

  // Reading needs signal. Try on opening, and again when it comes back.
  useEffect(() => {
    if (!open) return;
    const go = () => void refreshOwner().catch(() => {}).then(read);
    go();
    window.addEventListener("online", go);
    return () => window.removeEventListener("online", go);
  }, [open]);

  async function take(sources: PhotoSource[]) {
    if (!sources.length) return;
    setNotice(null);
    setCopying({ done: 0, of: sources.length });
    try {
      // First, so a new person on this phone never adds to someone else's pile.
      await refreshOwner().catch(() => {});
      const picked = await copyPhotos(sources, (done) => alive.current && setCopying({ done, of: sources.length }));
      if (alive.current) setNotice(pickedSummary(picked));
    } catch {
      if (alive.current) setNotice("Couldn't copy these photos. Try again.");
    } finally {
      if (alive.current) setCopying(null);
    }
    await read();
  }

  async function pick() {
    if (isNative()) {
      try {
        await take((await choosePhotosIfNative(MAX_PER_PICK)) ?? []);
      } catch {
        setNotice("Couldn't open your gallery. Try again.");
      }
      return;
    }
    inputRef.current?.click();
  }

  const drafts = photos.filter((p) => p.state === "draft");
  const unread = drafts.filter((p) => !p.md);
  const ready = drafts.filter((p) => originOf(p));
  const undated = drafts.filter((p) => p.md && !takenAt(p));
  const unplaced = drafts.filter((p) => p.md && takenAt(p) && !originOf(p));
  const filledIn = drafts.filter((p) => p.when || p.place || p.placeless);
  const queued = photos.filter((p) => p.state === "queued");
  const failed = photos.filter((p) => p.state === "failed");

  async function add() {
    await queuePhotos(ready.map((p) => p.id));
    setNotice(null);
    void sendOldPhotos();
  }

  const done = progress.saved + progress.already;
  const finished = !queued.length && done > 0 && (
    <p className="hint" role="status">
      {count(progress.saved)} added to your Journal.
      {progress.already > 0 && ` ${count(progress.already)} were there already.`}{" "}
      <button type="button" className="link-btn" onClick={() => void clearProgress()}>OK</button>
    </p>
  );
  const sending = queued.length > 0 && (
    <p className="hint" role="status">
      Adding old photos: {done} of {progress.total} saved.
      {pausedUntil > Date.now() && ` Paused until ${formatWhen(pausedUntil)}, to leave room for new sightings.`}
    </p>
  );

  return (
    <>
      <button type="button" className="link-btn" onClick={() => setOpen(true)}>
        {drafts.length ? `${count(drafts.length)} waiting for you to finish adding` : "or add many old photos at once"}
      </button>
      {!open && (sending || finished)}
      {!open && failed.length > 0 && (
        <button type="button" className="link-btn" onClick={() => setOpen(true)}>{count(failed.length)} couldn't be added</button>
      )}

      {open && (
        <div className="viewer-overlay">
          <div className="old-sheet" role="dialog" aria-label="Add old photos">
            <input ref={inputRef} type="file" accept="image/*" multiple aria-label="choose old photos" hidden
              onChange={(e) => {
                const files = Array.from(e.target.files ?? []);
                e.target.value = "";
                void take(files.map((file) => async () => file));
              }} />
            <span className="spot-label">OLD PHOTOS</span>
            {!drafts.length && !copying && (
              <p className="hint">
                Pick as many as you like, up to {MAX_PER_PICK} at a time. Each keeps the date and place it was taken,
                and becomes its own entry in your Journal. We'll only ask about what a photo doesn't say.
              </p>
            )}
            {copying ? (
              <p className="hint" role="status">Copying {copying.done} of {copying.of}. Keep this open until it's done.</p>
            ) : (
              <button type="button" className={drafts.length ? "link-btn" : "btn btn-primary"} onClick={() => void pick()}>
                {drafts.length ? "Pick more" : "Pick photos"}
              </button>
            )}
            {notice && <p className="hint" role="status">{notice}</p>}
            {sending || finished}

            {unread.length > 0 && !copying && (
              <section className="old-section">
                <p className="hint" role="status">
                  {reading ? `Reading dates and places: ${unread.length} to go.`
                    : `${count(unread.length)} saved on this device. We need a connection to read when and where they were taken.`}
                </p>
                {!reading && <button type="button" className="link-btn" onClick={() => void read()}>Try now</button>}
              </section>
            )}

            {undated.length > 0 && (
              <MissingSection title={`No date (${undated.length})`} photos={undated}
                hint="These don't say when they were taken. Tap the ones from the same time and give it once. Roughly is fine.">
                {(chosen) => <WhenForm chosen={chosen} />}
              </MissingSection>
            )}
            {unplaced.length > 0 && (
              <MissingSection title={`No place (${unplaced.length})`} photos={unplaced}
                hint="These don't say where. Tap the ones from the same street, or tap a day to take all of it.">
                {(chosen) => (
                  <>
                    <button type="button" className="btn btn-primary" disabled={!chosen.length} onClick={() => setPlacing(chosen)}>
                      {chosen.length ? `Set place for ${count(chosen.length)}` : "Tap photos first"}
                    </button>
                    <button type="button" className="link-btn" disabled={!chosen.length}
                      onClick={() => void updatePhotos(chosen, { placeless: true })}>Skip the place</button>
                  </>
                )}
              </MissingSection>
            )}

            {ready.length > 0 && (
              <section className="old-section">
                <h3>Ready ({ready.length})</h3>
                <p className="hint">Tap × on any that isn't a street dog or cat.</p>
                <div className="old-grid">
                  {ready.map((photo) => (
                    <div className="old-thumb" key={photo.id}>
                      <Thumb photo={photo} />
                      <button type="button" className="thumb-remove" aria-label={`Leave out photo from ${formatWhen(takenAt(photo)!)}`}
                        onClick={() => void removePhotos([photo.id])}>×</button>
                      <span>{formatTakenDay(takenAt(photo)!, photo.when?.precision)}{hasPlace(photo) ? "" : " · no place"}</span>
                    </div>
                  ))}
                </div>
              </section>
            )}
            {filledIn.length > 0 && (
              <button type="button" className="link-btn"
                onClick={() => void updatePhotos(filledIn.map((p) => p.id), { when: undefined, place: undefined, placeless: undefined })}>
                Undo what I filled in ({filledIn.length})
              </button>
            )}

            {failed.length > 0 && (
              <section className="old-section">
                <h3>Couldn't be added ({failed.length})</h3>
                <div className="old-grid">
                  {failed.map((photo) => <div className="old-thumb" key={photo.id}><Thumb photo={photo} /></div>)}
                </div>
                <div className="old-actions">
                  <button type="button" className="link-btn" onClick={() => void queuePhotos(failed.map((p) => p.id)).then(sendOldPhotos)}>Try again</button>
                  <button type="button" className="link-btn old-remove" onClick={() => void removePhotos(failed.map((p) => p.id))}>Leave out</button>
                </div>
              </section>
            )}

            {queued.length > 0 && <p className="hint">You can close this. Photos are sent while the app is open, after any new sightings.</p>}
            <div className="actions-row old-foot">
              <button type="button" className="btn btn-secondary" disabled={!!copying} onClick={() => { setOpen(false); setNotice(null); }}>
                {drafts.length ? "Finish later" : "Close"}
              </button>
              {ready.length > 0 && (
                <button type="button" className="btn btn-primary" disabled={!!copying} onClick={() => void add()}>
                  Add {count(ready.length)}
                </button>
              )}
            </div>
          </div>
        </div>
      )}
      {placing && (
        <LocationPicker initial={null} onClose={() => setPlacing(null)}
          onPick={(place) => {
            if (place) void updatePhotos(placing, { place: { lat: place.lat, lng: place.lng }, placeless: undefined });
            setPlacing(null);
          }} />
      )}
    </>
  );
}
