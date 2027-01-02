import { useEffect, useState } from "react";
import {
  banObserver,
  getFlaggedQueue,
  getModerationQueue,
  reviewSighting,
  ruleOnAnimal,
  UnauthorizedError,
  type FlaggedItem,
  type ModerationItem,
  type ReportReason,
} from "../api";
import { formatTaken } from "../formatWhen";
import { speciesNoun, speciesWithArticle } from "../species";
import { ModerationAlerts, ModerationAudit } from "../components/ModerationOperations";
import Grievances from "../components/Grievances";
import ReportedNames from "../components/ReportedNames";
import { useReloadGuard } from "../update/reloadGuard";
import HeldQueue from "./HeldQueue";

/** The queue of reported sightings, for whoever holds `trust_tier='moderator'`.
 *
 * This is the half of a report mechanism that usually does not get built. A
 * report button with nothing behind it satisfies a store reviewer reading a
 * screenshot and satisfies nobody standing in front of a dog that should not be
 * on a public map.
 *
 * Two verdicts, deliberately no third. `KEEP` puts the sighting back and makes
 * that decision sticky, so a later report records itself and surfaces here
 * again without silently taking the photo down. `HIDE` takes it off every
 * shared surface and stops it seeding identities in re-ID. Neither deletes
 * anything: the photograph is evidence of something that happened, hiding is
 * reversible, deletion is not.
 *
 * A second, independent queue lives behind the toggle below: sightings the
 * animal detector itself is unsure about, ordered least animal-like first.
 * It is not only a safety net over the hiding threshold — it is how the
 * threshold gets chosen. A histogram says where scores cluster; it cannot say
 * where the detector starts being wrong. Walking this list from the bottom
 * up does: the moderator stops being able to say "no animal" at some point,
 * and that point is the threshold. The list order is therefore load-bearing
 * -- never re-sort it client-side. An animal verdict here never touches
 * `review_status`: being reported and having no animal in the frame at all
 * are different questions, decided independently.
 */

const REASON_LABELS: Record<ReportReason, (species?: string | null) => string> = {
  endangers_dog: (species) => `PUTS THE ${speciesNoun(species).toUpperCase()} AT RISK`,
  offensive: () => "OFFENSIVE",
  people_privacy: () => "PEOPLE / PRIVACY",
  sexual_content: () => "SEXUAL CONTENT",
  illegal_content: () => "ILLEGAL CONTENT",
  not_a_dog: (species) => `NOT ${speciesWithArticle(species).toUpperCase()}`,
  wrong_place: () => "WRONG PLACE/TIME",
  other: () => "OTHER",
};

