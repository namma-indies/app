"""Re-identification endpoints: what does this sighting look like, and what did
a human decide about it.

The decision itself lives in `app.matching`; this layer is transport only.
"""

import json
import logging
from typing import Literal
from uuid import UUID, uuid5

import numpy as np
from fastapi import APIRouter, Depends, Form, HTTPException

from app.aggregates import animal_present, countable_sighting, owner_active, screened, visible_to
from app.auth.deps import require_observer
from app.config import settings
from app.deps import get_conn, get_storage
from app.embed import MODEL_NAME
from app.ids import uuid7
from app.matching import find_candidates
from app.opaque_ids import either, seal
from app.photos import thumb_key
from app.precision import Located, distance_m, resolve_precision
from app.reid_recipe import ACTIVE_RECIPE
from app.shared_photos import link
from app.storage.s3 import S3Storage

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/sighting/{sighting_id}/match")
async def get_match(
    sighting_id: UUID,
    observer_id: UUID = Depends(require_observer),
    conn=Depends(get_conn),
):
    """Current match state plus ranked candidates.

    Safe to poll: the embedding is written by a background task a second or two
    after the 201, so the client may legitimately see `pending` first. That
    window is also the opening for asking the contributor for more evidence
    while they are still standing next to the animal.
    """
    # Yours only, and someone else's is the same 404 as one that does not
    # exist. This answers questions about the sightings near the one asked
    # about, and that is the contributor's business while they are still
    # standing there -- not a way for anyone else to learn about a sighting
    # they did not log.
    row = await conn.fetchrow(
        "SELECT match_status, individual_id, processing_state FROM sightings "
        "WHERE id=$1 AND observer_id=$2",
        sighting_id,
        observer_id,
    )
    if row is None:
        raise HTTPException(status_code=404, detail="no such sighting")

    embedded = await conn.fetchval(
        """
        SELECT EXISTS (
            SELECT 1 FROM photos p
            JOIN embeddings e ON e.photo_id = p.id AND e.model = $2 AND e.recipe = $3
            WHERE p.sighting_id = $1 AND e.vec_miew IS NOT NULL
        )
        """,
        sighting_id,
        MODEL_NAME,
        ACTIVE_RECIPE,
    )
    if not embedded:
        # Distinguishes "not scored yet" from "scored, found nothing" -- the
        # client should keep polling for the former and stop for the latter.
        state = row["processing_state"]
        status = state if state in ("no_animal", "failed") else "pending"
        return {"status": status, "processing_state": state, "candidates": [], "proposals": []}

    # Read-only from here. Resolution happens once, in the background task that
    # writes the embeddings; running it here meant every poll deleted and
    # recreated the pending proposals, so a client that read a proposal ID and
    # then acted on it got a 404 for a row it had just been handed.
    #
    # Candidates are still computed live because ranking is a pure query -- it
    # writes nothing, and recomputing keeps the list fresh as neighbours arrive.
    rows = await conn.fetch(
        """
        SELECT e.vec_miew::text AS vec,
               ST_Y(s.geog::geometry) AS lat,
               ST_X(s.geog::geometry) AS lng
        FROM sightings s
        JOIN photos p ON p.sighting_id = s.id
        JOIN embeddings e ON e.photo_id = p.id AND e.model = $2
        WHERE s.id = $1 AND e.vec_miew IS NOT NULL AND e.recipe = $3
        ORDER BY e.created_at
        """,
        sighting_id,
        MODEL_NAME,
        ACTIVE_RECIPE,
    )
    if not rows:
        # Frames can be removed between the existence check and this read.
        return {"status": "pending", "processing_state": row["processing_state"],
                "candidates": [], "proposals": []}
    vecs = [
        np.array([float(x) for x in r["vec"].strip("[]").split(",")], dtype=np.float32)
        for r in rows
    ]
    candidates = await find_candidates(
        conn,
        vecs,
        lat=rows[0]["lat"],
        lng=rows[0]["lng"],
        radius_m=settings.reid_radius_m,
        exclude_sighting_id=sighting_id,
        limit=settings.reid_max_candidates,
    )
    # Not someone this viewer blocked, or who blocked them (#180). Shown, not
    # searched: which candidates exist for the matcher is the same for all.
    # Nor an upload still being screened (#181): matching searches those, so
    # what is shown has to leave them out.
    mine: set = set()
    if candidates:
        hidden = {r["id"] for r in await conn.fetch(
            f"SELECT s.id FROM sightings s WHERE s.id = ANY($1::uuid[])"
            f" AND NOT ({visible_to('$2')} AND {screened('s')})",
            [c.sighting_id for c in candidates], observer_id)}
        candidates = [c for c in candidates if c.sighting_id not in hidden]
        mine = {r["id"] for r in await conn.fetch(
            "SELECT id FROM sightings WHERE id = ANY($1::uuid[]) AND observer_id = $2",
            [c.sighting_id for c in candidates], observer_id)}

    proposals = await conn.fetch(
        f"""
        SELECT mp.id, mp.candidate_individual_id, mp.score, i.name
        FROM match_proposals mp
        LEFT JOIN individuals i ON i.id = mp.candidate_individual_id
        WHERE mp.sighting_id = $1 AND mp.status = 'pending'
          -- The other side of the pair is showing (#181).
          AND (mp.candidate_sighting_id IS NULL OR EXISTS (
              SELECT 1 FROM sightings s WHERE s.id = mp.candidate_sighting_id AND {screened('s')}))
        ORDER BY mp.score DESC
        """,
        sighting_id,
    )

    return {
        # Straight from the row the background task wrote, rather than a
        # decision recomputed per request.
        "status": row["match_status"] or "unmatched",
        "processing_state": row["processing_state"],
        "individual_id": str(row["individual_id"]) if row["individual_id"] else None,
        # Ask for a short clip rather than a yes/no: something cleared the bar
        # on too little evidence for the contributor to answer confidently.
        "suggest_video": bool(proposals) and len(vecs) < settings.reid_thin_evidence_frames,
        "candidates": [
            {
                # Sealed unless yours: a plain id says when it was uploaded.
                "sighting_id": str(c.sighting_id if c.sighting_id in mine else seal(c.sighting_id)),
                "photo_id": str(c.photo_id if c.sighting_id in mine else seal(c.photo_id)),
                "individual_id": str(c.individual_id) if c.individual_id else None,
                "similarity": round(c.similarity, 4),
                # No distance. The query point is the uploader's to choose, so a
                # distance to someone else's sighting is a measurement of where
                # that sighting is; nothing in the app shows it anyway.
            }
            for c in candidates
        ],
        "proposals": [
            {
                "id": str(p["id"]),
                "individual_id": str(p["candidate_individual_id"])
                if p["candidate_individual_id"]
                else None,
                "name": p["name"],
                "score": round(float(p["score"]), 4),
            }
            for p in proposals
        ],
    }


