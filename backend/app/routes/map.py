"""The cohort-wide map: every signed-in observer's sightings, as pins.

Deliberately not a scope flag on `/dex`. `/dex` means "my dex" -- its
`WHERE observer_id = $1` is the ownership semantics that `resolve_sighting` and
the standing model in issue #5 both read, and overloading it would blur that.
The payload differs too: the grid wants full-resolution originals, a map wants
thumbnails and nothing else.

**Visibility.** The whole authenticated cohort, but not at the same precision.
Your own sightings come back exactly; everyone else's collapse to a grid cell
and to the day they were seen, as on an animal's page.

It used to be full precision for everybody, justified by the cohort being
passcode- and allowlist-gated. That justification does not hold: the passcode is
shared, typed into a form, and mints an anonymous observer on the spot, so
"vetted tester" is a description of how we hope it is used rather than anything
the system checks. Anyone holding the passcode could read the exact position of
every dog in the database -- which is the specific thing this project's own
threat model is about.

`app/precision.py` holds the rule and why it is a fixed cell rather than
jitter. `/dogs` applies the identical rule; the two must move together.

One request serves both sides of the Mine/Everyone toggle: each sighting
carries `mine`, so flipping the toggle filters what the client already has.
At pilot scale that is strictly better than two endpoints; if the corpus
outgrows one response, `bbox` is already the seam to page on.
"""

import json
from datetime import date, datetime, time, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from app.aggregates import countable_sighting, visible_to
from app.auth.deps import require_observer
from app.config import settings
from app.deps import get_conn, get_storage
from app.name_privacy import SOMEONE, shown_name
from app.opaque_ids import seal
from app.precision import Located, cell_cover, resolve_precision
from app.shared_photos import thumb_urls
from app.storage.s3 import S3Storage

router = APIRouter()

# High enough to be irrelevant at pilot scale, low enough that a runaway client
# cannot ask the box to presign a URL for every photo it has ever stored.
MAX_LIMIT = 5000
DEFAULT_LIMIT = 2000

INDIA = timezone(timedelta(hours=5, minutes=30))


def _start_of(day: date) -> datetime:
    """The moment sent for someone else's sighting: the start of its day.

    The web app shows `day`. Installed apps from before that read a moment and
    always print its time, so they need one; midnight reads as "no time given"
    where a plausible hour would read as true."""
    return datetime.combine(day, time(), INDIA)


def _parse_bbox(bbox: str | None) -> tuple[float, float, float, float] | None:
    """"west,south,east,north" in degrees, or None for no filter.

    Rejected rather than ignored when malformed: silently dropping an
    unparseable viewport turns a bounded query into a full scan, which is the
    kind of thing that looks fine until the corpus is large.
    """
    if bbox is None:
        return None
    parts = bbox.split(",")
    if len(parts) != 4:
        raise HTTPException(status_code=422, detail="bbox must be west,south,east,north")
    try:
        west, south, east, north = (float(p) for p in parts)
    except ValueError:
        raise HTTPException(status_code=422, detail="bbox values must be numbers")
    if not (west < east and south < north):
        raise HTTPException(status_code=422, detail="bbox must have west<east and south<north")
    if not (-180 <= west <= 180 and -180 <= east <= 180):
        raise HTTPException(status_code=422, detail="bbox longitudes out of range")
    if not (-90 <= south <= 90 and -90 <= north <= 90):
        raise HTTPException(status_code=422, detail="bbox latitudes out of range")
    return west, south, east, north


def _inside(where: Located | None, envelope: tuple[float, float, float, float]) -> bool:
    """Whether the coordinate a row is returned at lies in the requested area.

    Inclusive on every edge, as `ST_Intersects` was."""
    if where is None:
        return False
    west, south, east, north = envelope
    return west <= where.lng <= east and south <= where.lat <= north