export default function Moderation({ onUnauthorized }: { onUnauthorized: () => void }) {
  const [queue, setQueue] = useState<"reported" | "flagged" | "held" | "audit" | "grievances">(() =>
    new URLSearchParams(window.location.search).get("queue") === "grievances" ? "grievances" : "reported");
  const [reasons, setReasons] = useState<Record<string, string>>({});
  const [now, setNow] = useState(Date.now);
  const [items, setItems] = useState<ModerationItem[] | null>(null);
  const [flaggedItems, setFlaggedItems] = useState<FlaggedItem[] | null>(null);
  // Kept separate rather than one shared `failed` flag: the two queues fetch
  // independently, and a network hiccup on one must not strand a moderator
  // who is mid-way through the other -- the toggle has to survive either
  // failure so they can always get back to the queue that did load.
  const [failedReported, setFailedReported] = useState(false);
  const [failedFlagged, setFailedFlagged] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  useReloadGuard(busy !== null || [...(items ?? []), ...(flaggedItems ?? [])]
    .some((item) => !!reasons[item.sighting_id]?.trim()));

  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 60_000);
    return () => clearInterval(timer);
  }, []);

  function decisionReason(id: string) {
    return <label className="mod-decision-reason">Decision reason (required)
      <textarea aria-label="Decision reason" rows={2} maxLength={500}
        value={reasons[id] ?? ""} onChange={(e) => setReasons((cur) => ({ ...cur, [id]: e.target.value }))} />
    </label>;
  }

  useEffect(() => {
    getModerationQueue()
      .then((r) => setItems(r.items))
      .catch((err) => {
        if (err instanceof UnauthorizedError) onUnauthorized();
        else setFailedReported(true);
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (queue !== "flagged" || flaggedItems !== null) return;
    // Clear a stale failure before trying again. The retry itself is driven
    // by toggling away and back (flaggedItems stays null after a failed
    // fetch, so the guard above lets the effect refire on the next `queue`
    // change) -- but without this, a successful retry's data would render
    // underneath a `failedFlagged` check that never got told to stop firing.
    // Safe against a render loop: this effect's only dependency is `queue`,
    // so setting state here does not re-trigger it.
    setFailedFlagged(false);
    getFlaggedQueue()
      .then((r) => setFlaggedItems(r.items))
      .catch((err) => {
        if (err instanceof UnauthorizedError) onUnauthorized();
        else setFailedFlagged(true);
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [queue]);

  /** A ban hides everything this person logged, for everyone (#180). */
  async function ban(item: ModerationItem) {
    if (!item.observer_id) return;
    const reason = prompt(`Ban ${item.observer ?? "this person"}? Everything they logged is hidden from everyone, any of their photos we posted on X are taken down, and they can't sign in. You can lift it under STATS. Reason (for the record):`);
    if (!reason?.trim()) return;
    setBusy(item.sighting_id);
    try {
      await banObserver(item.observer_id, reason.trim());
      // Their reports stay to be ruled on, marked as from a banned account.
      setItems((cur) => (cur ?? []).map((x) => x.observer_id === item.observer_id ? { ...x, observer_banned: true } : x));
    } catch (err) {
      if (err instanceof UnauthorizedError) onUnauthorized();
      else alert(err instanceof Error ? err.message : "Couldn't ban just now.");
    } finally {
      setBusy(null);
    }
  }

  async function decide(item: ModerationItem, verdict: "valid" | "rejected") {
    setActionError(null);
    setBusy(item.sighting_id);
    try {
      await reviewSighting(item.sighting_id, verdict, reasons[item.sighting_id].trim());
      // Drop it rather than refetching, so the queue does not reorder under
      // someone working down it.
      setItems((cur) => (cur ?? []).filter((x) => x.sighting_id !== item.sighting_id));
    } catch (err) {
      if (err instanceof UnauthorizedError) onUnauthorized();
      else setActionError("Couldn't record the decision. Your reason is kept; try again.");
    } finally {
      setBusy(null);
    }
  }

  async function decideAnimal(item: FlaggedItem, verdict: "animal" | "no_animal") {
    setActionError(null);
    setBusy(item.sighting_id);
    try {
      await ruleOnAnimal(item.sighting_id, verdict, reasons[item.sighting_id].trim());
      // Same reasoning as the reported queue: drop locally, don't refetch, so
      // the order someone is walking does not shift under them.
      setFlaggedItems((cur) => (cur ?? []).filter((x) => x.sighting_id !== item.sighting_id));
    } catch (err) {
      if (err instanceof UnauthorizedError) onUnauthorized();
      else setActionError("Couldn't record the decision. Your reason is kept; try again.");
    } finally {
      setBusy(null);
    }
  }

  const toggle = (
    <>
    <ModerationAlerts onUnauthorized={onUnauthorized} />
    {actionError && <p className="mod-ops-notice" role="alert">{actionError}</p>}
    <div className="scope-toggle">
      <button className={queue === "reported" ? "active" : ""} onClick={() => setQueue("reported")}>
        REPORTED
      </button>
      <button className={queue === "flagged" ? "active" : ""} onClick={() => setQueue("flagged")}>
        NOT ANIMALS
      </button>
      <button className={queue === "held" ? "active" : ""} onClick={() => setQueue("held")}>
        HELD
      </button>
      <button className={queue === "audit" ? "active" : ""} onClick={() => setQueue("audit")}>
        AUDIT LOG
      </button>
      <button className={queue === "grievances" ? "active" : ""} onClick={() => setQueue("grievances")}>
        GRIEVANCES
      </button>
    </div>
    {queue === "reported" && <ReportedNames onUnauthorized={onUnauthorized} />}
    </>
  );

  if (queue === "audit") return <>{toggle}<ModerationAudit onUnauthorized={onUnauthorized} /></>;
  if (queue === "grievances") return <>{toggle}<Grievances onUnauthorized={onUnauthorized} /></>;
  // Uploads screening stopped before anyone else saw them (#181).
  if (queue === "held") {
    return (
      <>
        {toggle}
        <HeldQueue onUnauthorized={onUnauthorized} />
      </>
    );
  }

  if (queue === "flagged") {
    if (failedFlagged) {
      return (
        <>
          {toggle}
          <div className="empty-state">COULDN'T LOAD THE QUEUE — TRY AGAIN</div>
        </>
      );
    }

    if (flaggedItems === null) {
      return (
        <>
          {toggle}
          <div className="empty-state">READING THE DETECTOR'S DOUBTS…</div>
        </>
      );
    }

    if (flaggedItems.length === 0) {
      return (
        <>
          {toggle}
          <div className="empty-state">
            <span className="big">🐾</span>
            NOTHING BELOW THE DOUBT LINE —<br />
            EITHER THE RESCORE HASN'T RUN, OR<br />
            THE DETECTOR IS SURE ABOUT EVERYTHING
          </div>
        </>
      );
    }

    return (
      <>
        {toggle}
        <div className="review">
          <div className="journal-head">
            {flaggedItems.length} TO CHECK · LEAST ANIMAL-LIKE FIRST
          </div>
          {flaggedItems.map((item) => (
            <div key={item.sighting_id} className="match-card">
              <div className="mod-head">
                {item.thumb_url ? (
                  <img className="mod-thumb" src={item.thumb_url} alt="flagged sighting" />
                ) : (
                  <div className="match-blank">🐾</div>
                )}
                <div className="mod-meta">
                  <div className="line">
                    {formatTaken(item.captured_at, item.date_precision)}
                    <br />
                    {item.observer ? `logged by ${item.observer}` : "observer unknown"}
                    <br />
                    DOG {item.dog?.toFixed(2) ?? "—"} · CAT {item.cat?.toFixed(2) ?? "—"}
                  </div>
                </div>
              </div>

              {decisionReason(item.sighting_id)}
              <div className="match-actions">
                <button
                  className="btn-different"
                  disabled={busy === item.sighting_id || !reasons[item.sighting_id]?.trim()}
                  onClick={() => decideAnimal(item, "animal")}
                >
                  THERE IS AN ANIMAL
                </button>
                <button
                  className="btn-same"
                  disabled={busy === item.sighting_id || !reasons[item.sighting_id]?.trim()}
                  onClick={() => decideAnimal(item, "no_animal")}
                >
                  NO ANIMAL
                </button>
              </div>
            </div>
          ))}
        </div>
      </>
    );
  }

  if (failedReported) {
    return (
      <>
        {toggle}
        <div className="empty-state">COULDN'T LOAD THE QUEUE — TRY AGAIN</div>
      </>
    );
  }

  if (items === null) {
    return (
      <>
        {toggle}
        <div className="empty-state">READING REPORTS…</div>
      </>
    );
  }

  if (items.length === 0) {
    return (
      <>
        {toggle}
        <div className="empty-state">
          <span className="big">🛡️</span>
          NOTHING REPORTED —<br />
          FLAGGED SIGHTINGS APPEAR HERE
        </div>
      </>
    );
  }

  return (
    <>
      {toggle}
      <div className="review">
        <div className="journal-head">
          {items.length} REPORTED SIGHTING{items.length === 1 ? "" : "S"}
        </div>
        {items.map((item) => (
          <div key={item.sighting_id} className="match-card">
            <div className="mod-head">
              {item.thumb_url ? (
                <img className="mod-thumb" src={item.thumb_url} alt="reported sighting" />
              ) : (
                <div className="match-blank">🐾</div>
              )}
              <div className="mod-meta">
                <div className="line">
                  {formatTaken(item.captured_at, item.date_precision)}
                  <br />
                  {item.observer ? `logged by ${item.observer}` : "observer unknown"}
                  {item.observer_banned && <strong> · BANNED ACCOUNT</strong>}
                  <br />
                  {item.report_count} REPORT{item.report_count === 1 ? "" : "S"}
                  {(item.reported_after_review ?? item.review_status === "valid") && " · REPORTED AGAIN AFTER REVIEW"}
                </div>
                {item.response_due_at && <p className="mod-clock" role="status">
                  {item.severe && <strong>URGENT · </strong>}
                  {item.first_reported_at && `Reported ${Math.max(0, Math.floor((now - Date.parse(item.first_reported_at)) / 60_000))} min ago · `}
                  {(item.overdue || now >= Date.parse(item.response_due_at)) ? <strong>OVERDUE · </strong> : "Respond by "}
                  <time dateTime={item.response_due_at}>{new Date(item.response_due_at).toLocaleString()}</time>
                </p>}
                <div className="marks">
                  {[...new Set(item.reasons)].map((r) => (
                    <span key={r} className="mk">
                      {REASON_LABELS[r]?.(item.species) ?? r}
                    </span>
                  ))}
                </div>
              </div>
            </div>

            {item.notes.length > 0 && (
              <ul className="mod-notes">
                {item.notes.map((n, i) => (
                  <li key={i}>{n}</li>
                ))}
              </ul>
            )}

            {decisionReason(item.sighting_id)}
            <div className="match-actions">
              <button
                className="btn-different"
                disabled={busy === item.sighting_id || !reasons[item.sighting_id]?.trim()}
                onClick={() => decide(item, "valid")}
              >
                KEEP IT
              </button>
              <button
                className="btn-same"
                disabled={busy === item.sighting_id || !reasons[item.sighting_id]?.trim()}
                onClick={() => decide(item, "rejected")}
              >
                HIDE IT
              </button>
            </div>
            {item.observer_id && !item.observer_banned && (
              <button className="link-btn" disabled={busy === item.sighting_id} onClick={() => void ban(item)}>
                Ban {item.observer ?? "this person"}
              </button>
            )}
          </div>
        ))}
      </div>
    </>
  );
}