MAX_REVIEW = 100


@router.get("/proposals")
async def list_proposals(
    observer_id: UUID = Depends(require_observer),
    conn=Depends(get_conn),
    storage: S3Storage = Depends(get_storage),
):
    """Matches waiting for a verdict, from anyone's sightings.

    Separate from `GET /sighting/{id}/match`, which answers "what about this
    one sighting" and needs the caller to already know which sighting to ask
    about. Nothing knows that -- proposals are written by a background task
    minutes after the upload, long after the contributor has put the phone
    away. Without a list they are unreachable, which is why `individuals` is
    empty in production despite the pipeline running end to end.

    Returns the matched gallery photo and the query's supporting views, with
    thumbnails and originals for zoom. Old proposals use the earliest photo.
    Each side carries a date, because the question
    is "are these the same dog" and it cannot be answered from ids and a
    score. `mine` per side says only what the viewer already knows.

    Each side also carries where it was taken, at exactly the precision the
    public `/map` gives this viewer for that sighting and no finer (issue #45,
    `app/precision.py`): exact for the viewer's own, the grid cell for anyone
    else's, and nothing at all for a sighting `/map` would not show this
    viewer. Someone else's side is a day and no time, so its ids are sealed
    (`app/opaque_ids.py`) and its photos come through `app/shared_photos.py`.
    `distance_m` is measured between the two coordinates returned, never
    from an exact point the response withholds -- otherwise the distance from
    the viewer's own exact sighting would locate the other one inside its cell.

    Open to every observer. It used to list only pairs where the viewer had
    logged both sightings (issue #29), which left every cross-observer match --
    the ones that join the population up -- with nobody allowed to decide it.
    Pairs involving the viewer's own sightings come first, since that is where
    they remember the animal and the street; within that, by score.
    """
    rows = await conn.fetch(
        f"""
        SELECT mp.id, mp.score, mp.query_photo_ids, mp.matched_photo_id,
               a.id AS a_id, a.species AS a_species, a.captured_at AS a_when, a.date_precision AS a_when_precision, pa.id AS a_photo_id,
               a.observer_id = $1 AS a_mine,
               b.id AS b_id, b.species AS b_species, b.captured_at AS b_when, b.date_precision AS b_when_precision, pb.id AS b_photo_id,
               b.observer_id = $1 AS b_mine,
               -- Read only to be passed through resolve_precision below, the
               -- same function /map uses; never returned as they are for
               -- anyone else's sighting.
               ST_Y(a.geog::geometry) AS a_lat, ST_X(a.geog::geometry) AS a_lng,
               ST_Y(b.geog::geometry) AS b_lat, ST_X(b.geog::geometry) AS b_lng,
               -- Would /map show this viewer this sighting? The pair filters
               -- below are close to /map's but not identical (a duplicate, for
               -- one, is off the map), so the card asks /map's own question
               -- rather than assuming the answer.
               EXISTS (SELECT 1 FROM sightings s WHERE s.id = a.id AND s.geog IS NOT NULL
                       AND {countable_sighting()} AND {visible_to('$1')}) AS a_on_map,
               EXISTS (SELECT 1 FROM sightings s WHERE s.id = b.id AND s.geog IS NOT NULL
                       AND {countable_sighting()} AND {visible_to('$1')}) AS b_on_map
        FROM match_proposals mp
        JOIN sightings a ON a.id = mp.sighting_id
        JOIN sightings b ON b.id = mp.candidate_sighting_id
        -- Keep one row per proposal. New proposals show their recorded
        -- evidence; historical ones fall back to the earliest photo.
        -- A recorded view first; the earliest photo when none was recorded
        -- (NULL, or an empty list) or every recorded one is gone, so a card
        -- is never blank while "same" can still be pressed.
        LEFT JOIN LATERAL (
            SELECT id FROM photos WHERE sighting_id = a.id
            ORDER BY (id = ANY(COALESCE(mp.query_photo_ids, '{{}}'::uuid[]))) DESC, created_at, id LIMIT 1
        ) pa ON TRUE
        LEFT JOIN LATERAL (
            SELECT id FROM photos WHERE sighting_id = b.id
            ORDER BY (id = mp.matched_photo_id) DESC NULLS LAST, created_at, id LIMIT 1
        ) pb ON TRUE
        WHERE mp.status = 'pending'
          -- Both sides must be showing. A pair where one photo is hidden
          -- pending review is not a question anyone should be answering: a
          -- `same` verdict on it would fold content under review into an
          -- identity, which no moderator decision afterwards can unpick.
          AND a.review_status = 'valid'
          AND b.review_status = 'valid'
          -- Nor a pair with someone who has asked to leave (#179).
          AND {owner_active('a')}
          AND {owner_active('b')}
          -- Nor one still held by screening (#181): the same reason as above.
          AND {screened('a')}
          AND {screened('b')}
          -- Nor a pair with someone this viewer blocked, or who blocked them:
          -- they cannot rule on each other's pairs; anyone else still can.
          AND {visible_to('$1', 'a')}
          AND {visible_to('$1', 'b')}
          -- animal_present() is written against alias `s`; this query has no
          -- `s`, only `a` and `b`, so re-alias with a plain string replace
          -- rather than a second function. Safe only because every
          -- alias-qualified column in the predicate is on `s` -- see the
          -- guard test in test_animal_filter.py.
          AND {animal_present().replace("s.", "a.")}
          AND {animal_present().replace("s.", "b.")}
        -- Both sides yours, then one, then none. MAX_REVIEW cuts after the
        -- sort, so a busy cohort cannot push your own pairs off the end.
        ORDER BY (a.observer_id = $1)::int + (b.observer_id = $1)::int DESC,
                 mp.score DESC, mp.id
        LIMIT $2
        """,
        observer_id,
        MAX_REVIEW,
    )
    if not rows:
        return {"proposals": [], "propose_min": settings.reid_propose_min}

    photo_ids = {pid for r in rows for pid in (
        r["a_photo_id"], r["b_photo_id"], *(r["query_photo_ids"] or [])) if pid}
    photos = await conn.fetch("""
        SELECT p.id, p.sighting_id, p.s3_key, ai.id AS instance_id
        FROM photos p
        LEFT JOIN animal_instances ai ON ai.evidence_photo_id = p.id
            AND ai.sighting_id = p.sighting_id
        WHERE p.id = ANY($1::uuid[])
        ORDER BY p.created_at, p.id
    """, list(photo_ids))
    # Only sign evidence belonging to the expected side, including when an old
    # proposal has lost its original photo. Array IDs never grant photo access.
    allowed = {(r["a_id"], pid) for r in rows
               for pid in (*(r["query_photo_ids"] or []), r["a_photo_id"])}
    allowed.update((r["b_id"], r["b_photo_id"]) for r in rows)
    photos = [p for p in photos if (p["sighting_id"], p["id"]) in allowed]
    mine_by_sighting = {r[f"{side}_id"]: r[f"{side}_mine"] for r in rows for side in "ab"}
    keys = list(dict.fromkeys(key for p in photos if mine_by_sighting[p["sighting_id"]]
                             for key in (p["s3_key"], thumb_key(p["s3_key"]))))
    urls = dict(zip(keys, await storage.urls(keys)))
    by_id = {p["id"]: p for p in photos}

    def evidence(pid, sighting_id):
        p = by_id.get(pid)
        if p is None or p["sighting_id"] != sighting_id:
            return None
        if not mine_by_sighting[sighting_id]:
            return {"photo_id": str(seal(p["id"])),
                    "instance_id": str(seal(p["instance_id"])) if p["instance_id"] else None,
                    "photo_url": link(p["s3_key"], view="match", full=True),
                    "thumb_url": link(p["s3_key"], view="match")}
        return {"photo_id": str(p["id"]),
                "instance_id": str(p["instance_id"]) if p["instance_id"] else None,
                "photo_url": urls[p["s3_key"]],
                "thumb_url": urls[thumb_key(p["s3_key"])]}

    def where(r, name) -> Located | None:
        # The viewer's own sighting is theirs to see exactly, as on /map and
        # /dex. Anyone else's gets exactly what /map would give this viewer:
        # the same function, the same cell, or nothing when /map shows nothing.
        mine = r[f"{name}_mine"]
        if not mine and not r[f"{name}_on_map"]:
            return None
        return resolve_precision(r[f"{name}_lat"], r[f"{name}_lng"],
                                 viewer_contributed=mine, cell_m=settings.map_coarsen_cell_m)

    def location(at: Located | None):
        if at is None:
            return None
        return {"lat": at.lat, "lng": at.lng, "precision": at.precision, "cell_m": at.cell_m}

    def side(r, name, at):
        primary = evidence(r[f"{name}_photo_id"], r[f"{name}_id"])
        ids = r["query_photo_ids"] if name == "a" else None
        views = [view for pid in (ids or [])
                 if (view := evidence(pid, r[f"{name}_id"])) is not None]
        if not views and primary is not None:
            # Nothing recorded, or every recorded view since deleted.
            views = [primary]
        sighting_id = r[f"{name}_id"]
        return {"sighting_id": str(sighting_id if r[f"{name}_mine"] else seal(sighting_id)),
                "species": r[f"{name}_species"],
                "date": r[f"{name}_when"].date().isoformat(),
                "date_precision": r[f"{name}_when_precision"],
                "thumb_url": primary["thumb_url"] if primary else None,
                "photo_url": primary["photo_url"] if primary else None,
                "photo_id": primary["photo_id"] if primary else None,
                "instance_id": primary["instance_id"] if primary else None,
                "matched": name == "b" and r["matched_photo_id"] is not None
                           and r["matched_photo_id"] == r["b_photo_id"],
                # The proposal recorded its evidence (every new one does, with
                # a matched photo), but that photo has since been deleted: the
                # card shows another photo of the sighting and says so.
                "matched_removed": name == "b" and r["query_photo_ids"] is not None
                                   and r["matched_photo_id"] is None,
                "photos": views,
                "mine": r[f"{name}_mine"],
                # None when there is no location, or none this viewer may see.
                "location": location(at)}

    def card(r):
        a, b = where(r, "a"), where(r, "b")
        return {
            # Written minutes after the later upload, so its own id dates that.
            "id": str(r["id"] if r["a_mine"] and r["b_mine"] else seal(r["id"])),
            "score": round(float(r["score"]), 4),
            "a": side(r, "a", a),
            "b": side(r, "b", b),
            # Between the two coordinates above and nothing else. Approximate
            # whenever either side is an area; the client says so.
            "distance_m": distance_m(a, b) if a and b else None,
        }

    return {
        "propose_min": settings.reid_propose_min,
        "proposals": [card(r) for r in rows],
    }


