"""The catalogue of identified individuals -- dogs, as opposed to sightings.

A sighting is "someone saw a dog at a time and place". An individual is "this
is the same animal as that one", which only exists once a human has confirmed a
match. `individuals` has carried that since the first migration and
`match.py` writes to it on every confirmed verdict, but nothing has ever read
it back, so the identities the app produces have been invisible to the people
producing them.

Two things this deliberately does not do:

* It does not name dogs. `individuals.name` exists and nothing sets it, because
  what settles a name is not decided (#4, #55, #56). Names people have
  suggested are carried beside the number, as suggestions (app/names.py).
  The number stays the title until then, which is honest: the identity is the
  re-ID grouping, not the label.
* It does not publish precise territory to everyone. See below.

LOCATION
--------
Full precision for a sighting this viewer logged; a grid cell for everyone
else's. `app/precision.py` holds the rule and the reasoning, including
why a fixed cell rather than a jittered point.

A dog card is the artefact this matters most for. `/map` shows scattered
sightings; a card gathers one animal, its history and its last known place onto
a single screen, which is the shape a person would want if they meant it harm.
So this endpoint and `/map` coarsen on the same rule at the same time -- a
precise card beside a coarse map protects nothing, and it was previously the
looser of the two.

The standing test is contribution, not a role, and it is per sighting: the
card's last known place is exact only if the viewer logged that sighting. The
thing that makes full precision safe is that the viewer was standing there,
which no permission granted by a form can reproduce -- and having photographed
the dog once, somewhere else, is not that (`seen_by_me` is still reported).

Still to come from issue #5: resolving to a named `area` polygon rather than a
cell centre, which needs area data that does not exist yet, plus the other two
dials -- delaying recent sightings, and withholding identifying markings.
"""

import asyncio
import json
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response

from app.aggregates import countable_sighting, owner_active, screened, visible_to
from app.auth.deps import require_observer
from app.config import settings
from app.deps import get_conn, get_storage
from app.embed import EMBED_DIM, MODEL_NAME
from app.names import suggested_names
from app.reid_recipe import ACTIVE_RECIPE
from app.name_privacy import shown_name
from app.shared_photos import thumb_urls
from app.place_labels import labels_for
from app.precision import resolve_precision
from app.storage.s3 import S3Storage
from app.x_client import prepare_image

router = APIRouter()

MAX_DOGS = 500
PHOTOS_PER_DOG = 4
# Sightings listed on one animal's page, newest first. A well-known dog could
# have hundreds; the page is a field guide entry, not an export.
MAX_PAGE_SIGHTINGS = 60

# How many look-alikes to offer per dog. Three is a review queue; twenty is a
# wall of thumbnails nobody reads.
LOOKALIKES_PER_DOG = 3
# Neighbours the ANN stage pulls per photo before exact re-ranking, mirroring
# matching.ANN_SHORTLIST. Cheap, and protects against fp16 mis-ranking.
ANN_PROBE = 20
# Companions listed per dog, most often seen together first. A row of faces,
# not a census of the pack.
COMPANY_PER_DOG = 4
_TAG_KEYS = ("sex", "ear_notch", "condition")


