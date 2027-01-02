import { useEffect, useMemo, useState } from "react";
import {
  getDex,
  getMap,
  getMe,
  setSightingShared,
  UnauthorizedError,
  deleteVoiceNote,
  redoTranscript,
  isUsed,
  notePending,
  type Sighting,
  type Suggestion,
} from "../api";
import DeleteSighting from "../components/DeleteSighting";
import BlockSheet from "../components/BlockSheet";
import { onVisibilityChanged } from "../visibility";
import AddVoiceNote, { laterNotesOffered, type LaterNotesConfig } from "../components/AddVoiceNote";
import PhotoDescription, { describedAlt } from "../components/PhotoDescription";
import SuggestedDetails from "../components/SuggestedDetails";
import Transcript from "../components/Transcript";
import SuggestionFlow from "../components/SuggestionFlow";
import SightingFrames from "../components/SightingFrames";
import DogMap from "../components/DogMap";
import CaptureReview from "../components/CaptureReview";
import { getCaptures, type CaptureSummary } from "../captureApi";
import ReportSheet from "../components/ReportSheet";
import { speciesNoun } from "../species";
import Dogs from "./Dogs";
import MyStreet from "./MyStreet";
import Recognised from "../components/Recognised";
import { dogName, dogTitle } from "../dogLabel";
import { useProcessingFeed } from "../useProcessingFeed";
import { isProcessing, processingLabel } from "../processing";
import { formatTaken } from "../formatWhen";

const TAG_LABELS: Record<string, string> = {
  male: "♂ MALE",
  female: "♀ FEMALE",
  left: "NOTCH-L",
  right: "NOTCH-R",
  healthy: "HEALTHY",
  injured: "INJURED",
};

/** The details shown as tags, with the field each one is, so a used suggestion can flow into its own. */
function attrTagFields(s: Sighting): { field: "sex" | "ear_notch" | "condition"; label: string }[] {
  const attrs = s.attrs || {};
  return (["sex", "ear_notch", "condition"] as const)
    .map((field) => ({ field, value: attrs[field] as string | undefined }))
    .filter(({ value }) => !!value && value !== "unsure" && value !== "none")
    .map(({ field, value }) => ({ field, label: TAG_LABELS[value!] ?? value! }));
}

function attrTags(s: Sighting): string[] {
  return attrTagFields(s).map((t) => t.label);
}

/** Where, as a field note would say it: the neighbourhood, once the server has
 * looked it up (a new place gets its name by the next visit), otherwise the
 * coordinates. */
function where(s: Sighting): string {
  if (s.place) return s.place;
  if (s.lat != null && s.lng != null) return `${s.lat.toFixed(3)}, ${s.lng.toFixed(3)}`;
  return "no GPS";
}

const SUGGESTION_NAMES = { sex: "Sex", ear_notch: "Ear notch", condition: "Condition", known_name: "Name" } as const;

/** Where each suggestion's words are marked: in a transcript, or in the AI photo description (#160). */
function highlightsOf(s: Sighting, fromPhoto: boolean) {
  const mine = (x: Suggestion) => !!x.description_id === fromPhoto;
  return [
    ...[...(s.suggestions ?? []), ...(s.review_suggestions ?? [])].filter(mine)
      .map((x) => ({ id: x.id, quote: x.quote, label: `${SUGGESTION_NAMES[x.field]}: ${x.value}`, noteId: x.note_id })),
    // Answered and saved: still marked, quieter. A rejected or corrected one was wrong, so it isn't.
    ...(s.answered_suggestions ?? []).filter(isUsed).filter(mine)
      .map((x) => ({ id: x.id, quote: x.quote, label: `${SUGGESTION_NAMES[x.field]}: ${x.value}`, used: true, noteId: x.note_id })),
  ];
}

/** A sighting worth checking back for: its media, a note added to it, or its AI description is still being worked on. */
const ownBusy = (s: Sighting) => isProcessing(s.processing_state) || (s.later_notes ?? []).some(notePending)
  || (s.relistening ?? []).some((r) => (r.state ?? "listening") === "listening")
  || (s.voice_transcripts ?? []).some((t) => t.reading)
  || s.photo_description?.status === "describing";

// "no_animal" is listed too: it never becomes a sighting, so this entry is the
// only place its contributor can see it, and delete it.
const UNFINISHED = new Set<CaptureSummary["processing_state"]>(["queued", "processing", "failed", "needs_review", "no_animal"]);

