"""Sightings nobody has matched to an animal yet, for the "My street" view.

That view shows each identified animal once, from `/dogs`. This is the rest: a
sighting with no individual is one observation of some animal, possibly one
already on the list, and no score can say which (see `_look_alikes` in
routes/dogs.py). So they are listed apart and never counted as animals.

WHAT IT SAYS ABOUT SOMEONE ELSE'S SIGHTING
------------------------------------------
Less than `/map` does: the same grid cell, by the same rule
(`app/precision.py`), with the day and no time. No id either, as on an
animal's own page, and not in the photo's link (app/shared_photos.py).

Everything visible comes back, and the client keeps what is near. That is so
the request never has to say where the person is standing. If the corpus
outgrows it, take an area snapped to the grid, filtered on cells as `/map`'s
`bbox` is, never an exact position.
"""
from uuid import UUID

from fastapi import APIRouter, Depends

from app.aggregates import countable_sighting, visible_to
from app.auth.deps import require_observer
from app.config import settings
from app.deps import get_conn, get_storage
from app.name_privacy import shown_name
from app.shared_photos import thumb_urls
from app.place_labels import labels_for
from app.precision import resolve_precision
from app.storage.s3 import S3Storage

router = APIRouter()

MAX_UNMATCHED = 2000


@router.get("/unmatched")
async def get_unmatched(
    observer_id: UUID = Depends(require_observer),
    conn=Depends(get_conn),
    storage: S3Storage = Depends(get_storage),
):
    rows = await conn.fetch(
        f"""
        SELECT s.captured_at, s.date_precision, s.species, s.observer_id, {shown_name('o')} AS display_name,
               ST_Y(s.geog::geometry) AS lat, ST_X(s.geog::geometry) AS lng,
               (SELECT p.s3_key FROM photos p WHERE p.sighting_id = s.id
                 ORDER BY (p.id IS NOT DISTINCT FROM s.cover_photo_id) DESC, p.created_at, p.id
                 LIMIT 1) AS s3_key
        FROM sightings s
        JOIN observers o ON o.id = s.observer_id
        WHERE s.individual_id IS NULL AND s.geog IS NOT NULL
          AND {countable_sighting()} AND {visible_to('$1')}
        ORDER BY s.captured_at DESC, s.id DESC
        LIMIT $2
        """,
        observer_id, MAX_UNMATCHED)
    urls = iter(await thumb_urls(storage, [(r["s3_key"], r["observer_id"] == observer_id)
                                           for r in rows if r["s3_key"]]))
    named = await labels_for(conn, [(r["lat"], r["lng"]) for r in rows])
    out = []
    for r in rows:
        mine = r["observer_id"] == observer_id
        where = resolve_precision(r["lat"], r["lng"], viewer_contributed=mine,
                                  cell_m=settings.map_coarsen_cell_m)
        out.append({
            "mine": mine,
            "observer": None if mine else r["display_name"],
            "day": r["captured_at"].date().isoformat(),
            "date_precision": r["date_precision"],
            "species": r["species"],
            "thumb_url": next(urls) if r["s3_key"] else None,
            "lat": where.lat,
            "lng": where.lng,
            "precision": where.precision,
            "cell_m": where.cell_m,
            "place": named.get((r["lat"], r["lng"])),
        })
    return {"sightings": out}
