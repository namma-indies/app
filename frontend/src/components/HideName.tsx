import { useEffect, useState } from "react";
import { getMe, setNameHidden, UnauthorizedError } from "../api";

/** Keep your name off what other people see. Saved as it is ticked, and only
 * shown as ticked once the server has it: the hiding happens there. */
export default function HideName({ onClose, onUnauthorized }: {
  onClose: () => void;
  onUnauthorized: () => void;
}) {
  const [hidden, setHidden] = useState<boolean | null>(null);
  const [name, setName] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  function fail(err: unknown) {
    if (err instanceof UnauthorizedError) onUnauthorized();
    else setFailed(true);
  }

  useEffect(() => {
    getMe().then((me) => { setName(me.display_name); setHidden(me.name_hidden === true); }).catch(fail);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function change(next: boolean) {
    setBusy(true);
    setFailed(false);
    try {
      setHidden((await setNameHidden(next)).name_hidden);
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="viewer-overlay" onClick={onClose}>
      <div className="report-sheet" role="dialog" aria-label="Hide my name" onClick={(e) => e.stopPropagation()}>
        <h2>Hide my name</h2>
        {hidden === null && !failed && <p className="hint">Loading…</p>}
        {hidden !== null && (
          <>
            <p className="hint" role="status">
              {hidden
                ? "Other people see “someone” where your name would be."
                : `Other people see ${name ? `“${name}”` : "your name"} on the sightings you log.`}
            </p>
            <label className="block-report">
              <input type="checkbox" checked={hidden} disabled={busy} onChange={(e) => void change(e.target.checked)} />
              Hide my name from other people
            </label>
            <p className="hint">
              This covers everything you have already logged. Your sightings, photos and notes still show.
              Moderators can still see your name, and we won’t post your photos on @nammaindies while it’s hidden.
            </p>
          </>
        )}
        {failed && <p className="signin-error" role="alert">Couldn’t do that just now. Try again.</p>}
        <div className="actions-row">
          <button className="btn btn-secondary" onClick={onClose}>CLOSE</button>
        </div>
      </div>
    </div>
  );
}