@router.get("/map")
async def get_map(
    bbox: str | None = Query(None, description="west,south,east,north in degrees"),
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    observer_id: UUID = Depends(require_observer),
    conn=Depends(get_conn),
    storage: S3Storage = Depends(get_storage),
):
    envelope = _parse_bbox(bbox)

    # DISTINCT ON collapses a multi-photo sighting to one row here rather than
    # in Python. A clip yields up to twelve frames under one sighting and the
    # map needs exactly one thumbnail, so joining every photo would multiply
    # every pin and then throw the extras away.
    sql = f"""
        SELECT DISTINCT ON (s.id)
            s.id,
            s.captured_at,
            s.date_precision,
            ST_Y(s.geog::geometry) AS lat,
            ST_X(s.geog::geometry) AS lng,
            s.geo_accuracy_m,
            s.attrs,
            s.processing_state,
            s.species,
            s.observer_id,
            {shown_name('o')} AS observer,
            p.s3_key
        FROM sightings s
        JOIN observers o ON o.id = s.observer_id
        LEFT JOIN photos p ON p.sighting_id = s.id
        WHERE s.geog IS NOT NULL
          -- `= 'valid'`, not `<> 'rejected'`. `pending` means someone reported
          -- this and no human has looked yet; the whole point of that state is
          -- that it is off the map while it waits. Defined once, in
          -- app/aggregates.py, so the three read surfaces cannot drift.
          AND {countable_sighting()}
          -- Nobody this viewer blocked, or who blocked them (#180).
          AND {visible_to('$1')}
    """
    args: list = [observer_id]
    if envelope is not None:
        # A prefilter only, over a box one cell wider on every side. The real
        # area test is on the coordinate each row is *returned* at, below: for
        # someone else's sighting that is its cell centre, so whether it comes
        # back for an area depends on its cell alone. Filtering here on the
        # exact point, as this used to, let a small enough area locate a
        # sighting far more finely than the cell it is shown as.
        #
        # Planar (`::geometry`), not geography. A geography envelope's edges are
        # great circles that sag off the lines of latitude, so membership near
        # an edge would hinge on the exact point again -- and a client viewport
        # is a lat/lng rectangle anyway.
        sql += (
            " AND ST_Intersects(s.geog::geometry,"
            " ST_MakeEnvelope($2, $3, $4, $5, 4326))"
        )
        args += list(cell_cover(*envelope, settings.map_coarsen_cell_m))

    # The DISTINCT ON key leads the sort, as Postgres requires; the ordering
    # that actually matters (newest first) is applied to the collapsed set
    # below, since DISTINCT ON dictates this one.
    #
    # p.id breaks the tie, and it is not decorative. Every photo of a sighting
    # is inserted in one transaction and Postgres holds now() constant across
    # it, so they all carry an identical created_at -- measured at 22 of 22
    # multi-photo sightings. With created_at alone the winner is left to the
    # plan, so the pin for a video sighting can show a different frame on each
    # load. p.id is uuid7, so it tiebreaks by real insertion order.
    sql += """
        ORDER BY s.id, (p.id IS NOT DISTINCT FROM s.cover_photo_id) DESC, p.created_at ASC, p.id ASC
    """
    # With an area, `limit` is applied after the area test, never in SQL: rows
    # the wider prefilter admitted only because of where they sit inside a cell
    # would otherwise take slots, and which rows survived the cut would depend
    # on exact positions after all.
    if envelope is None:
        sql += f" LIMIT ${len(args) + 1}"
        args.append(limit)

    located = []
    for row in await conn.fetch(sql, *args):
        mine = row["observer_id"] == observer_id
        # Full precision only for animals this viewer photographed. Everyone
        # else's collapse to a grid cell -- see app/precision.py, and note that
        # `/dogs` has to coarsen on the same rule at the same time, because a
        # precise dog card beside a coarse map protects nothing.
        where = resolve_precision(
            row["lat"], row["lng"],
            viewer_contributed=mine,
            cell_m=settings.map_coarsen_cell_m,
        )
        if envelope is not None and not _inside(where, envelope):
            continue
        located.append((row, mine, where))
        if len(located) == limit:
            break

    # Presigned in one batch rather than per row. Signing is a local HMAC, but
    # opening an aioboto3 client per call is not: 2.86 ms each that way against
    # 0.20 ms sharing one. At this endpoint's default limit that is the
    # difference between ~5.7 s and ~0.4 s of CPU per request.
    #
    # Thumbnails only. A full-resolution WebP per pin is the difference between
    # a map that loads on Indian mobile data and one that does not -- and the
    # original is one tap away via /dex anyway.
    #
    # Other people's go through app/shared_photos.py: a direct link spells out
    # the sighting's id and comes back with the time it was stored.
    keyed = [(i, row["s3_key"], mine) for i, (row, mine, _) in enumerate(located) if row["s3_key"] is not None]
    urls = await thumb_urls(storage, [(key, mine) for _, key, mine in keyed], view="map")
    thumb_by_row = {i: url for (i, _, _), url in zip(keyed, urls)}

    sightings = []
    for i, (row, mine, where) in enumerate(located):
        raw_attrs = row["attrs"]
        attrs = json.loads(raw_attrs) if isinstance(raw_attrs, str) else (raw_attrs or {})
        thumb_url = thumb_by_row.get(i)
        day = row["captured_at"].date()
        sightings.append(
            {
                "id": str(row["id"] if mine else seal(row["id"])),
                "captured_at": row["captured_at"] if mine else _start_of(day),
                # Set when the day is all there is to show.
                "day": None if mine else day.isoformat(),
                # Never "exact" beside a start-of-day moment: a client that knows
                # precisions then shows the day without reading `day`.
                "date_precision": "day" if not mine and row["date_precision"] == "exact"
                else row["date_precision"],
                "lat": where.lat if where else None,
                "lng": where.lng if where else None,
                # Withheld along with the coordinate. A 6 m accuracy beside a
                # kilometre-wide cell is a contradiction, and the honest of the
                # two is the cell.
                "geo_accuracy_m": row["geo_accuracy_m"] if mine else None,
                # So the client can draw an area rather than a pin. A pin at the
                # cell centre asserts the one point in the cell the dog is not.
                "precision": where.precision if where else "none",
                "cell_m": where.cell_m if where else None,
                "attrs": attrs,
                "processing_state": row["processing_state"],
                "species": row["species"],
                # Never empty: see SOMEONE.
                "observer": row["observer"] or SOMEONE,
                "mine": mine,
                "photos": [{"thumb_url": thumb_url}] if thumb_url else [],
            }
        )

    # On what is sent, never the real time: the order would give it back. The
    # id settles a tie, or same-day pins would keep the order they were
    # uploaded in.
    sightings.sort(key=lambda s: (s["captured_at"], s["id"]), reverse=True)
    return {"sightings": sightings}
