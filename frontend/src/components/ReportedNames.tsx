import { useEffect, useState } from "react";
import { changeNames, getReportedNames, keepName, UnauthorizedError, type ReportedName } from "../api";
import { dogNumber } from "../dogLabel";
import { useReloadGuard } from "../update/reloadGuard";

/** Reported names, above the reported sightings. Shows nothing when there are
 * none, so the usual day looks as it did. */
export default function ReportedNames({ onUnauthorized }: { onUnauthorized: () => void }) {
  const [items, setItems] = useState<ReportedName[]>([]);
  const [reasons, setReasons] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useReloadGuard(busy || Object.values(reasons).some((r) => r.trim()));

  useEffect(() => {
    getReportedNames().then((r) => setItems(r.items)).catch((err) => {
      if (err instanceof UnauthorizedError) onUnauthorized();
      else setError("Couldn't load reported names.");
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const keyOf = (i: ReportedName) => `${i.individual_id} ${i.name}`;

  async function rule(item: ReportedName, keep: boolean) {
    const key = keyOf(item);
    setBusy(true);
    setError(null);
    try {
      if (keep) await keepName(item.individual_id, item.name, reasons[key].trim());
      else await changeNames(item.individual_id, "remove", item.name, reasons[key].trim());
      setItems((cur) => cur.filter((i) => i !== item));
      setReasons(({ [key]: _done, ...rest }) => rest);
    } catch (err) {
      if (err instanceof UnauthorizedError) onUnauthorized();
      else setError("Couldn't record the decision. Your reason is kept; try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      {error && <p className="mod-ops-notice" role="alert">{error}</p>}
      {items.length > 0 && (
        <div className="review">
          <div className="journal-head">{items.length} REPORTED NAME{items.length === 1 ? "" : "S"}</div>
          {items.map((item) => {
            const key = keyOf(item);
            const ready = !busy && !!reasons[key]?.trim();
            return (
              <div key={key} className="match-card">
                <div className="mod-meta">
                  <div className="line">
                    <strong>“{item.name}”</strong> · {item.settled ? "the name of" : "suggested for"} {dogNumber(item.number)}
                    <br />
                    {item.suggested_by.length > 0 && <>suggested by {item.suggested_by.join(", ")}<br /></>}
                    {item.reports} REPORT{item.reports === 1 ? "" : "S"}
                  </div>
                  <p className="mod-clock">
                    {item.overdue ? <strong>OVERDUE · </strong> : "Respond by "}
                    <time dateTime={item.response_due_at}>{new Date(item.response_due_at).toLocaleString()}</time>
                  </p>
                </div>
                {item.notes.length > 0 && <ul className="mod-notes">{item.notes.map((n, i) => <li key={i}>{n}</li>)}</ul>}
                <label className="mod-decision-reason">Decision reason (required)
                  <textarea aria-label={`Decision reason for ${item.name}`} rows={2} maxLength={400} value={reasons[key] ?? ""}
                    onChange={(e) => setReasons((cur) => ({ ...cur, [key]: e.target.value }))} />
                </label>
                <div className="match-actions">
                  <button className="btn-different" disabled={!ready} onClick={() => void rule(item, true)}>KEEP THE NAME</button>
                  <button className="btn-same" disabled={!ready} onClick={() => void rule(item, false)}>REMOVE THE NAME</button>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </>
  );
}