/** An upload that is not a sighting yet. One that needs its contributor stands
 * out, in the Journal where their sightings are, rather than as a banner over
 * the map. Each can be deleted here, as a sighting can in its viewer (#54). */
function UploadEntry({ capture, onReview, onDeleted, onUnauthorized }: {
  capture: CaptureSummary;
  onReview: () => void;
  onDeleted: () => void;
  onUnauthorized: () => void;
}) {
  const needsYou = capture.processing_state === "needs_review";
  return (
    <article className={needsYou ? "spec upload-entry needs-review" : "spec upload-entry"}
      aria-label={needsYou ? "Upload that needs you" : isProcessing(capture.processing_state) ? "Upload in progress" : "Unfinished upload"}
      onClick={needsYou ? onReview : undefined}>
      <div className="frame">
        {capture.thumb_url ? <img src={capture.thumb_url} alt="your upload" /> : <div className="media-placeholder">No preview yet</div>}
        {needsYou && <span className="no">NEEDS YOU</span>}
      </div>
      <div className="meta">
        {needsYou ? <>
          <div className="name">TWO ANIMALS IN ONE SHOT</div>
          <div className="line">We need you to say which photos show which animal before this goes on the map.</div>
          <button className="link-btn" onClick={(event) => { event.stopPropagation(); onReview(); }}>Check the animals</button>
        </> : <div className="processing-status">{processingLabel(capture.processing_state)}</div>}
        <div className="line">taken {formatTaken(capture.captured_at, capture.date_precision)}</div>
        <div onClick={(event) => event.stopPropagation()}>
          <DeleteSighting captureId={capture.capture_id} animalsInPhoto={0}
            onDeleted={onDeleted} onUnauthorized={onUnauthorized} />
        </div>
      </div>
    </article>
  );
}