async def _look_alikes(conn, ids: list[UUID], viewer: UUID) -> dict[UUID, list[dict]]:
    """Nearest visual neighbours for each individual, ranked -- not grouped.

    WHY RANKED AND NOT THRESHOLDED
    ------------------------------
    The obvious version of this feature buckets dogs by a similarity cut-off:
    everything above X is "probably the same dog". The measured data says no
    such X exists on this population. From the run recorded in config.py: the
    best score between two sightings of the *same* dog was 0.5532, while two
    different dogs that merely resemble each other scored 0.7122 -- and that
    pair was photographed seven days apart, so it is a stable resemblance, not
    a lighting artefact. Look-alikes outscore genuine matches. Any threshold
    either admits mostly wrong pairs or admits nothing:

        cut-off   pairs surfaced   correct   precision
          0.40          75            18       24.0%
          0.50          22             8       36.4%
          0.71           2             0        0.0%

    Ranking survives what thresholding does not. Across a JPEG quality sweep
    d' collapsed 4.58 -> 3.34 while top-1 barely moved: the *order* is robust
    even when the absolute scores drift. So this returns an ordered shortlist
    with its scores exposed, and leaves "same dog?" to the human -- the same
    line matching.py draws, for the same reason.

    Similarity between two dogs is the MAX over their photo pairs, not a
    centroid. A centroid of a dog photographed from both sides is a blur of
    neither, and averaging exactly destroys the one good angle that would have
    matched.
    """
    if not ids:
        return {}
    sql = f"""
        WITH dog_vecs AS (
            SELECT s.individual_id, s.species, s.capture_id, e.vec_miew
            FROM sightings s
            JOIN photos p ON p.sighting_id = s.id
            JOIN embeddings e ON e.photo_id = p.id
            WHERE s.individual_id = ANY($1::uuid[])
              AND s.review_status = 'valid'
              AND {owner_active('s')} AND {screened('s')} AND {visible_to('$3')}
              AND e.model = $2 AND e.recipe = $4 AND e.vec_miew IS NOT NULL
        )
        SELECT dv.individual_id AS dog_id,
               n.individual_id  AS other_id,
               MAX(1 - (dv.vec_miew <=> n.vec_miew)) AS similarity
        FROM dog_vecs dv
        CROSS JOIN LATERAL (
            SELECT s2.individual_id, e2.vec_miew
            FROM embeddings e2
            JOIN photos p2 ON p2.id = e2.photo_id
            JOIN sightings s2 ON s2.id = p2.sighting_id
            WHERE e2.model = $2
              AND e2.recipe = $4
              AND e2.vec_miew IS NOT NULL
              AND s2.individual_id IS NOT NULL
              AND s2.individual_id <> dv.individual_id
              AND s2.review_status = 'valid'
              AND {owner_active('s2')} AND {screened('s2')} AND {visible_to('$3', 's2')}
              AND (dv.species IS NULL OR s2.species IS NULL OR dv.species=s2.species)
              AND s2.capture_id IS DISTINCT FROM dv.capture_id
            -- Identical cast to ix_embeddings_vec_miew_hnsw, or this silently
            -- becomes a sequential scan over every embedding in the database.
            ORDER BY e2.vec_miew::halfvec({EMBED_DIM}) <=> dv.vec_miew::halfvec({EMBED_DIM})
            LIMIT {ANN_PROBE}
        ) n
        GROUP BY dv.individual_id, n.individual_id
        ORDER BY dog_id, similarity DESC
    """
    # The lateral filters to *matched* sightings after the index walk, which is
    # the case iterative_scan exists for -- without it a dog whose neighbours
    # are all still unmatched can come back empty.
    async with conn.transaction():
        await conn.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
        rows = await conn.fetch(sql, ids, MODEL_NAME, viewer, ACTIVE_RECIPE)

    out: dict[UUID, list[dict]] = {}
    for r in rows:
        bucket = out.setdefault(r["dog_id"], [])
        if len(bucket) < LOOKALIKES_PER_DOG:
            bucket.append(
                {"id": str(r["other_id"]), "similarity": round(r["similarity"], 4)}
            )
    return out


