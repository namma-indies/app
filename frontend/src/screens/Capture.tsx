import { useEffect, useRef, useState } from "react";
import { processingLabel, UPLOAD_COMPLETE_EVENT } from "../processing";
import type { PostSightingResponse } from "../api";
import { multiAnimalIntakeAvailable, type PostCaptureResponse } from "../captureApi";
import {
  canShareSocially,
  readPhotoMetadata,
  NO_METADATA,
  UnauthorizedError,
  type Condition,
  type EarNotch,
  type GeoSource,
  type PhotoMetadata,
  type Sex,
} from "../api";
import { enqueue, flush } from "../offline/queue";
import DogSprite from "../components/DogSprite";
import ImportOriginPrompt from "../components/ImportOriginPrompt";
import { chooseFromGalleryIfNative, isNative, takePhotoIfNative,
  recordVideoIfNative,
  shutterIsFilePicker,
} from "../capture/takePhoto";
import {
  originFromExif,
  resolveCapturedAt,
  type ImportOrigin,
} from "../capture/importOrigin";
import { howToEnableCameraLocation, locate } from "../capture/geolocate";
import OldPhotos from "../oldPhotos/OldPhotos";
import LocationPicker, { type PickedPlace } from "../components/LocationPicker";
import VoiceNote, { canRecordVoice, voiceNotesEnabled } from "../components/VoiceNote";
import NoteLanguagePicker, { useNoteLanguage } from "../components/NoteLanguagePicker";
import type { NoteLanguage } from "../api";
import { CONDITION_OPTIONS, EAR_NOTCH_OPTIONS, SEX_OPTIONS } from "../detailOptions";
import { formatTaken } from "../formatWhen";
import { useReloadGuard } from "../update/reloadGuard";
import { CONSENT_ACCEPTED_EVENT } from "../consentEvents";

const MAX_PHOTOS = 5;

function withoutPlace(md: PhotoMetadata): PhotoMetadata {
  return { ...md, has_location: false, lat: null, lng: null };
}