async def propose_known_names(conn, individual_id, sighting_ids):
    """Append contributor claims only after an explicit human identity verdict.

    Naming approval is a separate, still-unbuilt policy. Neither the active name
    nor a naming resolver is inferred from the person confirming the identity.
    """
    from pydantic import ValidationError
    from app.capture_contracts import AnimalDetails

    rows = await conn.fetch("""SELECT s.id,s.attrs,COALESCE(c.observer_id,s.observer_id) AS author
        FROM sightings s LEFT JOIN captures c ON c.id=s.capture_id
        WHERE s.individual_id=$1 AND s.id=ANY($2::uuid[])""", individual_id, sighting_ids)
    for row in rows:
        attrs = json.loads(row["attrs"]) if isinstance(row["attrs"], str) else row["attrs"]
        try:
            name = AnimalDetails(known_name=(attrs or {}).get("known_name")).known_name
        except ValidationError:
            continue
        if name is None:
            continue
        # One claim per sighting/name/identity, even across later confirmations.
        # Keep separate contributors' claims; a shared name is never an identity key.
        event_id = uuid5(row["id"], json.dumps([str(individual_id), name], ensure_ascii=False))
        await conn.execute("""INSERT INTO individual_names (id,individual_id,name,proposed_by,status)
            VALUES ($1,$2,$3,$4,'proposed') ON CONFLICT (id) DO NOTHING""",
            event_id, individual_id, name, row["author"])


