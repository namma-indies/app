import { useCallback, useEffect, useMemo, useState } from "react";
import {
  getDogs, getUnmatched, UnauthorizedError,
  type Dog, type Sighting, type UnmatchedSighting,
} from "../api";
import { howToReEnable, locate, locateQuietly } from "../capture/geolocate";
import type { Place } from "../components/mapFrame";
import { dogName } from "../dogLabel";
import { formatTakenDay, type DatePrecision } from "../formatWhen";
import { isAround, whereAround } from "../street";
import { speciesNoun } from "../species";
import { onVisibilityChanged } from "../visibility";
import DogPage from "./DogPage";

/** The animals around you, each shown once.
 *
 * The map draws sightings, so a well-known dog is many pins. Here an animal a
 * person has matched is one card, at the place /dogs says they were last seen.
 * A sighting nobody has matched might be any of them or someone new, so those
 * sit below under their own heading and are never counted as animals.
 *
 * Latest seen first, not nearest first: other people's sightings are only
 * known to a ~1 km cell, and an order by distance would claim more than that.
 *
 * Where the person is standing is compared here and sent nowhere. */

const day = (d: string, precision?: DatePrecision) => formatTakenDay(`${d}T00:00:00`, precision);

/** Where they last logged an animal, for when the device won't say. */
function lastLogged(own: Sighting[]): Place | null {
  let best: Sighting | null = null;
  for (const s of own) {
    if (s.lat == null || s.lng == null) continue;
    if (!best || Date.parse(s.captured_at) > Date.parse(best.captured_at)) best = s;
  }
  return best && { lat: best.lat!, lng: best.lng! };
}

export default function MyStreet({ own, onUnauthorized }: { own: Sighting[]; onUnauthorized: () => void }) {
  const [data, setData] = useState<{ dogs: Dog[]; unmatched: UnmatchedSighting[] } | null>(null);
  const [failed, setFailed] = useState(false);
  // undefined while the device is being asked quietly; null when it won't say.
  const [here, setHere] = useState<Place | null | undefined>(undefined);
  const [locating, setLocating] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [openId, setOpenId] = useState<string | null>(null);

  const load = useCallback(() => {
    setFailed(false);
    Promise.all([getDogs(), getUnmatched()])
      .then(([d, u]) => setData({ dogs: d.dogs, unmatched: u.sightings }))
      .catch((err) => {
        if (err instanceof UnauthorizedError) onUnauthorized();
        else setFailed(true);
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(load, [load]);
  // Someone blocked or unblocked elsewhere changes who is on the list (#180).
  useEffect(() => onVisibilityChanged(load), [load]);
  useEffect(() => {
    let gone = false;
    // Only fills a gap: a tap on the button may have answered first.
    void locateQuietly().then((p) => { if (!gone) setHere((cur) => cur ?? p); });
    return () => { gone = true; };
  }, []);

  async function useHere() {
    setLocating(true);
    setProblem(null);
    const got = await locate();
    setLocating(false);
    if (got.ok) setHere({ lat: got.lat, lng: got.lng });
    else setProblem(got.reason === "denied" ? `Location is turned off for IndieDex. ${howToReEnable()}` : "Couldn't find where you are. Try again in a moment.");
  }

  const anchor = here ?? (here === null ? lastLogged(own) : null);
  const { dogs, unmatched } = useMemo(() => ({
    dogs: anchor ? (data?.dogs ?? []).filter((d) => isAround(anchor, d)) : [],
    unmatched: anchor ? (data?.unmatched ?? []).filter((s) => isAround(anchor, s)) : [],
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }), [data, anchor?.lat, anchor?.lng]);

  if (openId) {
    return <DogPage id={openId} onBack={() => setOpenId(null)} backLabel="My street" onOpen={setOpenId} onUnauthorized={onUnauthorized}
      faces={new Map((data?.dogs ?? []).map((d) => [d.id, d.photos[0]]))} />;
  }

  const locateButton = (
    <button className="link-btn" disabled={locating} onClick={() => void useHere()}>
      {locating ? "Finding you…" : "Use where I am now"}
    </button>
  );
  const problemNote = problem && <p className="hint" role="alert">{problem}</p>;

  if (failed && !data) return <div className="empty-state"><p role="alert">Couldn't load the animals around you.</p><button onClick={load}>Try again</button></div>;
  if (!data || here === undefined) return <div className="empty-state">LOOKING AROUND…</div>;
  if (!anchor) {
    return (
      <div className="empty-state">
        <span className="big">🐾</span>
        WHO LIVES AROUND YOU?
        <p>Your location is only used on this device, to find them.</p>
        {locateButton}
        {problemNote}
      </div>
    );
  }

  return (
    <div className="street">
      {failed && <p className="hint" role="alert">Couldn't refresh. Showing the last update. <button onClick={load}>Try again</button></p>}
      <div className="journal-head">
        {dogs.length === 0 ? "NO INDIES IDENTIFIED" : `${dogs.length} INDIE${dogs.length === 1 ? "" : "S"}`} {here ? "AROUND YOU" : "AROUND YOUR LAST SIGHTING"}
      </div>
      {!here && <p className="hint">{locateButton}</p>}
      {problemNote}
      {dogs.length > 0 && (
        <div className="street-grid">
          {dogs.map((d) => (
            <button key={d.id} className="street-dog" onClick={() => setOpenId(d.id)} aria-label={`${dogName(d)}: open their page`}>
              {d.photos[0] ? <img loading="lazy" src={d.photos[0]} alt="" /> : <div className="recognised-blank">🐾</div>}
              <span className="street-name">{dogName(d)}</span>
              <span className="street-line">last seen {day(d.last_seen, d.last_seen_precision)}<br />{whereAround(here, d)}</span>
            </button>
          ))}
        </div>
      )}
      {unmatched.length > 0 && (
        <section className="dog-section" aria-label="Not matched yet">
          <h3>NOT MATCHED YET · {unmatched.length} SIGHTING{unmatched.length === 1 ? "" : "S"}</h3>
          <p className="hint">{dogs.length > 0
            ? "Nobody has said who these are. Some may be the same animal, or one of those above."
            : "Nobody has said who these are. Some may be the same animal."}</p>
          <div className="dog-sightings">
            {unmatched.map((s, n) => (
              <figure key={n} className={s.mine ? "dog-sighting mine" : "dog-sighting"}>
                {s.thumb_url ? <img loading="lazy" src={s.thumb_url} alt={`${speciesNoun(s.species)} sighting`} /> : <div className="recognised-blank">🐾</div>}
                <figcaption>{day(s.day, s.date_precision)} · {s.mine ? "you" : s.observer ?? "someone else"}<br />{whereAround(here, s)}</figcaption>
              </figure>
            ))}
          </div>
        </section>
      )}
      {dogs.length === 0 && unmatched.length === 0 && <p className="hint">Nobody has logged an animal around here yet.</p>}
    </div>
  );
}