async def _company(conn, ids: list[UUID], viewer: UUID) -> dict[UUID, list[dict]]:
    """Who each animal is seen with: other individuals in the same upload.

    One photograph or clip with several animals in it is published as one
    sighting per animal, all sharing a `capture_id` (app/captures.py). Two
    individuals whose sightings share a capture were in front of the same lens
    at the same moment, which is the strongest evidence of company there is --
    and it was already in the database, unread.

    WHY ONLY THE SAME UPLOAD
    ------------------------
    "Logged by one person within ten minutes and fifty metres" would find far
    more pairs and would be a guess: two dogs on one street corner an hour
    apart are neighbours, not companions. This counts only what a camera saw.
    The price is that single-photo uploads never contribute (their capture is
    a stand-in holding one sighting), so the list starts short and grows with
    multi-animal captures.

    A published sighting's grouping was either confident or confirmed by a
    person (`captures.recheck_held`), so there is no unsure grouping to
    exclude here. Two sightings of one capture can never be the same
    individual (`matching.observations_compatible`), so an animal is never
    its own company.

    Built from the same sightings the card counts, on both sides of the pair:
    `countable_sighting` and `visible_to`. Someone the viewer has blocked
    contributes no company, exactly as they contribute no photographs.
    """
    if not ids:
        return {}
    rows = await conn.fetch(
        f"""
        WITH seen AS (
            SELECT s.individual_id, s.capture_id, i.number
            FROM sightings s
            JOIN individuals i ON i.id = s.individual_id
            WHERE s.capture_id IS NOT NULL
              AND i.merged_into IS NULL AND i.status IS DISTINCT FROM 'merged'
              AND {countable_sighting()} AND {visible_to('$2')}
        )
        SELECT a.individual_id AS dog_id, b.individual_id AS other_id, b.number,
               count(DISTINCT a.capture_id) AS together
        FROM seen a
        JOIN seen b ON b.capture_id = a.capture_id AND b.individual_id <> a.individual_id
        WHERE a.individual_id = ANY($1::uuid[])
        GROUP BY a.individual_id, b.individual_id, b.number
        -- Most often first; the number breaks ties so the order does not
        -- shuffle between loads.
        ORDER BY dog_id, together DESC, b.number
        """,
        ids, viewer)
    out: dict[UUID, list[dict]] = {}
    for r in rows:
        bucket = out.setdefault(r["dog_id"], [])
        if len(bucket) < COMPANY_PER_DOG:
            bucket.append({"id": str(r["other_id"]), "number": r["number"], "together": r["together"]})
    return out


@router.get("/dogs")
async def get_dogs(
    observer_id: UUID = Depends(require_observer),
    conn=Depends(get_conn),
    storage: S3Storage = Depends(get_storage),
):
    return {"dogs": await _cards(conn, storage, observer_id),
            # Exposed so the UI can mark where the system would engage a human,
            # without hardcoding a number that is expected to move as verdicts
            # accumulate. It is a review hint, never a verdict.
            "propose_min": settings.reid_propose_min}


