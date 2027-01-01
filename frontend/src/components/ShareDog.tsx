import { useEffect, useRef, useState } from "react";
import { getSharePhoto, UnauthorizedError, type DogPage } from "../api";
import { cardWords, drawDogCard, LINE_MAX } from "../dogCard";
import { dogName } from "../dogLabel";
import { sharePicture } from "../sharePicture";

/** A picture of one animal to send on WhatsApp or anywhere else (#93).
 *
 * Only your own photographs are offered: nobody else has agreed to theirs
 * leaving the app (#92), and the server refuses them too. What is shown is the
 * finished file itself, so nothing is sent that was not seen first. */
export default function ShareDog({ page, onClose, onUnauthorized }: {
  page: DogPage;
  onClose: () => void;
  onUnauthorized: () => void;
}) {
  const photos = page.sightings.filter((s) => s.mine && s.id && s.thumb_url);
  const [chosen, setChosen] = useState(photos[0]?.id ?? null);
  const [line, setLine] = useState("");
  const [card, setCard] = useState<{ blob: Blob; url: string } | null>(null);
  const [failed, setFailed] = useState<"draw" | "share" | null>(null);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const fetched = useRef(new Map<string, Blob>());

  // Drawn as soon as it can be, not on the tap: a browser only opens its share
  // sheet straight after one. While a change is being drawn there is no card,
  // so an older one can never be sent.
  useEffect(() => {
    if (!chosen) return;
    let gone = false;
    setCard(null);
    setFailed(null);
    setSaved(false);
    const timer = setTimeout(async () => {
      try {
        const photo = fetched.current.get(chosen) ?? await getSharePhoto(page.id, chosen);
        fetched.current.set(chosen, photo);
        const blob = await drawDogCard(photo, cardWords(page, line));
        if (!gone) setCard({ blob, url: URL.createObjectURL(blob) });
      } catch (err) {
        if (gone) return;
        if (err instanceof UnauthorizedError) onUnauthorized();
        else setFailed("draw");
      }
    }, line ? 350 : 0);
    return () => { gone = true; clearTimeout(timer); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [page, chosen, line]);

  useEffect(() => () => { if (card) URL.revokeObjectURL(card.url); }, [card]);

  async function send() {
    if (!card) return;
    setBusy(true);
    setFailed(null);
    try {
      const outcome = await sharePicture(card.blob);
      if (outcome === "shared") onClose();
      else setSaved(outcome === "saved");
    } catch {
      setFailed("share");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="viewer-overlay" onClick={onClose}>
      <div className="report-sheet share-sheet" role="dialog" aria-label={`Share ${dogName(page)}`} onClick={(e) => e.stopPropagation()}>
        <div className="share-preview" aria-busy={!card && !failed}>
          {card ? <img src={card.url} alt={`The picture of ${dogName(page)} that will be sent`} />
            : <span className="hint">{failed === "draw" ? "Couldn’t make the picture. Close this and try again." : "Making the picture…"}</span>}
        </div>
        {photos.length > 1 && (
          <div className="share-photos" role="group" aria-label="Which photograph">
            {photos.map((s, n) => (
              <button key={s.id} aria-pressed={s.id === chosen} aria-label={`Photograph ${n + 1}`} onClick={() => setChosen(s.id)}>
                <img src={s.thumb_url!} alt="" />
              </button>
            ))}
          </div>
        )}
        <label>
          <span className="report-note-label">A line about them, if you like</span>
          <textarea rows={2} maxLength={LINE_MAX} value={line} onChange={(e) => setLine(e.target.value)} placeholder="Scared of crackers, fond of rusk." />
        </label>
        <p className="hint">Where they live is left off. Please don’t write it in either.</p>
        {failed === "share" && <p className="signin-error" role="alert">Couldn’t open the share sheet. Try again.</p>}
        {saved && <p className="hint" role="status">Saved to your downloads.</p>}
        <div className="actions-row">
          <button className="btn btn-secondary" onClick={onClose}>CLOSE</button>
          <button className="btn btn-primary" onClick={() => void send()} disabled={!card || busy}>SHARE</button>
        </div>
      </div>
    </div>
  );
}
