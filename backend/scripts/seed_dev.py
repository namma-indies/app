"""Fill a local database with made-up dogs, people and sightings.

For development only, where there is no access to real data and should not be:
real sightings carry people's photos and dogs' locations. Everything here is
invented except the pictures, which are the four already published in
tests/fixtures/dogs, varied by crop, mirror and tint so the screens look lived in.

It refuses to touch any database or photo store that is not on this machine,
and does nothing if the database already has people in it.

    scripts/dev-stack.sh up        (from the repo root) runs this for you

--login prints a one-time link that signs a browser in as the made-up moderator.
--adopt hands that person's sightings to whoever last joined with the passcode,
        for the iOS app, which cannot open a sign-in link in the simulator.
"""

import asyncio
import io
import json
import math
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

import asyncpg
import numpy as np
from PIL import Image, ImageEnhance, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.auth.logintoken import issue as issue_login_token  # noqa: E402
from app.config import settings  # noqa: E402
from app.deps import get_storage  # noqa: E402
from app.embed import EMBED_DIM, MODEL_NAME  # noqa: E402
from app.ids import uuid7  # noqa: E402
from app.photos import process_photo, thumb_key  # noqa: E402
from app.place_labels import cell_of  # noqa: E402
from app.reid_recipe import ACTIVE_RECIPE  # noqa: E402

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "dogs"
LOCAL = {"localhost", "127.0.0.1", "::1"}

ME = "Asha"
NEIGHBOURS = ["Ravi", "Meena", "Imran"]
# Names for places, not records of dogs: the points are scattered at random.
PLACES = [("Cubbon Park", 12.9763, 77.5929), ("Ulsoor", 12.9817, 77.6190),
          ("Indiranagar", 12.9719, 77.6412), ("Jayanagar", 12.9299, 77.5826)]
# name, photos to draw from, place, how many times seen
DOGS = [("Kaju", ["lemon_0", "lemon_1"], 0, 5), ("Mudde", ["brindle_0"], 0, 4),
        ("Biscuit", ["tricolour_0"], 1, 4), ("Chai", ["lemon_1"], 2, 3),
        (None, ["brindle_0"], 2, 5), ("Raja", ["tricolour_0"], 3, 2)]


def require_local(*urls: str) -> None:
    for url in urls:
        if urlsplit(url).hostname not in LOCAL:
            raise SystemExit("seed_dev only works on a database and photo store on this machine")


def picture(name: str, rng: random.Random) -> bytes:
    img = ImageOps.exif_transpose(Image.open(FIXTURES / f"{name}.jpg")).convert("RGB")
    w, h = img.size
    zoom = rng.uniform(0.78, 1.0)
    cw, ch = int(w * zoom), int(h * zoom)
    x, y = rng.randint(0, w - cw), rng.randint(0, h - ch)
    img = img.crop((x, y, x + cw, y + ch))
    if rng.random() < 0.5:
        img = ImageOps.mirror(img)
    img = ImageEnhance.Brightness(img).enhance(rng.uniform(0.75, 1.15))
    img = ImageEnhance.Color(img).enhance(rng.uniform(0.6, 1.2))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=92)
    return out.getvalue()


def unit(v: np.ndarray) -> np.ndarray:
    return v / np.linalg.norm(v)


def vector_text(v: np.ndarray) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in v) + "]"