@router.get("/dogs/{individual_id}")
async def get_dog(
    individual_id: UUID,
    observer_id: UUID = Depends(require_observer),
    conn=Depends(get_conn),
    storage: S3Storage = Depends(get_storage),
):
    """One animal's own page: their card, and every sighting of them this
    viewer may see, newest first.

    WHAT A SIGHTING SAYS DEPENDS ON WHOSE IT IS
    -------------------------------------------
    A page that lists every sighting of one dog with its time and place is a
    schedule: where they are, and when. That is the shape this project has
    ruled out ("no 'usually here at 9pm'", issue #5). So your own sightings
    carry their time and their place, which you already know, and everyone
    else's carry the day they were seen and the photograph -- no time, no
    place, not even the coarse cell the map would give. Nor does their
    photo's link say which sighting it is (app/shared_photos.py). Their
    observer is named as the card names them.

    404 for an animal this viewer has no countable sighting of, exactly as
    they would be missing from `/dogs`.
    """
    cards = await _cards(conn, storage, observer_id, only=individual_id)
    if not cards:
        raise HTTPException(404, "no such animal")
    rows = await conn.fetch(
        f"""
        SELECT s.id, s.captured_at, s.date_precision, s.observer_id, {shown_name('o')} AS display_name,
               ST_Y(s.geog::geometry) AS lat, ST_X(s.geog::geometry) AS lng,
               (SELECT p.s3_key FROM photos p WHERE p.sighting_id = s.id
                 ORDER BY (p.id IS NOT DISTINCT FROM s.cover_photo_id) DESC, p.created_at, p.id
                 LIMIT 1) AS s3_key
        FROM sightings s
        JOIN observers o ON o.id = s.observer_id
        WHERE s.individual_id = $1 AND {countable_sighting()} AND {visible_to('$2')}
        ORDER BY s.captured_at DESC, s.id DESC
        LIMIT $3
        """,
        individual_id, observer_id, MAX_PAGE_SIGHTINGS)
    with_photo = [r for r in rows if r["s3_key"]]
    urls = dict(zip((r["id"] for r in with_photo),
                    await thumb_urls(storage, [(r["s3_key"], r["observer_id"] == observer_id) for r in with_photo])))
    mine = [r for r in rows if r["observer_id"] == observer_id]
    named = await labels_for(conn, [(r["lat"], r["lng"]) for r in mine if r["lat"] is not None])
    sightings = []
    for r in rows:
        own = r["observer_id"] == observer_id
        sightings.append({
            "id": str(r["id"]) if own else None,
            "mine": own,
            "observer": None if own else r["display_name"],
            # Yours: the moment. Anyone else's: the day, and nothing finer.
            "captured_at": r["captured_at"] if own else None,
            "day": r["captured_at"].date().isoformat(),
            "date_precision": r["date_precision"],
            "place": named.get((r["lat"], r["lng"])) if own and r["lat"] is not None else None,
            "thumb_url": urls.get(r["id"]),
        })
    moderator = await conn.fetchval(
        "SELECT trust_tier = 'moderator' AND NOT store_reviewer FROM observers WHERE id = $1", observer_id)
    return {**cards[0], "sightings": sightings, "can_remove_names": bool(moderator)}


@router.get("/dogs/{individual_id}/share-photo/{sighting_id}")
async def get_share_photo(
    individual_id: UUID,
    sighting_id: UUID,
    observer_id: UUID = Depends(require_observer),
    conn=Depends(get_conn),
    storage: S3Storage = Depends(get_storage),
):
    """The photograph for a picture someone sends to people outside the app.

    Your own photograph only: nobody else here has agreed to theirs leaving
    it (issues #92, #93). The same sighting rules as the page, so a sighting
    under review or held by screening cannot be sent on either.

    Served from here rather than as a signed store URL because the card is
    drawn on a canvas, which a picture from another origin would lock. Pixels
    only, like a post to X: re-encoding drops any metadata.
    """
    key = await conn.fetchval(
        f"""
        SELECT p.s3_key FROM sightings s
        JOIN photos p ON p.sighting_id = s.id
        WHERE s.id = $1 AND s.individual_id = $2 AND s.observer_id = $3 AND {countable_sighting()}
        ORDER BY (p.id IS NOT DISTINCT FROM s.cover_photo_id) DESC, p.created_at, p.id
        LIMIT 1
        """,
        sighting_id, individual_id, observer_id)
    if key is None:
        raise HTTPException(404, "no such photograph of yours")
    jpeg = await asyncio.to_thread(prepare_image, await storage.get(key))
    return Response(jpeg, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})


