import { useEffect, useState } from "react";
import { getMe, setNameHidden, setPublicName, UnauthorizedError, type Me } from "../api";

/** The name other people see, and whether they see one at all. What it says
 * about that is always the server's answer: the withholding happens there. */
export default function YourName({ onClose, onSaved, onUnauthorized }: {
  onClose: () => void;
  /** After a change, with what the server now says. */
  onSaved?: (me: Me) => void;
  onUnauthorized: () => void;
}) {
  const [me, setMe] = useState<Me | null>(null);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);

  function fail(err: unknown, why = "Couldn’t do that just now. Try again.") {
    if (err instanceof UnauthorizedError) onUnauthorized();
    else setFailed(why);
  }

  useEffect(() => {
    getMe().then((found) => { setMe(found); setName(found.public_name ?? found.shown_name ?? ""); }).catch(fail);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function change(save: () => Promise<unknown>, explain = false) {
    setBusy(true);
    setFailed(null);
    try {
      await save();
      const now = await getMe();
      setMe(now);
      onSaved?.(now);
    } catch (err) {
      // The server says what is wrong with a name; nothing else has a reason to show.
      fail(err, explain && err instanceof Error && !/^request failed|fetch/i.test(err.message) ? err.message : undefined);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="viewer-overlay" onClick={onClose}>
      <div className="report-sheet" role="dialog" aria-label="Your name" onClick={(e) => e.stopPropagation()}>
        <h2>Your name</h2>
        {me === null && !failed && <p className="hint">Loading…</p>}
        {me && (
          <>
            <p className="hint" role="status">Other people see you as “{me.shown_name ?? "someone"}”.</p>
            <form className="name-form" onSubmit={(e) => { e.preventDefault(); void change(() => setPublicName(name), true); }}>
              <input aria-label="The name other people see" value={name} maxLength={40} autoComplete="nickname"
                placeholder="e.g. Priya" disabled={busy} onChange={(e) => setName(e.target.value)} />
              <button className="btn btn-primary" type="submit"
                disabled={busy || !name.trim() || name.trim() === me.public_name}>SAVE</button>
            </form>
            <label className="block-report">
              <input type="checkbox" checked={me.name_hidden === true} disabled={busy}
                onChange={(e) => { const next = e.target.checked; void change(() => setNameHidden(next)); }} />
              Hide my name from other people
            </label>
            <p className="hint">
              Either one covers everything you have already logged. If you hide your name, your sightings, photos and
              notes still show, moderators can still see it, and we won’t post your photos on @nammaindies.
            </p>
          </>
        )}
        {failed && <p className="signin-error" role="alert">{failed}</p>}
        <div className="actions-row">
          <button className="btn btn-secondary" onClick={onClose}>CLOSE</button>
        </div>
      </div>
    </div>
  );
}