async def seed(conn, storage) -> int:
    rng = random.Random(7)
    vec_rng = np.random.default_rng(7)
    now = datetime.now(timezone.utc)

    people = {}
    for name in [ME, *NEIGHBOURS]:
        people[name] = uuid7()
        await conn.execute(
            "INSERT INTO observers (id, display_name, created_via, trust_tier, note_language) "
            "VALUES ($1, $2, 'dev_seed', $3, 'en')",
            people[name], name, "moderator" if name == ME else None)

    for label, lat, lng in PLACES:
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                await conn.execute(
                    "INSERT INTO place_labels (cell_m, lat, lng, label, looked_up_at) "
                    "VALUES ($1, $2, $3, $4, now()) ON CONFLICT DO NOTHING",
                    *cell_of(lat + dy * 0.009, lng + dx * 0.009), f"{label}, Bengaluru")

    count = 0

    async def sighting(who, photo, place, days_ago, vec, individual=None, attrs=None):
        nonlocal count
        count += 1
        sid, pid = uuid7(), uuid7()
        _, lat, lng = PLACES[place]
        angle, dist = rng.uniform(0, 2 * math.pi), rng.uniform(20, 350) / 111_320
        shot = process_photo(picture(photo, rng))
        key = f"sightings/{sid}/{pid}.webp"
        await storage.put(key, shot.original, shot.content_type)
        await storage.put(thumb_key(key), shot.thumbnail, shot.content_type)
        await conn.execute(
            """INSERT INTO sightings (id, observer_id, captured_at, reported_at, geog, geo_source,
                   geo_accuracy_m, individual_id, match_status, phash, attrs, species,
                   animal_confidence, processing_state, vec_miew, vec_miew_model, vec_miew_recipe)
               VALUES ($1, $2, $3, $3, ST_SetSRID(ST_MakePoint($4, $5), 4326)::geography, 'device_gps',
                   $6, $7, $8, $9, $10::jsonb, 'dog', 0.95, 'ready', $11::vector, $12, $13)""",
            sid, people[who], now - timedelta(days=days_ago, minutes=rng.randint(0, 600)),
            lng + dist * math.sin(angle), lat + dist * math.cos(angle), rng.uniform(4, 25),
            individual, "confirmed" if individual else "unmatched", shot.phash,
            json.dumps(attrs or {}), vector_text(vec), MODEL_NAME, ACTIVE_RECIPE)
        await conn.execute(
            "INSERT INTO photos (id, sighting_id, s3_key, width, height, phash, content_sha256) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7)",
            pid, sid, key, shot.width, shot.height, shot.phash, shot.content_sha256)
        await conn.execute(
            "INSERT INTO embeddings (id, photo_id, model, dim, vec_miew, recipe) "
            "VALUES ($1, $2, $3, $4, $5::vector, $6)",
            uuid7(), pid, MODEL_NAME, EMBED_DIM, vector_text(vec), ACTIVE_RECIPE)
        return sid

    def near(base: np.ndarray, noise: float) -> np.ndarray:
        return unit(base + noise * unit(vec_rng.standard_normal(EMBED_DIM)))

    names = [ME, *NEIGHBOURS]
    for i, (name, photos, place, seen) in enumerate(DOGS):
        dog, base = uuid7(), unit(vec_rng.standard_normal(EMBED_DIM))
        await conn.execute(
            "INSERT INTO individuals (id, name, named_by, named_at, created_by, created_by_observer, "
            "created_via, status) VALUES ($1, $2, $3, $4, 'feeder', $5, 'match_confirmation', 'active')",
            dog, name, people[ME] if name else None, now - timedelta(days=30) if name else None, people[ME])
        first = None
        for n in range(seen):
            sid = await sighting(names[(i + n) % 4], photos[n % len(photos)], place, 2 + n * 9 + i,
                                 near(base, 0.8), dog, {"sex": rng.choice(["male", "female"])} if n == 0 else None)
            first = first or sid
            await conn.execute(
                "INSERT INTO confirmations (id, sighting_id, individual_id, observer_id, verdict) "
                "VALUES ($1, $2, $3, $4, 'same')", uuid7(), sid, dog, people[ME])
        await conn.execute(
            "UPDATE individuals SET (first_seen_at, last_seen_at) = "
            "(SELECT min(captured_at), max(captured_at) FROM sightings WHERE individual_id = $1) WHERE id = $1", dog)
        if name is None:
            for who, said in ((ME, "Kalu"), (names[(i + 1) % 4], "Kalu"), (names[i % 4], "Blackie")):
                await conn.execute(
                    "INSERT INTO individual_names (id, individual_id, name, proposed_by) VALUES ($1, $2, $3, $4)",
                    uuid7(), dog, said, people[who])
        # A fresh sighting that looks like this dog, waiting for "same dog?".
        if i < 3:
            asked = await sighting(names[i], photos[-1], place, i, near(base, 1.0))
            await conn.execute("UPDATE sightings SET match_status = 'proposed' WHERE id = $1", asked)
            await conn.execute(
                "INSERT INTO match_proposals (id, sighting_id, candidate_individual_id, candidate_sighting_id, "
                "score, method) VALUES ($1, $2, $3, $4, $5, $6)",
                uuid7(), asked, dog, first, 0.62 - i * 0.07, MODEL_NAME)

    for n, photo in enumerate(["lemon_0", "tricolour_0", "brindle_0", "lemon_1"]):
        last = await sighting(names[n % 4], photo, n, 1 + n, unit(vec_rng.standard_normal(EMBED_DIM)))
    # One reported sighting, so the moderation queue has something in it.
    await conn.execute(
        "INSERT INTO sighting_reports (sighting_id, reporter_id, reason, note) VALUES ($1, $2, 'wrong_place', $3)",
        last, people[NEIGHBOURS[0]], "Made-up report for development.")
    return count


async def adopt(conn) -> str:
    seeded = await conn.fetchval(
        "SELECT id FROM observers WHERE created_via = 'dev_seed' AND trust_tier = 'moderator'")
    joined = await conn.fetchrow(
        "SELECT id, display_name FROM observers WHERE created_via = 'passcode' ORDER BY created_at DESC LIMIT 1")
    if seeded is None or joined is None:
        raise SystemExit("need the made-up data and one person who joined with the passcode")
    async with conn.transaction():
        for table in ("sightings", "captures", "confirmations"):
            await conn.execute(f"UPDATE {table} SET observer_id = $1 WHERE observer_id = $2", joined["id"], seeded)
        await conn.execute("UPDATE observers SET trust_tier = 'moderator' WHERE id = $1", joined["id"])
    return joined["display_name"]


async def main() -> None:
    require_local(settings.database_url, settings.s3_endpoint)
    conn = await asyncpg.connect(settings.database_url)
    try:
        if "--login" in sys.argv:
            me = await conn.fetchval("SELECT id FROM observers WHERE created_via = 'dev_seed' AND display_name = $1", ME)
            print(f"{settings.public_base_url}/auth/email/consume?token={await issue_login_token(conn, me)}")
        elif "--adopt" in sys.argv:
            print(f"{await adopt(conn)} now has the made-up sightings and is a moderator")
        elif await conn.fetchval("SELECT EXISTS (SELECT 1 FROM observers)"):
            print("already seeded")
        else:
            storage = get_storage()
            await storage.ensure_bucket()
            async with conn.transaction():
                count = await seed(conn, storage)
            print(f"seeded {count} made-up sightings, {len(DOGS)} known dogs")
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