async def _cards(conn, storage: S3Storage, observer_id: UUID, *, only: UUID | None = None) -> list[dict]:
    """The dog cards this viewer may see, newest sighting first; or just the
    one animal `only`, when a page asks for it."""
    dogs = await conn.fetch(
        f"""
        SELECT
            i.id,
            i.name,
            -- Theirs for good (migration 0050), and the same for every viewer.
            i.number,
            min(s.captured_at) AS first_seen,
            max(s.captured_at) AS last_seen,
            -- The same sightings' own precision: a first seen of "summer 2023"
            -- must not be printed as a day (migration 0054).
            (array_agg(s.date_precision ORDER BY s.captured_at, s.id))[1] AS first_seen_precision,
            (array_agg(s.date_precision ORDER BY s.captured_at DESC, s.id DESC))[1] AS last_seen_precision,
            count(*) AS sighting_count,
            -- One species only when every sighting agrees; a mix or a gap is NULL.
            CASE WHEN count(DISTINCT s.species) = 1 AND count(s.species) = count(*)
                 THEN max(s.species::text) END AS species,
            count(DISTINCT s.observer_id) AS observer_count,
            bool_or(s.observer_id = $1) AS seen_by_me,
            -- Who logged it, excluding the viewer. `/map` names the observer on
            -- every sighting that is not your own, so a dog card that only ever
            -- said "4 PEOPLE" would be strictly less informative than tapping
            -- any one of that dog's pins. Same rule, same phrasing. Someone who
            -- hides their name is in `observer_count` and not in here.
            array_remove(array_agg(DISTINCT {shown_name('o')})
                         FILTER (WHERE s.observer_id <> $1), NULL) AS observers
        FROM individuals i
        JOIN sightings s ON s.individual_id = i.id
        JOIN observers o ON o.id = s.observer_id
        -- A merged individual is a duplicate that lost; its sightings already
        -- hang off the survivor, so listing it would show the same dog twice.
        WHERE i.merged_into IS NULL
          AND i.status IS DISTINCT FROM 'merged'
          AND {countable_sighting()}
          -- Built only from what this viewer may see: someone they blocked,
          -- or who blocked them, is not on the card at all (#180).
          AND {visible_to('$1')}
          AND ($3::uuid IS NULL OR i.id = $3)
        GROUP BY i.id, i.name, i.number
        ORDER BY max(s.captured_at) DESC
        LIMIT $2
        """,
        observer_id,
        MAX_DOGS,
        only,
    )
    if not dogs:
        return []

    ids = [d["id"] for d in dogs]

    # Most recent photos per dog, newest first. row_number rather than a
    # LATERAL per row: one pass over the set beats 500 correlated subqueries.
    # The card is built from the same sightings it counts (countable_sighting),
    # so nothing hidden from the count -- a deleted account's, say -- shows here.
    photo_rows = await conn.fetch(
        f"""
        SELECT individual_id, s3_key, mine FROM (
            SELECT s.individual_id, p.s3_key, s.observer_id = $3 AS mine,
                   -- p.id tiebreaks: photos of one sighting share created_at
                   -- exactly, so without it *which* photos appear on a card is
                   -- arbitrary and can change between loads.
                   row_number() OVER (PARTITION BY s.individual_id
                                      ORDER BY s.captured_at DESC,
                                               (p.id IS NOT DISTINCT FROM s.cover_photo_id) DESC, p.created_at, p.id) AS rn
            FROM sightings s
            JOIN photos p ON p.sighting_id = s.id
            -- The same photo submitted twice is shown once (app.identical).
            WHERE s.individual_id = ANY($1::uuid[]) AND {countable_sighting()} AND {visible_to('$3')}
        ) ranked
        WHERE rn <= $2
        """,
        ids,
        PHOTOS_PER_DOG,
        observer_id,
    )

    # Latest located sighting per dog, plus who logged it -- that decides
    # whether this viewer gets the real coordinate or a grid cell.
    loc_rows = await conn.fetch(
        f"""
        SELECT DISTINCT ON (s.individual_id)
               s.individual_id,
               ST_Y(s.geog::geometry) AS lat,
               ST_X(s.geog::geometry) AS lng,
               s.observer_id
        FROM sightings s
        WHERE s.individual_id = ANY($1::uuid[]) AND s.geog IS NOT NULL AND {countable_sighting()}
          AND {visible_to('$2')}
        -- s.id tiebreaks. Two sightings of one dog sharing captured_at would
        -- otherwise leave "latest" to the plan, so the card's location could
        -- change between requests for no reason the reader can see.
        ORDER BY s.individual_id, s.captured_at DESC, s.id DESC
        """,
        ids,
        observer_id,
    )

    attr_rows = await conn.fetch(
        "SELECT s.individual_id, s.attrs FROM sightings s "
        f"WHERE s.individual_id = ANY($1::uuid[]) AND s.review_status = 'valid' AND {owner_active('s')} AND {screened('s')}"
        f" AND {visible_to('$2')}",
        ids, observer_id,
    )

    urls = await thumb_urls(storage, [(r["s3_key"], r["mine"]) for r in photo_rows])
    photos: dict[UUID, list[str]] = {}
    for row, url in zip(photo_rows, urls):
        photos.setdefault(row["individual_id"], []).append(url)

    locations = {r["individual_id"]: r for r in loc_rows}
    # The last-seen place in words. Named per map cell (app/place_labels.py),
    # so it says no more about another person's sighting than its cell does.
    named = await labels_for(conn, [(r["lat"], r["lng"]) for r in loc_rows])
    similar = await _look_alikes(conn, ids, observer_id)
    company = await _company(conn, ids, observer_id)
    names = await suggested_names(conn, ids, observer_id)

    # A dog's descriptors come from many sightings that may disagree (one
    # observer says injured, a later one says healthy). Take the most frequent
    # non-empty answer per key; ties break toward the value seen first.
    counts: dict[UUID, dict[str, dict[str, int]]] = {}
    for row in attr_rows:
        raw = row["attrs"]
        attrs = json.loads(raw) if isinstance(raw, str) else (raw or {})
        per_dog = counts.setdefault(row["individual_id"], {})
        for key in _TAG_KEYS:
            v = attrs.get(key)
            if v and v not in ("unsure", "none"):
                per_dog.setdefault(key, {})
                per_dog[key][v] = per_dog[key].get(v, 0) + 1

    out = []
    for d in dogs:
        loc = locations.get(d["id"])
        # Exact only when the sighting shown is the viewer's own -- the rule
        # `/map` applies per sighting. These two endpoints must coarsen
        # together: a dog card is exactly the artefact -- one animal, its last
        # known place -- that issue #5 exists to protect, so a precise card
        # beside a coarse map protects nothing.
        #
        # Not `seen_by_me`. Having photographed a dog once is not standing to
        # see where someone else saw it last; and since anyone may confirm a
        # proposed match, a look-alike photo and one tap would earn it.
        where = (
            resolve_precision(
                loc["lat"], loc["lng"],
                viewer_contributed=loc["observer_id"] == observer_id,
                cell_m=settings.map_coarsen_cell_m,
            )
            if loc is not None
            else None
        )
        lat = where.lat if where else None
        lng = where.lng if where else None
        out.append(
            {
                "id": str(d["id"]),
                "name": d["name"],
                "number": d["number"],
                "first_seen": d["first_seen"].date().isoformat(),
                "last_seen": d["last_seen"].date().isoformat(),
                "first_seen_precision": d["first_seen_precision"],
                "last_seen_precision": d["last_seen_precision"],
                "species": d["species"],
                "sighting_count": d["sighting_count"],
                "observer_count": d["observer_count"],
                "seen_by_me": d["seen_by_me"],
                # Names, not just a count -- see the query. Display names are
                # typed by observers at /join, so they are user-supplied and get
                # escaped on the way out; React does that by construction.
                "observers": list(d["observers"] or []),
                "photos": photos.get(d["id"], []),
                "lat": lat,
                "lng": lng,
                "precision": where.precision if where else "none",
                "place": named.get((loc["lat"], loc["lng"])) if loc is not None else None,
                "cell_m": where.cell_m if where else None,
                "tags": [
                    max(vals.items(), key=lambda kv: kv[1])[0]
                    for key in _TAG_KEYS
                    if (vals := counts.get(d["id"], {}).get(key))
                ],
                "looks_like": similar.get(d["id"], []),
                # Other animals photographed in the same frame as this one,
                # most often first. A fact about uploads, unlike `looks_like`.
                "company": company.get(d["id"], []),
                # Suggestions, oldest first. None of them is the animal's name.
                "suggested_names": names.get(d["id"], []),
            }
        )
    return out
