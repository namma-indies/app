import { useEffect, useState } from "react";
import { getDog, HttpError, UnauthorizedError, type DogPage as Page, type DogPageSighting } from "../api";
import NameSuggestions from "../components/NameSuggestions";
import { apart } from "../components/Recognised";
import ShareDog from "../components/ShareDog";
import { dogName, dogNumber, dogTitle } from "../dogLabel";
import { dayKnown, formatDayRange, formatTaken, formatTakenDay } from "../formatWhen";
import { speciesNoun } from "../species";
import { byLine, companyHead, TAG_LABELS, whereLine } from "./Dogs";

/** One animal's own page.
 *
 * The card in DOGS is a summary; this is the entry. The latest photograph as
 * the plate, the facts under it, then the first and latest photographs side by
 * side (the then-and-now the recognition card shows once, kept here for good),
 * who they keep company with, and every sighting of them.
 *
 * Other people's sightings are listed with the day and the photograph only.
 * The server already withholds their time and place (routes/dogs.py), so a
 * page about one dog cannot be read as a schedule of where they are when.
 */

function caption(s: DogPageSighting): string {
  if (s.mine && s.captured_at) return [formatTaken(s.captured_at, s.date_precision), s.place].filter(Boolean).join(" · ");
  return `${formatTakenDay(`${s.day}T00:00:00`, s.date_precision)} · ${s.observer ?? "someone else"}`;
}

function whenOf(s: DogPageSighting): string {
  return s.captured_at ?? `${s.day}T12:00:00`;
}

export default function DogPage({
  id,
  onBack,
  backLabel = "All dogs",
  onOpen,
  onUnauthorized,
  faces,
}: {
  id: string;
  /** A face for each animal the list has loaded, for the company row. */
  faces?: Map<string, string | undefined>;
  onBack: () => void;
  /** Where `onBack` goes, when that is not the list in DOGS. */
  backLabel?: string;
  /** Open another animal's page (a companion). */
  onOpen: (id: string) => void;
  onUnauthorized: () => void;
}) {
  const [page, setPage] = useState<Page | null>(null);
  const [failed, setFailed] = useState<"missing" | "error" | null>(null);
  const [sharing, setSharing] = useState(false);

  useEffect(() => {
    let gone = false;
    setPage(null);
    setFailed(null);
    setSharing(false);
    getDog(id)
      .then((p) => { if (!gone) setPage(p); })
      .catch((err) => {
        if (gone) return;
        if (err instanceof UnauthorizedError) onUnauthorized();
        else setFailed(err instanceof HttpError && err.status === 404 ? "missing" : "error");
      });
    window.scrollTo?.(0, 0);
    return () => { gone = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  const back = <button className="link-btn review-back" onClick={onBack}>← {backLabel}</button>;
  if (failed === "missing") return <div className="empty-state">{back}THIS ANIMAL ISN'T IN YOUR GUIDE</div>;
  if (failed) return <div className="empty-state">{back}COULDN'T LOAD THEM — TRY AGAIN</div>;
  if (page === null) return <div className="empty-state">OPENING THE ENTRY…</div>;

  const pictured = page.sightings.filter((s) => s.thumb_url);
  const latest = pictured[0];
  const first = pictured[pictured.length - 1];
  const thenAndNow = latest && first && latest !== first && latest.day !== first.day;
  const noun = speciesNoun(page.species);
  // Only your own photographs go out on a picture (see ShareDog).
  const canShare = pictured.some((s) => s.mine && s.id);

  return (
    <article className="dog-page" aria-label={dogName(page)}>
      {back}
      <h2 className={page.name ? "dog-page-title" : "dog-page-title anon"}>{dogTitle(page)}</h2>
      {page.photos[0] && <img loading="lazy" className="dog-lead" src={page.photos[0]} alt={`${dogName(page)}, the latest photograph`} />}

      <div className="dog-meta">
        <div className="line">
          {page.sighting_count} SIGHTING{page.sighting_count === 1 ? "" : "S"} · {formatDayRange(page.first_seen, page.last_seen, undefined, page.first_seen_precision, page.last_seen_precision)}
          <br />
          {whereLine(page)}
        </div>
        {byLine(page) && <div className="dog-by">also {byLine(page)}</div>}
        {page.tags.length > 0 && (
          <div className="marks">
            {page.tags.map((t) => <span key={t} className="mk">{TAG_LABELS[t] ?? t.toUpperCase()}</span>)}
          </div>
        )}
      </div>

      {canShare && <button className="btn btn-secondary dog-share" onClick={() => setSharing(true)}>SHARE THIS {noun.toUpperCase()}</button>}
      {sharing && <ShareDog page={page} onClose={() => setSharing(false)} onUnauthorized={onUnauthorized} />}

      {page.suggested_names && (
        <NameSuggestions key={page.id} dog={page} names={page.suggested_names} onUnauthorized={onUnauthorized}
          onChange={(suggested_names) => setPage((p) => (p?.id === page.id ? { ...p, suggested_names } : p))} />
      )}

      {thenAndNow && (
        <section className="dog-section">
          <h3>THEN AND NOW</h3>
          <div className="recognised-pair">
            {[first, latest].map((s, n) => (
              <figure key={n} className="recognised-side">
                <img loading="lazy" src={s.thumb_url!} alt="" />
                <figcaption>
                  {formatTakenDay(whenOf(s), s.date_precision).toUpperCase()}
                  <span>{s.mine ? "YOU" : (s.observer ?? "someone else").toUpperCase()}</span>
                </figcaption>
              </figure>
            ))}
          </div>
          <div className="recognised-apart">THE SAME {noun.toUpperCase()}{dayKnown(first.date_precision) && dayKnown(latest.date_precision) && ` · ${apart(whenOf(first), whenOf(latest))}`}</div>
        </section>
      )}

      {page.company.length > 0 && (
        <section className="dog-section company">
          <div className="company-head">{companyHead(page)}</div>
          <div className="company-row">
            {page.company.map((c) => (
              <button key={c.id} className="companion" onClick={() => onOpen(c.id)} aria-label={`Open ${dogNumber(c.number)}`}>
                {faces?.get(c.id) ? <img loading="lazy" src={faces.get(c.id)} alt="" /> : <div className="company-blank">🐾</div>}
                <span className="company-name">{dogNumber(c.number)}</span>
                {c.together > 1 && <span className="company-times">{c.together} TIMES</span>}
              </button>
            ))}
          </div>
        </section>
      )}

      <section className="dog-section">
        <h3>EVERY SIGHTING</h3>
        <div className="dog-sightings">
          {page.sightings.map((s, n) => (
            <figure key={s.id ?? `other-${n}`} className={s.mine ? "dog-sighting mine" : "dog-sighting"}>
              {s.thumb_url ? <img loading="lazy" src={s.thumb_url} alt="" /> : <div className="recognised-blank">🐾</div>}
              <figcaption>{caption(s)}</figcaption>
            </figure>
          ))}
        </div>
        {page.sightings.length < page.sighting_count && (
          <p className="hint">The latest {page.sightings.length} of {page.sighting_count}.</p>
        )}
      </section>
    </article>
  );
}