@router.post("/proposal/{proposal_id}")
async def resolve_proposal(
    proposal_id: UUID,
    verdict: Literal["same", "different"] = Form(...),
    observer_id: UUID = Depends(require_observer),
    conn=Depends(get_conn),
):
    """Record a human verdict on a proposed match.

    `same` links the sighting to the individual, minting one if the candidate
    had no identity yet -- which is the normal case early on, when every prior
    sighting is unmatched. This is the only path that creates an `individual`:
    identities come from a person saying "these are the same animal", never from
    the model failing to find a match.

    Every verdict is also a labelled pair. `confirmations` is the calibration
    set for the thresholds in settings, which currently rest on almost no data.
    """
    p = await conn.fetchrow(
        """
        SELECT mp.id, mp.sighting_id, mp.candidate_individual_id, mp.candidate_sighting_id,
               mp.status
        FROM match_proposals mp
        WHERE mp.id = ANY($1::uuid[])
        """,
        either(proposal_id),
    )
    if p is None:
        raise HTTPException(status_code=404, detail="no such proposal")
    proposal_id = p["id"]
    if p["status"] != "pending":
        raise HTTPException(status_code=409, detail=f"already {p['status']}")

    # WHO MAY SAY TWO SIGHTINGS ARE ONE DOG
    # -------------------------------------
    # Anyone signed in. This used to be the observer who logged both
    # sightings, with a 403 for everyone else until an adjudication path
    # existed (issue #29). None does yet, so every cross-observer match -- the
    # ones that join the population up -- sat pending with nobody allowed to
    # decide it.
    #
    # The judgement is weaker from a stranger, who has only the pixels, and
    # MiewID's own numbers say pixels are not enough: two different dogs that
    # resemble each other score 0.7122, while the best score between two
    # sightings of the SAME dog was 0.5532. That is answered later by disputes
    # and by weighting verdicts on who gave them, not by refusing the verdict
    # now. `confirmations` records who decided, which is the input both need.
    #
    # The 409 checks below stay: a verdict still cannot land on a proposal
    # that moved, on a sighting under review, or across separated animals.
    sighting_id = p["sighting_id"]
    individual_id = p["candidate_individual_id"]

    async with conn.transaction():
        from app.matching import lock_matching
        await lock_matching(conn)
        current = await conn.fetchrow("SELECT status FROM match_proposals WHERE id=$1 FOR UPDATE", proposal_id)
        if current is None or current["status"] != "pending":
            raise HTTPException(409, "proposal was resolved or replaced")
        locked = await conn.fetch(
            "SELECT id,individual_id,review_status FROM sightings WHERE id=ANY($1::uuid[]) ORDER BY id FOR UPDATE",
            [sighting_id, p["candidate_sighting_id"]],
        )
        # Visibility, not ownership: a sighting reported or taken down since
        # the queue was read must not be folded into an identity.
        if any(r["review_status"] != "valid" for r in locked):
            raise HTTPException(409, "sighting visibility changed")
        # Nor one this observer can no longer see: its contributor blocked, or
        # blocking them, or banned or leaving since the pair was read (#179,
        # #180). Hidden from the list is not enough while a cached id still
        # works. Anyone who can still see both sides can still rule.
        visible = await conn.fetchval(
            f"""SELECT count(*) FROM sightings s WHERE s.id = ANY($1::uuid[])
                AND {owner_active('s')} AND {screened('s')} AND {visible_to('$2')}""",
            [sighting_id, p["candidate_sighting_id"]], observer_id)
        if visible != len(locked):
            raise HTTPException(409, "sighting visibility changed")
        if verdict == "same":
            from app.matching import ensure_compatible_observations
            await ensure_compatible_observations(conn, [sighting_id, p["candidate_sighting_id"]])
        identities = {r["individual_id"] for r in locked if r["individual_id"] is not None}
        if individual_id is not None:
            identities.add(individual_id)
        if verdict == "same" and len(identities) > 1:
            raise HTTPException(409, "sightings already have different identities; explicit merge required")
        if verdict == "same" and identities:
            individual_id = next(iter(identities))
            await conn.execute(
                "UPDATE sightings SET individual_id=$1,match_status='confirmed' WHERE id=ANY($2::uuid[])",
                individual_id, [sighting_id, p["candidate_sighting_id"]],
            )
        if verdict == "same":
            if individual_id is None:
                # Bootstrap case: neither sighting has an identity yet, so this
                # verdict is what brings one into existence. Both sightings are
                # attached to it -- the new one below, the candidate here.
                individual_id = uuid7()
                await conn.execute(
                    """
                    INSERT INTO individuals (id, created_by, created_by_observer,
                                             created_via, status, first_seen_at,
                                             last_seen_at)
                    SELECT $1, 'feeder', $2, 'match_confirmation', 'active',
                           MIN(captured_at), MAX(captured_at)
                    FROM sightings WHERE id = ANY($3::uuid[])
                    """,
                    individual_id,
                    observer_id,
                    [sighting_id, p["candidate_sighting_id"]],
                )
                if p["candidate_sighting_id"] is not None:
                    await conn.execute(
                        "UPDATE sightings SET individual_id=$1, "
                        "match_status='confirmed' WHERE id=$2",
                        individual_id,
                        p["candidate_sighting_id"],
                    )

            await conn.execute(
                "UPDATE sightings SET individual_id=$1, match_status='confirmed' "
                "WHERE id=$2",
                individual_id,
                sighting_id,
            )
            await conn.execute(
                "UPDATE match_proposals SET status='confirmed', resolved_by=$2, "
                "updated_at=now() WHERE id=$1",
                proposal_id,
                observer_id,
            )
            # Competing proposals for the same sighting are now moot.
            await conn.execute(
                "UPDATE match_proposals SET status='rejected', resolved_by=$2, "
                "updated_at=now() WHERE sighting_id=$1 AND id<>$3 AND status='pending'",
                sighting_id,
                observer_id,
                proposal_id,
            )
        else:
            await conn.execute(
                "UPDATE match_proposals SET status='rejected', resolved_by=$2, "
                "updated_at=now() WHERE id=$1",
                proposal_id,
                observer_id,
            )
            still_open = await conn.fetchval(
                "SELECT count(*) FROM match_proposals "
                "WHERE sighting_id=$1 AND status='pending'",
                sighting_id,
            )
            if not still_open:
                await conn.execute(
                    "UPDATE sightings SET match_status='unmatched' WHERE id=$1 AND match_status<>'confirmed'",
                    sighting_id,
                )

        await conn.execute(
            """
            INSERT INTO confirmations
                (id, sighting_id, individual_id, observer_id, proposal_id, verdict)
            VALUES ($1, $2, $3, $4, $5, $6)
            """,
            uuid7(),
            sighting_id,
            individual_id if verdict == "same" else None,
            observer_id,
            proposal_id,
            verdict,
        )
        if verdict == "same":
            await propose_known_names(conn, individual_id, [sighting_id, p["candidate_sighting_id"]])

        # The number on their card, so the reviewer can be told who they just
        # made or added to rather than only that it was saved.
        number = (await conn.fetchval("SELECT number FROM individuals WHERE id=$1", individual_id)
                  if verdict == "same" else None)

    return {"status": "ok", "verdict": verdict,
            "individual_id": str(individual_id) if verdict == "same" else None,
            "number": number}