export default function Dex({ onUnauthorized }: { onUnauthorized: () => void }) {
  // Matches have no tab of their own: they open from inside DOGS, where the
  // dog a verdict makes or grows shows up. FLAGS and POSTS live under ADMIN.
  const [view, setView] = useState<"map" | "street" | "journal" | "dogs">("map");
  const [selectedId, setSelected] = useState<string | null>(null);
  // An animal to open DOGS on, when someone follows a mention of them from a
  // recognition or a Journal entry. The DOGS tab itself opens on the list.
  const [focusDog, setFocusDog] = useState<string | null>(null);
  const seeDog = (id: string) => { setFocusDog(id); setSelected(null); setView("dogs"); };
  // The map can show the whole cohort's sightings, not just the viewer's.
  // Defaults to MINE: that renders straight from the /dex data already loaded
  // for the journal, so the common case costs no extra request. /map is loaded
  // lazily; only pending media or a new upload triggers automatic refreshes.
  const [scope, setScope] = useState<"mine" | "everyone">("mine");
  const ownFeed = useProcessingFeed(getDex, view === "map" || view === "journal", onUnauthorized, false, ownBusy);
  const sharedFeed = useProcessingFeed(getMap, view === "map" && scope === "everyone", onUnauthorized);
  const captureFeed = useProcessingFeed(getCaptures, view === "map" || view === "journal", onUnauthorized, true);
  // Only uploads that are not yet sightings get a Journal entry of their own.
  // A finished one is already there as its sightings; one with no animal in it
  // is listed so it can be deleted.
  const pendingUploads = (captureFeed.data ?? []).filter((capture) => UNFINISHED.has(capture.processing_state));
  const [reviewCaptureId, setReviewCaptureId] = useState<string | null>(null);
  const childSignature = (captureFeed.data ?? []).flatMap((capture) => capture.sighting_ids).sort().join(",");
  useEffect(() => {
    if (childSignature) { ownFeed.refresh(); sharedFeed.refresh(); }
  }, [childSignature, ownFeed.refresh, sharedFeed.refresh]);
  // An unblock elsewhere brings someone's pins back: look again (#180).
  useEffect(() => onVisibilityChanged(sharedFeed.refresh), [sharedFeed.refresh]);
  const { data: sightings } = ownFeed;
  const { data: everyone, setData: setEveryone, error: everyoneError } = sharedFeed;
  const selected = sightings?.find((s) => s.id === selectedId) ?? null;
  // Set while someone is reporting a sighting from a map popup.
  const [reporting, setReporting] = useState<string | null>(null);
  // Set while someone is blocking whoever logged a sighting (#180).
  const [blocking, setBlocking] = useState<string | null>(null);
  // Only someone who may be posted sees the share toggle. The endpoint checks
  // consent itself -- a client-side flag is a suggestion.
  const [canShare, setCanShare] = useState(false);
  // Local overrides after a toggle, so the button answers at once instead of
  // waiting for the next /dex refresh.
  const [sharedNow, setSharedNow] = useState<Record<string, boolean>>({});
  // Whether "Add voice note" works now; null until /me answers, and then only
  // offered when it does (#156).
  const [laterNotes, setLaterNotes] = useState<LaterNotesConfig | null>(null);

  useEffect(() => {
    // Failure is not surfaced: lacking consent and the call failing look the
    // same from here, and both mean "do not offer the share toggle".
    getMe()
      .then((me) => {
        setCanShare(me.can_share_socially === true);
        setLaterNotes({ enabled: me.later_voice_notes_enabled === true, max: me.later_voice_notes_max ?? 0 });
      })
      .catch(() => {});
  }, []);

  async function redo(id: string, language: string) {
    try {
      await redoTranscript(id, language);
    } catch (err) {
      if (err instanceof UnauthorizedError) onUnauthorized();
      throw err;
    } finally {
      // Even when it seemed to fail: a redo whose answer was lost may have
      // gone through, and only a fresh look shows it (and drops the old words).
      ownFeed.refresh();
    }
  }

  async function removeNote(id: string) {
    try {
      await deleteVoiceNote(id);
    } catch (err) {
      if (err instanceof UnauthorizedError) onUnauthorized();
      throw err;
    }
    ownFeed.refresh();
  }

  async function toggleShared(id: string, shared: boolean) {
    try {
      const result = await setSightingShared(id, shared);
      setSharedNow((cur) => ({ ...cur, [id]: result.shared }));
    } catch (err) {
      if (err instanceof UnauthorizedError) onUnauthorized();
    }
  }

  // Catalog numbers are assigned in the order sightings were first logged —
  // a life-list. Displayed newest-first.
  const { shown, numberOf } = useMemo(() => {
    const list = sightings ?? [];
    const asc = [...list].sort(
      (a, b) => +new Date(a.captured_at) - +new Date(b.captured_at),
    );
    const numberOf = new Map(asc.map((s, i) => [s.id, i + 1]));
    const shown = [...asc].reverse();
    return { shown, numberOf };
  }, [sightings]);

  if (sightings === null) {
    return <div className="empty-state">{ownFeed.error ? <><p role="alert">Couldn't load your Journal.</p><button onClick={ownFeed.refresh}>Try again</button></> : "FETCHING YOUR GUIDE…"}</div>;
  }

  // MINE renders the /dex data already in hand. EVERYONE renders the cohort
  // response, whose sightings each carry `mine`, so a pin names an observer
  // only when it isn't the viewer's own.
  let mapBody;
  let showingMap = false;
  // The map can only draw a sighting that has a place and exists: an upload
  // still being read, and one logged with no place, are in the Journal and
  // nowhere on it. Say so, rather than let the first tab look empty.
  const placeless = sightings.filter((s) => s.lat == null || s.lng == null).length;
  const offMap = [
    pendingUploads.length > 0 ? `${pendingUploads.length} upload${pendingUploads.length === 1 ? "" : "s"} not on the map` : "",
    placeless > 0 ? `${placeless} sighting${placeless === 1 ? "" : "s"} with no place` : "",
  ].filter(Boolean).join(" · ");
  const offMapNote = offMap ? (
    <p className="hint" role="status">
      {offMap}. <button className="link-btn" onClick={() => setView("journal")}>See {pendingUploads.length + placeless === 1 ? "it" : "them"} in the Journal</button>
    </p>
  ) : null;
  if (scope === "mine") {
    mapBody =
      sightings.length === 0 && pendingUploads.length > 0 ? (
        // A first upload still on its way is not "no sightings". Only one
        // still being read is promised a pin: a no-animal or failed upload
        // will not get one by waiting, so it is only told where it is.
        <div className="empty-state">
          <span className="big">🐾</span>
          {pendingUploads.some((c) => isProcessing(c.processing_state)) ? (
            <>YOUR UPLOAD IS SAFE —<br />IT SHOWS HERE ONCE IT HAS BEEN READ</>
          ) : (
            <>YOUR UPLOAD IS SAVED —<br />FIND IT IN THE JOURNAL</>
          )}
          {offMapNote}
        </div>
      ) : sightings.length === 0 ? (
        // Reachable, and worth reaching: a brand-new tester has nothing of
        // their own yet, and pointing them at EVERYONE is far better than a
        // dead end. This used to short-circuit the whole view.
        <div className="empty-state">
          <span className="big">🐾</span>
          NO SIGHTINGS YET —<br />
          GO SPOT YOUR FIRST INDIE
          <button className="link-btn" onClick={() => setScope("everyone")}>
            or see everyone else's
          </button>
        </div>
      ) : (
        <>
          {offMapNote}
          <DogMap sightings={sightings} />
        </>
      );
    showingMap = sightings.length > 0;
  } else if (everyoneError) {
    // Falls back to the viewer's own map rather than an error page: their
    // sightings are already loaded, so there is no reason to show nothing.
    mapBody = (
      <>
        <p className="hint" role="alert">{everyone ? "Couldn't refresh the shared map — showing the last update." : "Couldn't load the shared map — showing yours."} <button onClick={sharedFeed.refresh}>Try again</button></p>
        <DogMap sightings={everyone ?? sightings} onReport={everyone ? setReporting : undefined} onBlock={everyone ? setBlocking : undefined} />
      </>
    );
    showingMap = true;
  } else if (everyone === null) {
    mapBody = <div className="empty-state">LOADING EVERYONE'S SIGHTINGS…</div>;
  } else if (everyone.length === 0) {
    mapBody = <div className="empty-state">NO SIGHTINGS ANYWHERE YET</div>;
  } else {
    mapBody = <DogMap sightings={everyone} onReport={setReporting} onBlock={setBlocking} />;
    showingMap = true;
  }

  return (
    // The map-view layout applies whenever a map is actually on screen, which
    // now includes a viewer with no sightings of their own looking at EVERYONE.
    <div className={view === "map" && showingMap ? "dex dex-map-view" : "dex"}>
      <div className="dex-toggle">
        <button className={view === "map" ? "active" : ""} onClick={() => setView("map")}>
          MAP
        </button>
        <button className={view === "street" ? "active" : ""} onClick={() => setView("street")}>
          MY STREET
        </button>
        <button className={view === "journal" ? "active" : ""} onClick={() => setView("journal")}>
          JOURNAL
        </button>
        <button className={view === "dogs" ? "active" : ""} onClick={() => { setFocusDog(null); setView("dogs"); }}>
          DOGS
        </button>
      </div>

      {/* What has been recognised since they last looked. Above the map and
          the Journal alike, since either is where someone lands; not over
          DOGS, which is where its button sends them, nor over MY STREET. Mounted afresh on the way
          back from DOGS, so a match confirmed there is told here. */}
      {(view === "map" || view === "journal") && <Recognised onSee={seeDog} onUnauthorized={onUnauthorized} />}

      {reviewCaptureId && <CaptureReview captureId={reviewCaptureId} laterNotes={laterNotesOffered(laterNotes) ? laterNotes : undefined} onClose={() => setReviewCaptureId(null)} onUnauthorized={onUnauthorized} onSaved={() => { setReviewCaptureId(null); captureFeed.refresh(); ownFeed.refresh(); sharedFeed.refresh(); }} />}

      {ownFeed.error && <p className="hint" role="alert">Couldn't refresh your Journal — showing the last update. <button onClick={ownFeed.refresh}>Try again</button></p>}
      {(view === "journal" || view === "map") && (ownFeed.paused || (scope === "everyone" && sharedFeed.paused)) && (
        <p className="hint">Still processing. Automatic updates paused. <button onClick={() => { ownFeed.refresh(); sharedFeed.refresh(); }}>Check again</button></p>
      )}

      {view === "dogs" ? (
        <Dogs onUnauthorized={onUnauthorized} focusId={focusDog} />
      ) : view === "street" ? (
        <MyStreet own={sightings} onUnauthorized={onUnauthorized} />
      ) : view === "map" ? (
        <>
          <div className="scope-toggle">
            <button
              className={scope === "mine" ? "active" : ""}
              onClick={() => setScope("mine")}
            >
              MINE
            </button>
            <button
              className={scope === "everyone" ? "active" : ""}
              onClick={() => setScope("everyone")}
            >
              EVERYONE
            </button>
          </div>
          {mapBody}
        </>
      ) : sightings.length === 0 && pendingUploads.length === 0 ? (
        <div className="empty-state">
          <span className="big">🐾</span>
          NO SIGHTINGS YET —<br />
          GO SPOT YOUR FIRST INDIE
        </div>
      ) : (
        <div className="journal">
          <div className="journal-head">
            YOUR GUIDE · {sightings.length} SIGHTING{sightings.length === 1 ? "" : "S"}
          </div>
          {captureFeed.error && <p className="hint" role="alert">Couldn't load upload progress. <button onClick={captureFeed.refresh}>Try again</button></p>}
          {captureFeed.paused && <p className="hint">Upload processing is still pending. <button onClick={captureFeed.refresh}>Check uploads again</button></p>}
          {pendingUploads.map((capture) => <UploadEntry key={capture.capture_id} capture={capture}
            onReview={() => setReviewCaptureId(capture.capture_id)}
            onDeleted={() => { captureFeed.refresh(); ownFeed.refresh(); }}
            onUnauthorized={onUnauthorized} />)}
          {shown.map((s) => (
            <div key={s.id} className="spec" onClick={() => setSelected(s.id)}>
              <div className="frame">
                {s.photos[0] ? <img src={s.photos[0].thumb_url} alt={describedAlt(s.photo_description) ?? `${speciesNoun(s.species)} sighting`} /> : <div className="media-placeholder">No preview yet</div>}
                {/* "#", not "No.": this counts your sightings, and "NO. 047" is
                    now a dog. Two "No."s on one card read as a contradiction. */}
                <span className="no">#{String(numberOf.get(s.id) ?? 0).padStart(3, "0")}</span>
              </div>
              <div className="meta">
                {s.individual ? (
                  // The slot every sighting starts with empty, filled. A way
                  // through to their card, because the next question after
                  // "who is this" is "what else is known about them".
                  <button
                    className="name name-link"
                    aria-label={`${dogName(s.individual)}: see them under DOGS`}
                    onClick={(event) => { event.stopPropagation(); seeDog(s.individual!.id); }}
                  >
                    {dogTitle(s.individual)} <span aria-hidden="true">›</span>
                  </button>
                ) : (
                  <div className="name anon">— UNIDENTIFIED —</div>
                )}
                {s.capture_id && s.details_editable && <button className="link-btn" onClick={(event) => { event.stopPropagation(); setReviewCaptureId(s.capture_id!); }}>Edit animal details</button>}
                {canShare && (() => {
                  const shared = sharedNow[s.id] ?? s.shared_with_team === true;
                  return (
                    <button
                      className={shared ? "link-btn share-on" : "link-btn"}
                      aria-pressed={shared}
                      onClick={(event) => { event.stopPropagation(); void toggleShared(s.id, !shared); }}
                    >
                      {shared ? "Shared with the team" : "Share with the team"}
                    </button>
                  );
                })()}
                {processingLabel(s.processing_state) && <div className="processing-status">{processingLabel(s.processing_state)}</div>}
                {s.off_map_reason && (
                  // Yours stays in your dex whatever its status. Being told is
                  // the point: otherwise it is simply missing from the shared
                  // map with no explanation anywhere.
                  <div className="under-review">
                    {s.off_map_reason === "reported"
                      ? "REPORTED · UNDER REVIEW"
                      : s.off_map_reason === "hidden"
                        ? "HIDDEN BY A MODERATOR"
                        : s.off_map_reason === "held"
                          ? "WAITING FOR A MODERATOR · ONLY YOU CAN SEE IT"
                          : s.off_map_reason === "checking"
                            ? "BEING CHECKED · ONLY YOU CAN SEE IT FOR NOW"
                            : "NOT ON THE SHARED MAP · NO ANIMAL DETECTED"}
                  </div>
                )}
                <div className="line">
                  spotted {formatTaken(s.captured_at, s.date_precision)}
                  <br />
                  {where(s)}
                </div>
                {attrTags(s).length > 0 && (
                  <div className="marks">
                    {attrTags(s).map((t) => (
                      <span key={t} className="mk">
                        {t}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            </div>
          ))}
        </div>
      )}

      {blocking && (
        <BlockSheet
          sightingId={blocking}
          name={(everyone ?? []).find((s) => s.id === blocking)?.observer}
          onClose={() => setBlocking(null)}
          onBlocked={(report) => {
            const id = blocking;
            setBlocking(null);
            // Gone from the cohort map with everything else of theirs; the
            // server knows which pins those are, so look again.
            sharedFeed.refresh();
            if (report) setReporting(id);
          }}
          onUnauthorized={onUnauthorized}
        />
      )}

      {reporting && (
        <ReportSheet
          sightingId={reporting}
          species={[...(everyone ?? []), ...sightings].find((s) => s.id === reporting)?.species}
          onClose={() => setReporting(null)}
          onReported={() => {
            setReporting(null);
            // Drop it from the loaded cohort map immediately. It is hidden
            // server-side now, and leaving the pin up until a refetch says
            // the button did nothing.
            setEveryone((cur) => (cur ?? []).filter((x) => x.id !== reporting));
          }}
          onUnauthorized={onUnauthorized}
        />
      )}

      {selected && (
        <div className="viewer-overlay" onClick={() => setSelected(null)}>
          <div className="viewer-card" onClick={(e) => e.stopPropagation()}>
            {selected.photos.length > 0 ? <SightingFrames key={selected.id} photos={selected.photos} noun={speciesNoun(selected.species)} alt={describedAlt(selected.photo_description)} /> : <div className="media-placeholder">{processingLabel(selected.processing_state) ?? "Preview unavailable"}</div>}
            {selected.photos.length > 0 && processingLabel(selected.processing_state) && <p className="viewer-caption">{processingLabel(selected.processing_state)}</p>}
            <p className="viewer-caption">
              #{String(numberOf.get(selected.id) ?? 0).padStart(3, "0")} ·{" "}
              {formatTaken(selected.captured_at, selected.date_precision)}
              {selected.individual && <> · {dogName(selected.individual)}</>}
            </p>
            {selected.attrs?.note && <p className="viewer-note">{selected.attrs.note}</p>}
            {selected.audio_url && <audio className="viewer-audio" src={selected.audio_url} controls preload="none" aria-label="voice note" />}
            <SuggestionFlow key={selected.id} species={selected.species} ids={[...(selected.suggestions ?? []), ...(selected.review_suggestions ?? [])].map((s) => s.id)}
              usedIds={(selected.answered_suggestions ?? []).filter(isUsed).map((s) => s.id)}>
              {selected.photo_description && selected.photo_description.status !== "describing" && <PhotoDescription described={selected.photo_description}
                highlights={highlightsOf(selected, true)} onChanged={ownFeed.refresh} onUnauthorized={onUnauthorized} />}
              <Transcript transcripts={selected.voice_transcripts ?? []} notes={selected.later_notes ?? []}
                onDeleteNote={(id) => removeNote(id)} highlights={highlightsOf(selected, false)}
                onRedo={(id, language) => redo(id, language)} relistening={selected.relistening ?? []} />
              {!!selected.review_suggestions?.length && selected.capture_id && (
                <button className="btn" data-fx-chip={selected.review_suggestions.map((s) => s.id).join(" ")} onClick={() => { const id = selected.capture_id!; setSelected(null); setReviewCaptureId(id); }}>
                  Review {selected.review_suggestions.length} {selected.review_suggestions.length === 1 ? "suggestion" : "suggestions"} from your note
                </button>
              )}
              {selected.suggestions && selected.suggestions.length > 0 && (
                <SuggestedDetails
                  key={selected.id}
                  suggestions={selected.suggestions}
                  onDecided={ownFeed.refresh}
                  onUnauthorized={onUnauthorized}
                />
              )}
              {attrTags(selected).length > 0 && (
                <div className="viewer-tags">
                  {attrTagFields(selected).map(({ field, label }) => (
                    <span key={field} className="tag"
                      data-fx-into={(selected.answered_suggestions ?? []).filter((a) => isUsed(a) && a.field === field).map((a) => a.id).join(" ") || undefined}>
                      {label}
                    </span>
                  ))}
                </div>
              )}
            </SuggestionFlow>
            {laterNotesOffered(laterNotes) && <AddVoiceNote key={selected.id} target={{ sightingId: selected.id }} max={laterNotes.max}
              added={(selected.later_notes ?? []).filter((n) => n.sighting_id === selected.id).length}
              onAdded={ownFeed.refresh} onUnauthorized={onUnauthorized} />}
            <DeleteSighting key={`delete-${selected.id}`} sightingId={selected.id} captureId={selected.capture_id} species={selected.species}
              animalsInPhoto={selected.capture_id ? sightings.filter((x) => x.capture_id === selected.capture_id).length : 1}
              onDeleted={(what) => {
                const gone = new Set(what === "photo" && selected.capture_id
                  ? sightings.filter((x) => x.capture_id === selected.capture_id).map((x) => x.id) : [selected.id]);
                setSelected(null);
                // Off the loaded cohort map at once; the next /dex says what is left.
                setEveryone((cur) => (cur ?? []).filter((x) => !gone.has(x.id)));
                ownFeed.refresh();
              }}
              onUnauthorized={onUnauthorized} />
          </div>
        </div>
      )}
    </div>
  );
}
