import hashlib
import json
import logging
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Request, UploadFile
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from app.auth.deps import require_observer
from app.capture_contracts import DatePrecision
from app.config import settings
from app.media_jobs import MAX_PHOTOS, enqueue
from app.deps import get_storage
from app.ids import uuid7
from app.photos import process_photo, ProcessedPhoto, thumb_key
from app import screening
from app.scoring import recompute_animal_confidence
from app.reid_recipe import ACTIVE_RECIPE
from app.ratelimit import mark_replay
from app.sighting_vectors import save_mean
from app.social import mark_shared
from app.storage.s3 import S3Storage
from app.transcription_jobs import enqueue_transcription
from app.note_language import check_choice, hint_for
from app.describe import enqueue as enqueue_description
from app.video import extract_diverse_frames

logger = logging.getLogger(__name__)

router = APIRouter()


async def _analyse_and_save(
    pool: asyncpg.Pool, sighting_id: UUID, photo_ids: list[UUID], raws: list[bytes]
) -> None:
    """Detect, score and embed every photo of a sighting, after it is saved.

    ONE DETECTION PASS PER PHOTO
    ----------------------------
    This used to be two background tasks. `_score_and_save_dog_confidence`
    called `animal_confidence`, and `_embed_and_save` called `embed_photo`
    which called `best_animal_box` -- two full yolo26x forward passes over
    identical bytes, plus three JPEG decodes, launched by the same request.

    On a 2-core box one yolo26x pass measures ~864 ms, so the duplication cost
    about that much per photo, and clips multiply it by the frame count: a
    12-frame clip spent roughly ten seconds re-detecting animals it had
    already found. `app.analyse.analyse` returns the confidences and the box
    from a single pass, and hands back the decoded image so the crop needs no
    second decode.

    THE CONTRACTS THIS KEEPS
    ------------------------
    Neither step gates the save, and their failures stay distinguishable:

    * detection fails -> `animal_confidence` stays NULL, meaning "never scored",
      which is not the same as 0.0 ("scored, saw nothing").
    * no animal found -> no embedding row at all, deliberately. A whole-frame
      embedding of mostly-street would pollute candidate search with a vector
      that matches other streets.
    * embedding fails -> the photo is simply not yet matchable, and a re-run
      upserts on (photo_id, model).

    Losing the sighting over any of them would be the far worse trade.
    """
    import numpy as np

    from app.analyse import analyse, embed_analysis
    from app.embed import EMBED_DIM, MODEL_NAME
    from app.scoring import save_detection

    collected: list = []

    for photo_id, raw in zip(photo_ids, raws):
        try:
            found = await run_in_threadpool(analyse, raw)
        except Exception:
            # The detector failing costs a label and matchability for this
            # photo, and nothing else.
            logger.warning(
                "analysis failed for photo=%s; leaving unscored and unembedded",
                photo_id,
                exc_info=True,
            )
            continue

        try:
            async with pool.acquire() as conn:
                await save_detection(
                    conn, photo_id, found.dog_confidence, found.cat_confidence,
                    scene=getattr(found, "scene", None),
                )
        except Exception:
            # A lost score costs a label. It must not cost the embedding that
            # the rest of this loop is about to compute.
            logger.warning(
                "failed to store detection for photo=%s", photo_id, exc_info=True
            )

        if not found.has_animal:
            logger.info("no animal detected in photo=%s; not embedding", photo_id)
            continue

        try:
            vec = await run_in_threadpool(embed_analysis, found)
        except Exception:
            logger.warning(
                "embedding failed for photo=%s; leaving unembedded",
                photo_id,
                exc_info=True,
            )
            continue
        if vec is None:
            continue

        box = found.box
        try:
            async with pool.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO embeddings (id, photo_id, model, dim, vec_miew, bbox, recipe)
                    VALUES ($1, $2, $3, $4, $5::vector, $6::jsonb, $7)
                    ON CONFLICT (photo_id, model) DO UPDATE
                        SET vec_miew = EXCLUDED.vec_miew,
                            bbox = EXCLUDED.bbox,
                            recipe = EXCLUDED.recipe,
                            created_at = now()
                    """,
                    uuid7(),
                    photo_id,
                    MODEL_NAME,
                    EMBED_DIM,
                    "[" + ",".join(f"{float(v):.7g}" for v in vec) + "]",
                    json.dumps({"x1": box[0], "y1": box[1], "x2": box[2], "y2": box[3]}),
                    ACTIVE_RECIPE,
                )
            collected.append(vec)
        except Exception:
            logger.warning(
                "failed to store embedding for photo=%s", photo_id, exc_info=True
            )

    await _save_animal_confidence(pool, sighting_id)
    await _save_mean_vector(pool, sighting_id, collected)
    # From the detections just stored (#181). A photo whose analysis failed
    # above has none, which holds the upload rather than publishing it blind.
    await screening.screen_sighting(pool, sighting_id)

    # Decide the match once, now that the vectors exist. This used to run inside
    # GET /sighting/{id}/match, which meant every read deleted and recreated the
    # pending proposals -- so a client that polled and then acted on a proposal
    # ID it had just been given got a 404. Resolving here makes the GET a pure
    # read, and matches the shape of the other background task: the response
    # already went out, nothing here can affect whether the sighting exists.
    from app.config import settings
    from app.matching import resolve_sighting

    try:
        async with pool.acquire() as conn:
            await resolve_sighting(
                conn,
                sighting_id,
                auto_merge_min=settings.reid_auto_merge_min,
                propose_min=settings.reid_propose_min,
                radius_m=settings.reid_radius_m,
                max_candidates=settings.reid_max_candidates,
                new_uuid=uuid7,
                thin_evidence_frames=settings.reid_thin_evidence_frames,
            )
    except Exception:
        logger.warning(
            "matching failed for sighting=%s; it stays unmatched and can be "
            "resolved by a re-run", sighting_id, exc_info=True
        )


async def _save_mean_vector(pool: asyncpg.Pool, sighting_id: UUID, vecs: list) -> None:
    """Average the frame vectors into one vector for the sighting.

    A clip sampled at 1 Hz gives several looks at the same animal a second
    apart. Those are one view sampled repeatedly, not several views, so their
    mean is that view with the per-frame noise averaged down -- a cleaner
    vector than any single frame, and the thing to match on.

    Averaging is right here and wrong one level up. Two sightings days apart
    are genuinely different views, and a centroid of those blurs both into
    neither, which is why `routes/dogs.py` compares two dogs by the max over
    their photo pairs and carries a test that fails if anyone switches it to a
    mean. Identical arithmetic, opposite conclusion, because the scope differs.

    Re-normalised after averaging: the mean of unit vectors is not itself a
    unit vector (it is shorter the more the frames disagree), and everything
    downstream reads these as unit vectors -- pgvector's cosine operator
    normalises internally, but any plain dot product would silently be scaled.

    Frames where no dog was found never reach this: `embed_photo` returns None
    for them and the caller skips. That matters more for a mean than for a max
    -- one bad frame drags an average, while a max simply ignores it.
    """
    import numpy as np

    vector = None
    if vecs:
        mean = np.mean(np.stack(vecs), axis=0)
        norm = float(np.linalg.norm(mean))
        if np.isfinite(norm) and norm > 1e-8:
            vector = "[" + ",".join(f"{float(v):.7g}" for v in mean / norm) + "]"
        else:
            logger.warning("mean vector for sighting=%s is unusable; clearing it", sighting_id)
    try:
        async with pool.acquire() as conn:
            await save_mean(conn, sighting_id, vector)
    except Exception:
        logger.warning(
            "failed to store mean vector for sighting=%s", sighting_id, exc_info=True
        )


async def _save_animal_confidence(pool: asyncpg.Pool, sighting_id: UUID) -> None:
    """Derive the sighting's number from the rows just written.

    Scoring is a label, never a gate (migration 0002): a failure here leaves
    `animal_confidence` NULL, which means "never scored" and is deliberately
    distinct from 0.0, "scored and saw nothing". Every surface reads NULL as
    visible. It must never affect whether the sighting exists.
    """
    try:
        async with pool.acquire() as conn:
            await recompute_animal_confidence(conn, sighting_id)
    except Exception:
        logger.warning(
            "failed to save animal_confidence for sighting=%s", sighting_id, exc_info=True
        )


async def _read_bounded(upload: UploadFile, maximum: int) -> bytes:
    data = bytearray()
    while chunk := await upload.read(min(1024 * 1024, maximum + 1 - len(data))):
        data.extend(chunk)
        if len(data) > maximum:
            raise HTTPException(413, "media upload exceeds size limit")
    if not data:
        raise HTTPException(422, "empty media upload")
    return bytes(data)


# What a phone's MediaRecorder produces: AAC in MP4 on iOS, Opus in WebM on
# Android. The rest are accepted so a note recorded some other way still keeps.
_AUDIO_EXT = {
    "audio/mp4": "m4a",
    "audio/x-m4a": "m4a",
    "audio/aac": "aac",
    "audio/webm": "webm",
    "audio/ogg": "ogg",
    "audio/mpeg": "mp3",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
}


async def read_voice_note(upload: UploadFile) -> tuple[bytes, str, str]:
    """The note's bytes, file extension and MIME type, or a 422/413.

    The type comes from the part's own header with codec parameters dropped
    (`audio/webm;codecs=opus` is `audio/webm`). It is stored as given, never
    decoded or transcoded here: nothing reads the audio yet (#96).
    """
    content_type = (upload.content_type or "").split(";", 1)[0].strip().lower()
    ext = _AUDIO_EXT.get(content_type)
    if ext is None:
        raise HTTPException(422, "unsupported voice note format")
    return await _read_bounded(upload, settings.media_max_audio_bytes), ext, content_type


@router.post("/sighting")
async def create_sighting(
    background_tasks: BackgroundTasks,
    request: Request,
    photos: list[UploadFile] | None = File(None),
    video: UploadFile | None = File(None),
    # A spoken note to go with photos. A clip's own sound is its note, so the
    # two are never sent together.
    audio: UploadFile | None = File(None),
    lat: float | None = Form(None),
    lng: float | None = Form(None),
    geo_accuracy_m: float | None = Form(None),
    # Minted once when the capture is queued and resent on every attempt, so
    # all attempts at one capture carry the same value. Optional: an older
    # client, or a direct API caller, simply gets no protection.
    client_token: str | None = Form(None),
    # "exif" is a camera-roll import: coordinates read from the file rather
    # than observed live. Trusted at the same level as "device_gps" -- the
    # client supplies lat/lng in both cases, and in this one it got them from
    # this server's own /photo/metadata parse.
    geo_source: Literal["device_gps", "pin", "none", "exif"] = Form(...),
    captured_at: datetime = Form(...),
    date_precision: Annotated[DatePrecision, Form()] = "exact",
    reported_at: datetime | None = Form(None),
    note: str | None = Form(None),
    # Offer this sighting to the team for the daily @nammaindies post. Ignored
    # unless the observer has consented -- see app/social.py.
    share_with_team: bool = Form(False),
    sex: Literal["male", "female", "unsure"] | None = Form(None),
    # The language picked on the recorder for this note (#167); absent, the
    # observer's usual one is the hint.
    note_language: str | None = Form(None, max_length=8),
    usual_language: str | None = Form(None, max_length=8),
    ear_notch: Literal["none", "left", "right", "unsure"] | None = Form(None),
    condition: Literal["healthy", "injured", "unsure"] | None = Form(None),
    # Accepted and ignored: queued offline captures still carry this field, and
    # rejecting them on replay would strand exactly the sightings we promised
    # to keep. Remove once no client in the field sends it.
    override_no_dog: bool = Form(False),
    observer_id: UUID = Depends(require_observer),
    storage: S3Storage = Depends(get_storage),
):
    # NO `conn=Depends(get_conn)`, and that is the fix rather than a tidy-up.
    #
    # A yield-dependency holds its connection for the whole request, and
    # FastAPI does not release it before Starlette runs the background tasks.
    # So every upload held TWO of the pool's connections at once: the
    # request's, and the one its background task acquired. Against
    # db_pool_max=30 that caps concurrency at fifteen uploads; the sixteenth
    # waits for a connection nobody can release, `asyncpg.acquire()` has no
    # timeout, and the API never recovers.
    #
    # Measured before this change on a 20-core box: 15 concurrent clips took
    # 19 s and all succeeded, 30 completed ZERO and wedged the API
    # permanently -- after which even single photo uploads hung. Postgres
    # showed all 30 connections checked out and idle while /health kept
    # answering 200, because it touches no database.
    #
    # Connections are now taken only around real database work. The decode,
    # the frame extraction and the S3 uploads -- seconds of it -- hold none.
    pool = request.app.state.pool

    if not photos and video is None:
        raise HTTPException(
            status_code=422, detail="at least one photo or a video is required"
        )
    # A retry of a capture that already landed returns the original rather than
    # creating a second sighting. Checked up front so a repeat costs one query
    # instead of a decode, two S3 uploads and an embedding.
    #
    # The unique index is what actually guarantees this -- two attempts racing
    # (an installed PWA and a browser tab flushing the same IndexedDB rows at
    # once) can both pass this check, and the INSERT below is where one of them
    # loses. This is the cheap path, not the correctness one.
    if client_token:
        async with pool.acquire() as conn:
            existing = await conn.fetchrow(
                "SELECT s.id, s.processing_state, array_agg(p.id ORDER BY p.created_at, p.id) AS photo_ids "
                "FROM sightings s LEFT JOIN photos p ON p.sighting_id = s.id "
                "WHERE s.client_token = $1 AND s.observer_id = $2 "
                "GROUP BY s.id",
                client_token, observer_id,
            )
        if existing is None:
            async with pool.acquire() as conn:
                capture = await conn.fetchrow(
                    # Only a /capture upload, not the capture row every sighting gets
                    # (same id, same commit): a racing winner's pair must read as a replay.
                    "SELECT id,processing_state FROM captures WHERE observer_id=$1 AND client_token=$2 "
                    "AND NOT EXISTS (SELECT 1 FROM sightings s WHERE s.id = captures.id)",
                    observer_id, client_token)
            if capture is not None:
                raise HTTPException(409, {"capture_id": str(capture["id"]), "processing_state": capture["processing_state"], "message": "upload already accepted by /capture; poll its status"})
        if existing is not None:
            logger.info(
                "duplicate submission for client_token=%s; returning sighting=%s",
                client_token, existing["id"],
            )
            mark_replay(request)
            return JSONResponse(
                status_code=201,
                content={
                    "sighting_id": str(existing["id"]),
                    "photo_ids": [str(i) for i in (existing["photo_ids"] or []) if i],
                    "duplicate": True,
                    "processing_state": existing["processing_state"],
                },
            )

    # Range-check before PostGIS sees it. `geography(Point,4326)` does not
    # reject an out-of-range latitude -- it wraps it. A GPS glitch or a client
    # bug sending lat=999 was silently stored as -81.0, a real coordinate in
    # Antarctica, and rendered on the map like any other pin. Silent relocation
    # is worse than a rejection, because nothing downstream can tell it happened.
    if lat is not None and not (-90.0 <= lat <= 90.0):
        raise HTTPException(status_code=422, detail="lat must be between -90 and 90")
    if lng is not None and not (-180.0 <= lng <= 180.0):
        raise HTTPException(status_code=422, detail="lng must be between -180 and 180")
    # Negative accuracy is not a smaller error, it is a malformed one.
    if geo_accuracy_m is not None and geo_accuracy_m < 0:
        raise HTTPException(status_code=422, detail="geo_accuracy_m cannot be negative")

    if photos and video is not None:
        raise HTTPException(
            status_code=422, detail="provide either photos or a video, not both"
        )
    if audio is not None and video is not None:
        raise HTTPException(
            status_code=422, detail="a clip's own sound is its note; send no separate voice note"
        )
    # Read before any media is stored, so a bad note is refused up front.
    voice_note = await read_voice_note(audio) if audio is not None else None
    chosen_language = check_choice(note_language)
    usual_sent = check_choice(usual_language)

    sighting_id = uuid7()

    processed_frames: list[ProcessedPhoto]
    raw_video: bytes | None = None
    if video is not None and settings.media_jobs_enabled:
        raw_video = await _read_bounded(video, settings.media_max_video_bytes)
        processed_frames = []
        raws = []
    elif video is not None:
        # Read once into a variable: an UploadFile is a stream, so reading it a
        # second time yields b"" -- and the clip is now needed twice, for frame
        # extraction and for storage.
        raw_video = await video.read()
        try:
            # Decoding is CPU-bound and can run for seconds on a long clip;
            # off the event loop so it does not stall every other request.
            processed_frames = await run_in_threadpool(
                extract_diverse_frames, raw_video
            )
        except (ValueError, OSError, RuntimeError):
            raise HTTPException(
                status_code=422, detail="could not read video / no decodable frames"
            )
        # The extracted frames are what the background tasks see, so
        # dog-confidence and the embedding score exactly the bytes we stored.
        # The clip is kept too (below) so a better detector or a newer
        # embedding model can be re-run over the original footage -- which
        # discard-after-extraction made impossible: every frame not chosen was
        # gone for good.
        raws = [p.original for p in processed_frames]
    else:
        # Read once. An UploadFile is a stream: reading it a second time yields
        # b"", so `raws` has to be the single source for both the stored photo
        # and the background tasks.
        if settings.media_jobs_enabled:
            if len(photos) > MAX_PHOTOS:
                raise HTTPException(422, f"at most {MAX_PHOTOS} photos allowed")
            raws = [await _read_bounded(f, settings.media_max_photo_bytes) for f in photos]
        else:
            raws = [await f.read() for f in photos]
        # Off the event loop. process_photo is pure CPU -- EXIF strip, a
        # full-resolution WebP encode, a thumbnail and a phash -- and running it
        # inline blocks every other request for its duration. That is
        # head-of-line blocking, not a deadlock, and it is what made concurrent
        # uploads appear to hang: 16 at once, 11 returned in ~1.5s and 6 sat
        # behind them until the client gave up at 90s. Every other heavy call
        # here was already offloaded; this one was missed because it is the only
        # one on the user's critical path rather than in a background task.
        try:
            processed_frames = [
                await run_in_threadpool(process_photo, raw) for raw in raws
            ]
        except Exception:
            # An unreadable upload -- truncated by a flaky camera, an odd
            # format, bytes that are not an image at all -- used to escape as a
            # 500. That is not merely an ugly error: the offline queue treats
            # 4xx as permanent and 5xx as retryable, and its drain *breaks* on a
            # retryable failure. So one corrupt photo stopped the whole queue,
            # and every sighting behind it never synced, on every pass, forever.
            #
            # 422 makes it a permanent failure the queue can set aside and move
            # past, which is exactly how the video path already treats a clip it
            # cannot decode.
            logger.warning(
                "unreadable photo upload from observer=%s", observer_id, exc_info=True
            )
            raise HTTPException(
                status_code=422, detail="could not read one of the photos"
            )

    photo_rows = []
    first_phash: str | None = None
    for p in processed_frames:
        photo_id = uuid7()
        if first_phash is None:
            first_phash = p.phash
        orig_key = f"sightings/{sighting_id}/{photo_id}.webp"
        await storage.put(orig_key, p.original, p.content_type)
        await storage.put(thumb_key(orig_key), p.thumbnail, p.content_type)
        photo_rows.append(
            {
                "id": photo_id,
                "s3_key": orig_key,
                "width": p.width,
                "height": p.height,
                "phash": p.phash,
                # A photo someone chose, not a frame sampled from their clip:
                # only the former can be "the same photo picked twice", which is
                # what the identical-photo rule links on (app.identical).
                "content_sha256": None if video is not None else p.content_sha256,
            }
        )

    clip_key: str | None = None
    if raw_video is not None:
        # Beside the frames it produced, under the same sighting prefix, so a
        # sighting's objects stay together for lifecycle rules and deletion.
        clip_key = f"sightings/{sighting_id}/clip.mp4"
        try:
            await storage.put(clip_key, raw_video, video.content_type or "video/mp4")
        except Exception:
            if settings.media_jobs_enabled:
                raise HTTPException(503, "clip storage unavailable; retry upload")
            # Same contract as every other optional step here: never lose the
            # sighting over it. The frames are already stored and are what
            # matching uses; a missing clip costs re-processing later, not the
            # observation.
            logger.warning(
                "failed to store clip for sighting=%s; frames kept",
                sighting_id, exc_info=True,
            )
            clip_key = None

    audio_key: str | None = None
    if voice_note is not None:
        raw_audio, audio_ext, audio_type = voice_note
        audio_key = f"sightings/{sighting_id}/audio.{audio_ext}"
        try:
            await storage.put(audio_key, raw_audio, audio_type)
        except Exception:
            # Unlike a clip, a note has no other copy: the frames carry a clip's
            # evidence, nothing carries what someone said. Fail the upload so the
            # queue retries it whole rather than save the sighting without it.
            raise HTTPException(503, "voice note storage unavailable; retry upload")

    geog_present = geo_source != "none" and lat is not None and lng is not None
    attrs = {
        k: v
        for k, v in {
            "note": note,
            "sex": sex,
            "ear_notch": ear_notch,
            "condition": condition,
        }.items()
        if v
    }
    if video is not None:
        attrs["source"] = "video"

    try:
        async with pool.acquire() as conn:
            async with conn.transaction():
                if geog_present:
                    await conn.execute(
                        """
                        INSERT INTO sightings
                            (id, observer_id, captured_at, reported_at, geog, geo_source,
                             geo_accuracy_m, individual_id, match_status, review_status,
                             phash, attrs, client_token, date_precision)
                        VALUES
                            ($1, $2, $3, $4,
                             ST_SetSRID(ST_MakePoint($5, $6), 4326)::geography,
                             $7, $8, NULL, 'unmatched', 'valid', $9, $10::jsonb, $11, $12)
                        """,
                        sighting_id,
                        observer_id,
                        captured_at,
                        reported_at,
                        lng,
                        lat,
                        geo_source,
                        geo_accuracy_m,
                        first_phash,
                        json.dumps(attrs),
                        client_token,
                        date_precision,
                    )
                else:
                    await conn.execute(
                        """
                        INSERT INTO sightings
                            (id, observer_id, captured_at, reported_at, geog, geo_source,
                             geo_accuracy_m, individual_id, match_status, review_status,
                             phash, attrs, client_token, date_precision)
                        VALUES
                            ($1, $2, $3, $4, NULL, $5, $6, NULL, 'unmatched', 'valid',
                             $7, $8::jsonb, $9, $10)
                        """,
                        sighting_id,
                        observer_id,
                        captured_at,
                        reported_at,
                        geo_source,
                        geo_accuracy_m,
                        first_phash,
                        json.dumps(attrs),
                        client_token,
                        date_precision,
                    )

                # Off every shared surface until screened (#181). The insert
                # trigger has just made this sighting's capture.
                await screening.start(conn, await conn.fetchval(
                    "SELECT capture_id FROM sightings WHERE id = $1", sighting_id))

                if share_with_team:
                    await mark_shared(conn, sighting_id, observer_id)

                if audio_key is not None:
                    capture_id = await conn.fetchval(
                        "UPDATE sightings SET audio_s3_key = $1 WHERE id = $2 RETURNING capture_id",
                        audio_key, sighting_id,
                    )
                    hint, forced = await hint_for(conn, observer_id, chosen_language, usual_sent)
                    await enqueue_transcription(conn, capture_id, "note", audio_key, hint=hint, forced=forced)

                for row in photo_rows:
                    await conn.execute(
                        """
                        INSERT INTO photos (id, sighting_id, s3_key, width, height,
                                            phash, content_sha256)
                        VALUES ($1, $2, $3, $4, $5, $6, $7)
                        """,
                        row["id"],
                        sighting_id,
                        row["s3_key"],
                        row["width"],
                        row["height"],
                        row["phash"],
                        row["content_sha256"],
                    )

                if raw_video is not None:
                    # On the capture the insert trigger just made for this
                    # sighting. Before resolution, which is what reads it: the
                    # same clip uploaded twice is the same dog (app.identical).
                    await conn.execute(
                        "UPDATE captures SET clip_sha256 = $1 "
                        "WHERE id = (SELECT capture_id FROM sightings WHERE id = $2)",
                        hashlib.sha256(raw_video).hexdigest(), sighting_id,
                    )

                if settings.media_jobs_enabled:
                    if clip_key is not None:
                        capture_id = await conn.fetchval(
                            "UPDATE sightings SET clip_s3_key=$1 WHERE id=$2 RETURNING capture_id",
                            clip_key, sighting_id)
                        # The clip's sound is its note (#96).
                        hint, _ = await hint_for(conn, observer_id, None, usual_sent)
                        await enqueue_transcription(conn, capture_id, "clip", clip_key, hint=hint)
                    await enqueue(conn, sighting_id, "video" if video is not None else "photo")
                # Nothing noted about it: the local model may describe the animal (#160).
                await enqueue_description(conn, sighting_id)

            if clip_key is not None and not settings.media_jobs_enabled:
                # A follow-up UPDATE rather than a column in both INSERT
                # variants: they differ only in whether a geography is
                # supplied, and adding the same field to each is two places to
                # forget it. On the connection already open, not a second one.
                try:
                    await conn.execute(
                        "UPDATE sightings SET clip_s3_key = $1 WHERE id = $2",
                        clip_key, sighting_id,
                    )
                except Exception:
                    logger.warning(
                        "stored clip for sighting=%s but could not record its key",
                        sighting_id, exc_info=True,
                    )
    except asyncpg.exceptions.UniqueViolationError:
        # Two attempts at one capture raced past the pre-check -- an installed
        # PWA and a browser tab flushing the same IndexedDB rows at the same
        # moment. The unique index is what makes that safe; this is where the
        # loser finds out. Return the winner's sighting, exactly as the
        # pre-check would have.
        async with pool.acquire() as conn:
            winner = await conn.fetchrow(
                "SELECT s.id, s.processing_state, array_agg(p.id ORDER BY p.created_at, p.id) AS photo_ids "
                "FROM sightings s LEFT JOIN photos p ON p.sighting_id = s.id "
                "WHERE s.client_token = $1 AND s.observer_id = $2 GROUP BY s.id",
                client_token, observer_id,
            )
        if winner is None:
            async with pool.acquire() as conn:
                capture = await conn.fetchrow(
                    # Only a /capture upload, not the capture row every sighting gets
                    # (same id, same commit): a racing winner's pair must read as a replay.
                    "SELECT id,processing_state FROM captures WHERE observer_id=$1 AND client_token=$2 "
                    "AND NOT EXISTS (SELECT 1 FROM sightings s WHERE s.id = captures.id)",
                    observer_id, client_token)
            if capture is not None:
                raise HTTPException(409, {"capture_id": str(capture["id"]), "processing_state": capture["processing_state"], "message": "upload already accepted by /capture; poll its status"})
            raise
        logger.info(
            "concurrent duplicate for client_token=%s; returning sighting=%s",
            client_token, winner["id"],
        )
        mark_replay(request)
        return JSONResponse(
            status_code=201,
            content={
                "sighting_id": str(winner["id"]),
                "photo_ids": [str(i) for i in (winner["photo_ids"] or []) if i],
                "duplicate": True,
                "processing_state": winner["processing_state"],
            },
        )

    # One task, one detection pass per photo. This was two tasks racing over
    # the same bytes with two yolo26x forward passes; see _analyse_and_save.
    if not settings.media_jobs_enabled:
        background_tasks.add_task(
            _analyse_and_save,
            request.app.state.pool,
            sighting_id,
            [r["id"] for r in photo_rows],
            raws,
        )

    return JSONResponse(
        status_code=201,
        content={
            "sighting_id": str(sighting_id),
            "photo_ids": [str(r["id"]) for r in photo_rows],
            "processing_state": "queued" if settings.media_jobs_enabled else "legacy",
        },
    )