function Chips<T extends string>({
  options,
  value,
  onChange,
}: {
  options: { value: T; label: string }[];
  value: T | null;
  onChange: (v: T | null) => void;
}) {
  return (
    <div className="chip-row">
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          className={"chip" + (value === o.value ? " active" : "")}
          onClick={() => onChange(value === o.value ? null : o.value)}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

// Matches the durable API's default media_max_video_bytes. There is no API duration cap.
const MAX_IMPORT_VIDEO_BYTES = 100 * 1024 * 1024;
const IMPORT_VIDEO_TYPES = ["video/mp4", "video/quicktime", "video/webm"];

function isVideoFile(file: File): boolean {
  return file.type.startsWith("video/") || /\.(mp4|mov|webm)$/i.test(file.name);
}

export default function Capture() {
  const [multiAnimal, setMultiAnimal] = useState(false);
  // Offered only to someone who has agreed to be posted on @nammaindies; for
  // everyone else the option does not exist (design: 2026-10-24 x daily post).
  const [canShare, setCanShare] = useState(false);
  const [shareWithTeam, setShareWithTeam] = useState(false);
  useEffect(() => {
    let controller: AbortController | undefined;
    function refresh() {
      controller?.abort();
      const request = new AbortController();
      controller = request;
      void multiAnimalIntakeAvailable(request.signal).then((enabled) => {
        if (!request.signal.aborted) setMultiAnimal(enabled);
      });
      void canShareSocially(request.signal).then((ok) => {
        if (!request.signal.aborted) setCanShare(ok);
      });
    }
    refresh();
    // A fresh mount under the policy dialog gets 428 from /me. Retry after
    // agreement without remounting this screen or losing its draft.
    window.addEventListener(CONSENT_ACCEPTED_EVENT, refresh);
    return () => {
      controller?.abort();
      window.removeEventListener(CONSENT_ACCEPTED_EVENT, refresh);
    };
  }, []);
  const fileRef = useRef<HTMLInputElement>(null);
  const videoRef = useRef<HTMLInputElement>(null);
  // Separate from fileRef because this one must NOT carry `capture`, which
  // forces the camera and hides the gallery.
  const importRef = useRef<HTMLInputElement>(null);
  const [photos, setPhotos] = useState<File[]>([]);
  const [previewUrls, setPreviewUrls] = useState<string[]>([]);
  // A sighting is photos or a clip, never both: the server extracts frames from
  // the clip and stores those as the sighting's photos, so mixing the two would
  // just be two ways of saying the same thing.
  const [video, setVideo] = useState<File | null>(null);
  const [videoUrl, setVideoUrl] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [voiceNote, setVoiceNote] = useState<Blob | null>(null);
  // The language picked for this note on the recorder, if any (#167).
  const [noteLanguage, setNoteLanguage] = useState<NoteLanguage | null>(null);
  const spoken = useNoteLanguage();
  const [sex, setSex] = useState<Sex | null>(null);
  const [earNotch, setEarNotch] = useState<EarNotch | null>(null);
  const [condition, setCondition] = useState<Condition | null>(null);
  const [moreOpen, setMoreOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  // Set only for a camera-roll import: where and when the photo says it was
  // taken, which overrides the live clock and GPS fix in submit().
  const [origin, setOrigin] = useState<ImportOrigin | null>(null);
  // Non-null while we're asking the person for what the file didn't say.
  const [asking, setAsking] = useState<{ file: File; md: PhotoMetadata; request: number; fromShutter?: boolean } | null>(null);
  // `origin` is for a photo picked through the shutter on a computer (#22).
  // Unlike an import, more photos of the same moment can join it.
  const [originTakesMore, setOriginTakesMore] = useState(false);
  const [readingImport, setReadingImport] = useState(false);
  const importRequest = useRef(0);
  const locationRequest = useRef(0);
  // Bumps on reset and when a new shutter photo replaces the metadata read, so
  // a slow preflight for a removed photo can't write into the next capture.
  const shutterRequest = useRef(0);
  // The person set the place themselves, so no photo's file may replace it.
  const placeSetByHand = useRef(false);
  // Where this sighting happened, resolved BEFORE submit rather than during it.
  // The old code called for a fix inside submit(), so a slow lock looked like
  // the save had hung -- and when it timed out the sighting saved with no
  // coordinate and silently never appeared on the map.
  const [place, setPlace] = useState<PickedPlace | null>(null);
  const [locating, setLocating] = useState(false);
  const [geoFailed, setGeoFailed] = useState(false);
  const [picking, setPicking] = useState(false);
  // What the shutter photo's OWN file says about where and when. The import
  // path always read this; the shutter path used to throw it away and only
  // ask the browser for a live fix, so a phone photo carrying its own GPS
  // (the normal case on a camera with Location on) saved placeless. #82.
  // `null` = nothing read yet; a resolved value (even NO_METADATA) is kept so
  // the file's date/place can override the live clock and fix in submit().
  const [shutterMd, setShutterMd] = useState<PhotoMetadata | null>(null);
  // A live capture that ends up with no place at all (file had none, the
  // browser fix failed) must not save silently — the person confirms the
  // placeless save instead of it being the default.
  const [confirmingPlaceless, setConfirmingPlaceless] = useState(false);
  // A reload now would throw away the draft, so a new version waits for it.
  useReloadGuard(
    photos.length > 0 || !!video || !!voiceNote || note.trim() !== "" || submitting ||
      readingImport || !!asking || picking || confirmingPlaceless,
  );
  // True once the shutter file's own EXIF GPS is in hand. A placeless-save
  // confirm is only warranted when neither the file nor the browser fix gave
  // us a coordinate.
  const shutterMdHasLocation = !!(
    shutterMd && shutterMd.has_location && shutterMd.lat != null && shutterMd.lng != null
  );

  const toastTimer = useRef<ReturnType<typeof setTimeout>>();
  function showToast(msg: string) {
    clearTimeout(toastTimer.current);
    setToast(msg);
    toastTimer.current = setTimeout(() => setToast(null), 6000);
  }

  useEffect(() => {
    function uploaded(event: Event) {
      const result = (event as CustomEvent<PostSightingResponse | PostCaptureResponse>).detail;
      showToast("capture_id" in result ? "Upload saved · check your Journal for separate animal entries or private review" : processingLabel(result.processing_state) ?? "Uploaded · saved to your Journal");
    }
    window.addEventListener(UPLOAD_COMPLETE_EVENT, uploaded);
    return () => {
      clearTimeout(toastTimer.current);
      importRequest.current++;
      locationRequest.current++;
      window.removeEventListener(UPLOAD_COMPLETE_EVENT, uploaded);
    };
  }, []);

  /** Start looking as soon as there is evidence in hand.
   *
   * The fix takes as long as it takes, and doing it here means the wait happens
   * while someone is framing the shot or typing a note instead of after they
   * press LOG IT. It also means a failure is visible and fixable before saving,
   * rather than becoming a sighting with no place that quietly never shows up. */
  function beginLocating() {
    if (place || locating) return;
    setLocating(true);
    setGeoFailed(false);
    const request = ++locationRequest.current;
    locate().then((got) => {
      if (request !== locationRequest.current) return;
      setLocating(false);
      if (got.ok) {
        setPlace({
          lat: got.lat,
          lng: got.lng,
          source: "device_gps",
          accuracy: got.accuracy ?? undefined,
        });
      } else {
        setGeoFailed(true);
      }
    });
  }

  /**
   * The shutter path's half of #82: a photo taken through the camera carries
   * its OWN GPS and date in EXIF, and that stamp is strictly better than a
   * browser fix — it records where the shot was actually taken, not where the
   * browser thinks the phone is. So read it the way the import path does.
   *
   * Precedence when they disagree (documenting the open question in the issue):
   * the file wins over the live fix, matching #22. A live capture is
   * "now", and the camera's own stamp is the most accurate record of where
   * "now" was. A place the person sets by hand still beats both — that is an
   * explicit assertion, not a measurement.
   *
   * The read is best-effort: it resolves to NO_METADATA when offline or on a
   * server error, so a flaky street connection cannot strand a live capture.
   * That is the same guarantee the import path already has.
   */
  function readShutterMetadata(f: File) {
    // Not bumped per photo: a second photo must not cancel the first one's read.
    const request = shutterRequest.current;
    void readPhotoMetadata(f)
      .then((read) => {
        if (request !== shutterRequest.current) return;
        const md = placeSetByHand.current ? withoutPlace(read) : read;
        keepShutterMetadata(md);
        if (md.has_location && md.lat != null && md.lng != null) {
          // The file knew where. Use it and stop asking the browser: a live
          // fix that lands after this must not override the file's own stamp.
          setPlace({ lat: md.lat, lng: md.lng, source: "pin" });
          setLocating(false);
          setGeoFailed(false);
        }
      })
      .catch(() => {
        if (request === shutterRequest.current) keepShutterMetadata(NO_METADATA);
      });
  }

  /** Several photos are one sighting, so the first file that knew its place
   * speaks for all of them; a later one that knows less must not erase it. */
  function keepShutterMetadata(md: PhotoMetadata) {
    setShutterMd((prev) => (prev?.has_location || (prev?.has_date && !md.has_location) ? prev : md));
  }

  function addPhoto(f: File) {
    importRequest.current++;
    setReadingImport(false);
    setAsking(null);
    setOrigin(null);
    readShutterMetadata(f);
    beginLocating();
    appendPhoto(f);
  }

  function appendPhoto(f: File) {
    setPhotos((prev) => (prev.length >= MAX_PHOTOS ? prev : [...prev, f]));
    setPreviewUrls((prev) =>
      prev.length >= MAX_PHOTOS ? prev : [...prev, URL.createObjectURL(f)],
    );
  }

  function onFileChosen(e: React.ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0];
    // Reset now so choosing the same file again still fires a change event.
    if (fileRef.current) fileRef.current.value = "";
    if (!f) return;
    if (photos.length > 0 && origin) {
      // Joins a photo whose time and place the person has already given.
      appendPhoto(f);
    } else if (photos.length === 0 && shutterIsFilePicker()) {
      // A computer's browser ignores `capture` and opens a file picker, so this
      // photo can be from any day and any street (#22). Read it as an import:
      // what the file doesn't say is asked, never filled in with here-and-now.
      void onImportFile(f, undefined, true);
    } else {
      addPhoto(f);
    }
  }

  function acceptVideo(f: File) {
    importRequest.current++;
    setReadingImport(false);
    shutterRequest.current++;
    setAsking(null);
    beginLocating();
    previewUrls.forEach((url) => URL.revokeObjectURL(url));
    setPhotos([]);
    setPreviewUrls([]);
    if (videoUrl) URL.revokeObjectURL(videoUrl);
    setVideo(f);
    setVideoUrl(URL.createObjectURL(f));
    // A clip is a live capture; it must not inherit a shutter photo's EXIF
    // date and place either (a clip carries no EXIF GPS we trust).
    setShutterMd(null);
    setOrigin(null);
  }

  function onVideoChosen(e: React.ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0];
    if (videoRef.current) videoRef.current.value = "";
    if (!f) return;
    acceptVideo(f);
  }

  /** Native camera first, file input only as the web fallback.
   *
   * Video was the one capture path still going straight to a hidden file
   * input, while photos and camera-roll imports had both been moved onto the
   * Camera plugin. Inside a WebView that input depends on platform
   * file-provider behaviour rather than on anything we control, so the clip
   * button could do nothing with no error to show. Same shape as
   * onShutterPress, deliberately. */
  async function onRecordPress() {
    try {
      const native = await recordVideoIfNative();
      if (native) {
        acceptVideo(native);
        return;
      }
      // Null from a native platform means the user cancelled -- falling through
      // to the file input would reopen a chooser the instant they backed out.
      if (isNative()) return;
    } catch {
      showToast("Couldn't open the camera. Try again.");
      return;
    }
    videoRef.current?.click();
  }

  function removeVideo() {
    reset();
  }

  /** One file per import: media chosen together need not share a time or place. */
  function stageImport(f: File, o: ImportOrigin, takesMore = false) {
    previewUrls.forEach((url) => URL.revokeObjectURL(url));
    if (videoUrl) URL.revokeObjectURL(videoUrl);
    const clip = isVideoFile(f);
    setVideo(clip ? f : null);
    setVideoUrl(clip ? URL.createObjectURL(f) : null);
    setPhotos(clip ? [] : [f]);
    setPreviewUrls(clip ? [] : [URL.createObjectURL(f)]);
    locationRequest.current++;
    setLocating(false);
    setPlace(null);
    setOrigin(o);
    setOriginTakesMore(takesMore);
  }

  async function onImportFile(f: File, request = ++importRequest.current, fromShutter = false) {
    setReadingImport(false);
    setAsking(null);
    if (isVideoFile(f)) {
      if (f.type && !IMPORT_VIDEO_TYPES.includes(f.type)) {
        showToast("Choose an MP4, MOV or WebM clip. Export your video in one of these formats.");
        return;
      }
      if (!f.size || f.size > MAX_IMPORT_VIDEO_BYTES) {
        showToast(f.size ? "This clip is too large. Trim or compress it to 100 MiB or less." : "This clip is empty. Choose another video.");
        return;
      }
      setAsking({ file: f, md: NO_METADATA, request });
      return;
    }
    setReadingImport(true);
    try {
      let md: PhotoMetadata;
      try {
        md = await readPhotoMetadata(f);
      } catch (err) {
        if (request !== importRequest.current) return;
        if (err instanceof UnauthorizedError) {
          showToast("Session expired. Sign in again.");
          return;
        }
        md = NO_METADATA;
      }
      if (request !== importRequest.current) return;

      const capturedAt = resolveCapturedAt(md.captured_at_local, md.utc_offset_minutes);
      if (capturedAt && md.has_location && md.lat != null && md.lng != null) {
        // The file knew both. Nothing to ask.
        stageImport(f, originFromExif(capturedAt, md.lat, md.lng), fromShutter);
        return;
      }
      // Ask for missing provenance rather than defaulting to here-and-now.
      setAsking({ file: f, md, request, fromShutter });
    } finally {
      // Hand off to photos/asking in the same commit; an older request must
      // not release the hold belonging to a newer selection.
      if (request === importRequest.current) setReadingImport(false);
    }
  }

  async function onImportPress() {
    const request = ++importRequest.current;
    setReadingImport(false);
    setAsking(null);
    if (isNative()) {
      try {
        const picked = await chooseFromGalleryIfNative();
        // null here means the user dismissed the picker. Falling through to the
        // web file input would reopen a chooser the instant they backed out.
        if (picked && request === importRequest.current) await onImportFile(picked, request);
      } catch {
        if (request === importRequest.current) showToast("Couldn't open your gallery. Try again.");
      }
      return;
    }
    // Web: a file input with no `capture` attribute, so the OS itself offers
    // the gallery alongside the camera.
    importRef.current?.click();
  }

  function onImportChosen(e: React.ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0];
    if (importRef.current) importRef.current.value = "";
    if (!f) return;
    void onImportFile(f);
  }

  async function onShutterPress() {
    try {
      const native = await takePhotoIfNative();
      if (native) {
        addPhoto(native);
        return;
      }
    } catch {
      showToast("Couldn't open camera. Try again.");
    }
    fileRef.current?.click();
  }

  function removePhoto(index: number) {
    if (photos.length === 1) {
      reset();
      return;
    }
    setPreviewUrls((prev) => {
      URL.revokeObjectURL(prev[index]);
      return prev.filter((_, i) => i !== index);
    });
    setPhotos((prev) => prev.filter((_, i) => i !== index));
  }

  function reset() {
    importRequest.current++;
    setReadingImport(false);
    locationRequest.current++;
    shutterRequest.current++;
    setLocating(false);
    previewUrls.forEach((url) => URL.revokeObjectURL(url));
    setPhotos([]);
    setPreviewUrls([]);
    if (videoUrl) URL.revokeObjectURL(videoUrl);
    setVideo(null);
    setVideoUrl(null);
    if (videoRef.current) videoRef.current.value = "";
    if (importRef.current) importRef.current.value = "";
    setOrigin(null);
    setOriginTakesMore(false);
    placeSetByHand.current = false;
    setAsking(null);
    setShutterMd(null);
    setConfirmingPlaceless(false);
    setPlace(null);
    setGeoFailed(false);
    setPicking(false);
    setNote("");
    setVoiceNote(null);
    setNoteLanguage(null);
    setShareWithTeam(false);
    setSex(null);
    setEarNotch(null);
    setCondition(null);
    setMoreOpen(false);
    if (fileRef.current) fileRef.current.value = "";
  }

  async function submit() {
    if (photos.length === 0 && !video) return;

    // A live capture with no place at all — the file had none and the browser
    // fix failed or is still pending — must not save silently. It would land on
    // the map as invisible (the /map filter is geog IS NOT NULL), the exact loss
    // #82 is about. So the first LOG IT press surfaces a confirm step instead of
    // saving. This is "saved-and-flagged", not "blocked": on iOS the camera file
    // input keeps no camera-roll copy, so refusing the save would lose the photo
    // entirely — the same reason the capture-time gate was reverted in migration
    // 0002. The person can still choose to save it placeless.
    const wouldSavePlaceless = !origin && !place && !locating && !shutterMdHasLocation;
    if (wouldSavePlaceless && !confirmingPlaceless) {
      setConfirmingPlaceless(true);
      return;
    }
    setSubmitting(true);
    setConfirmingPlaceless(false);

    // An imported photo brought its own when and where. Asking the device again
    // would overwrite them with here-and-now -- and `captured_at`/`geog` are
    // the two inputs to the 1km candidate search, so that inserts a phantom
    // into the spatial prior for wherever this phone is standing.
    let capturedAt: string;
    let lat: number | undefined;
    let lng: number | undefined;
    let accuracy: number | undefined;
    let geoSource: GeoSource;
    if (origin) {
      ({ captured_at: capturedAt, lat, lng, geo_accuracy_m: accuracy } = origin);
      geoSource = origin.geo_source;
    } else if (shutterMd && shutterMd.has_location && shutterMd.lat != null && shutterMd.lng != null) {
      // The shutter photo carried its own GPS. Use the file's own stamp — a
      // camera's record of where "now" was — rather than the client clock and
      // the browser fix, which is where #82's silent placeless saves came from.
      const exifAt = resolveCapturedAt(shutterMd.captured_at_local, shutterMd.utc_offset_minutes);
      capturedAt = exifAt ?? new Date().toISOString();
      lat = shutterMd.lat;
      lng = shutterMd.lng;
      accuracy = undefined; // EXIF carries no accuracy worth trusting.
      geoSource = "exif";
    } else {
      // A place set by hand replaces the file's, but not the file's date.
      capturedAt = (shutterMd && resolveCapturedAt(shutterMd.captured_at_local, shutterMd.utc_offset_minutes))
        ?? new Date().toISOString();
      // Already resolved, or deliberately left empty. Never acquired here:
      // that is what made LOG IT appear to hang for eight seconds and then
      // save something invisible.
      lat = place?.lat;
      lng = place?.lng;
      accuracy = place?.accuracy;
      geoSource = place ? place.source : "none";
    }

    const input = {
      photos: video ? undefined : photos,
      video: video ?? undefined,
      // A clip's own sound is its note; the recorder is hidden while one is staged.
      audio: video ? undefined : voiceNote ?? undefined,
      note_language: !video && voiceNote && noteLanguage ? noteLanguage : undefined,
      usual_language: spoken.usual ?? undefined,
      lat,
      lng,
      geo_accuracy_m: accuracy,
      geo_source: geoSource,
      captured_at: capturedAt,
      date_precision: origin?.date_precision,
      note: note || undefined,
      share_with_team: canShare && shareWithTeam ? true : undefined,
      sex: multiAnimal ? undefined : sex || undefined,
      ear_notch: multiAnimal ? undefined : earNotch || undefined,
      condition: multiAnimal ? undefined : condition || undefined,
      upload_endpoint: multiAnimal ? "capture" as const : "sighting" as const,
    };

    try {
      await enqueue(input);
      showToast("Saved on this device · waiting to upload");
      reset();
      flush().catch(() => {});
    } catch {
      showToast("Couldn't save. Try again.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="capture-stage">
      <div className="preview-frame">
        {videoUrl ? (
          <video src={videoUrl} controls muted playsInline />
        ) : previewUrls.length > 0 ? (
          <img src={previewUrls[previewUrls.length - 1]} alt="captured animal" />
        ) : (
          <div className="placeholder">
            <DogSprite coat="tan" scale={7} />
            <p>Spot an indie? Snap a photo.</p>
          </div>
        )}
        <div className="vf-chrome" aria-hidden="true">
          <span className="vf-corner vf-c1" />
          <span className="vf-corner vf-c2" />
          <span className="vf-corner vf-c3" />
          <span className="vf-corner vf-c4" />
          <span className="vf-rec">
            <i className="vf-dot" />
            REC
          </span>
          <span className="vf-batt">▮▮▮▯</span>
          <span className="vf-stamp">SP · {new Date().toLocaleString()} · GPS</span>
        </div>
      </div>

      <input
        ref={fileRef}
        type="file"
        accept="image/*"
        capture="environment"
        aria-label="capture photo"
        style={{ display: "none" }}
        onChange={onFileChosen}
      />
      <input
        ref={videoRef}
        type="file"
        accept="video/*"
        capture="environment"
        aria-label="record clip"
        style={{ display: "none" }}
        onChange={onVideoChosen}
      />
      {/* No `capture` attribute, unlike the two above: that attribute forces
          the camera and hides the gallery, which is the whole point here. */}
      <input
        ref={importRef}
        type="file"
        accept="image/*,video/mp4,video/quicktime,video/webm,.mp4,.mov,.webm"
        aria-label="choose from photos"
        style={{ display: "none" }}
        onChange={onImportChosen}
      />

      {photos.length === 0 && !video ? (
        <div className="shutter-wrap">
          <span className="spot-label">SPOT AN INDIE</span>
          <button className="shutter" onClick={onShutterPress} aria-label="Spot a sighting">
            📷
          </button>
          <p className="hint">Tap to open camera</p>
          {/* A few seconds of video identifies a dog far better than one frame:
              measured 37% top-1 from a single photo against 83% from eight. */}
          <button
            type="button"
            className="link-btn"
            onClick={onRecordPress}
          >
            or record a short clip
          </button>
          {/* For a dog you photographed before you had the app. The photo keeps
              its own date and place rather than being logged as here-and-now. */}
          <button type="button" className="link-btn" onClick={onImportPress}>
            or add a photo or clip from your gallery
          </button>
          <p className="hint">Choose one photo or a short MP4, MOV or WebM clip (up to 100 MiB).</p>
          <OldPhotos />
        </div>
      ) : (
        <>
          {/* A clip and photos are alternatives, but both are "evidence in
              hand" and share everything below -- the note field and the save
              button. Keeping the clip inside this branch is the whole point:
              its own branch had no way to submit. */}
          {video ? (
            <div className="clip-ready">
              <span className="spot-label">CLIP READY</span>
              {/* This used to promise the clip was never stored, which is no
                  longer true: it is kept so a better model can re-read the
                  original footage later. Saying so plainly matters more than
                  the reassurance did -- a clip records more of a street than a
                  still does. */}
              <p className="hint">
                We'll keep the clearest frames, and the clip itself, so we can
                re-check it as our matching improves.
              </p>
              <button type="button" className="link-btn" onClick={removeVideo}>
                Remove clip
              </button>
            </div>
          ) : (
            <>
              <div className="filmstrip">
                {previewUrls.map((url, i) => (
                  <div className="filmstrip-thumb" key={url}>
                    <img src={url} alt={`captured animal ${i + 1}`} />
                    <button
                      type="button"
                      className="thumb-remove"
                      onClick={() => removePhoto(i)}
                      aria-label={`Remove photo ${i + 1}`}
                    >
                      ×
                    </button>
                  </div>
                ))}
                {/* Not offered for an import: the staged photo carries its own
                    date and place, and a live camera photo added beside it
                    would be from a different time and street. One import is
                    one sighting. */}
                {photos.length < MAX_PHOTOS && (!origin || originTakesMore) && (
                  <button
                    type="button"
                    className="filmstrip-add"
                    onClick={onShutterPress}
                    aria-label="Add another photo"
                  >
                    +
                  </button>
                )}
              </div>
              {photos.length >= MAX_PHOTOS && (
                <p className="hint">
                  {MAX_PHOTOS}/{MAX_PHOTOS} photos added
                </p>
              )}
            </>
          )}

          {origin && (
            <p className="hint import-badge">
              from your photos ·{" "}
              {formatTaken(origin.captured_at, origin.date_precision)}
              {origin.geo_source === "none" ? " · no place" : ""}
            </p>
          )}

          {/* Shown before saving, never after. A sighting whose place failed is
              the one case a person can still fix while standing there, and the
              old flow gave them no sign anything was wrong until it had already
              saved something that never appeared on the map. Hidden for an
              import, which carries its own place from the file. */}
          {!origin && (
            <button
              type="button"
              className={"place-row" + (place ? "" : " place-row-empty")}
              onClick={() => setPicking(true)}
            >
              <span className="place-icon" aria-hidden="true">📍</span>
              <span className="place-text">
                {locating
                  ? "finding where you are…"
                  : place
                    ? place.source === "device_gps"
                      ? `your location${place.accuracy ? ` · ±${Math.round(place.accuracy)} m` : ""}`
                      : `${place.lat.toFixed(4)}, ${place.lng.toFixed(4)} · you set this`
                    : geoFailed
                      ? "no location — tap to set one"
                      : "no location — tap to set one"}
              </span>
              <span className="place-action">{place ? "change" : "set"}</span>
            </button>
          )}
          {!origin && !place && !locating && !confirmingPlaceless && (
            /* Said plainly, because the consequence is invisible otherwise: it
               saves fine and then is missing from every map with no error. */
            <p className="hint place-warning">
              Without a place this sighting won't appear on the map.
            </p>
          )}

          {/* The placeless-save confirm. The first LOG IT press on a live
              capture with no place lands here instead of saving, so the loss
              is a choice the person makes, not a default. #82. The primary
              button below relabels to LOG WITHOUT A PLACE; the place row above
              is still tappable to set one instead. */}
          {!origin && confirmingPlaceless && !place && (
            <div className="placeless-confirm" role="alertdialog">
              <p className="hint place-warning">
                This sighting has no place. It will save, but it won't appear
                on the map.
              </p>
              <p className="hint">{howToEnableCameraLocation()}</p>
            </div>
          )}

          <div className="note-field">
            <textarea
              rows={2}
              placeholder="Add a note (optional) — e.g. friendly, limping, near the tea stall…"
              value={note}
              onChange={(e) => setNote(e.target.value)}
            />
            {/* Not for a clip: the clip records sound already, and that is
                its note (#96). */}
            {!video && voiceNotesEnabled() && canRecordVoice() && <NoteLanguagePicker usual={spoken.usual}
              onKeep={(language) => void spoken.keep(language)} chosen={noteLanguage} onChoose={setNoteLanguage} />}
            {!video && voiceNotesEnabled() && <VoiceNote value={voiceNote} onChange={setVoiceNote} />}
          </div>

          {canShare && (
            <label className="share-toggle">
              <input
                type="checkbox"
                checked={shareWithTeam}
                onChange={(e) => setShareWithTeam(e.target.checked)}
              />
              Share with the Namma Indies team
            </label>
          )}

          {multiAnimal && <p className="hint">One upload, separate animal entries. Time, location and this note are shared. Add each animal’s details in your Journal after processing; uncertain associations stay private until you review them.</p>}
          {!multiAnimal && <button
            type="button"
            className="more-toggle"
            onClick={() => setMoreOpen((v) => !v)}
          >
            {moreOpen ? "▾" : "▸"} tell us more (optional)
          </button>}

          {!multiAnimal && moreOpen && (
            <div className="more-fields">
              <div className="field-group">
                <label>sex</label>
                <Chips options={SEX_OPTIONS} value={sex} onChange={setSex} />
              </div>
              <div className="field-group">
                <label>ear-notch (sterilized?)</label>
                <Chips options={EAR_NOTCH_OPTIONS} value={earNotch} onChange={setEarNotch} />
              </div>
              <div className="field-group">
                <label>condition</label>
                <Chips options={CONDITION_OPTIONS} value={condition} onChange={setCondition} />
              </div>
            </div>
          )}

          <div className="actions-row">
            <button className="btn btn-secondary" onClick={reset} disabled={submitting}>
              CLEAR ALL
            </button>
            <button
              className="btn btn-primary"
              onClick={() => submit()}
              disabled={submitting}
            >
              {submitting ? (
                <span className="spinner" />
              ) : confirmingPlaceless ? (
                "LOG WITHOUT A PLACE"
              ) : (
                "LOG IT"
              )}
            </button>
          </div>
        </>
      )}

      {picking && (
        <LocationPicker
          initial={place ? { lat: place.lat, lng: place.lng } : null}
          onPick={(p) => {
            placeSetByHand.current = true;
            setShutterMd((md) => md && withoutPlace(md));
            setPlace(p);
            setGeoFailed(false);
            setPicking(false);
          }}
          onClose={() => setPicking(false)}
        />
      )}

      {asking && (
        <ImportOriginPrompt
          key={asking.request}
          md={asking.md}
          mediaKind={isVideoFile(asking.file) ? "video" : "photo"}
          onConfirm={(o) => {
            stageImport(asking.file, o, asking.fromShutter);
            setAsking(null);
          }}
          onCancel={() => { importRequest.current++; setAsking(null); }}
        />
      )}

      {toast && <div className="toast">{toast}</div>}
    </div>
  );
}
