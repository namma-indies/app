"""Other people's photo links must not say which sighting they belong to."""
import re
from urllib.parse import urlsplit

import pytest

from app import shared_photos
from app.security import issue_session
from tests.test_dogs_route import _make_individual, _pool, _post, _second_observer


async def _world(client, me):
    """One dog seen by me and by Priya, and a loose sighting of Priya's."""
    priya = await _second_observer(client, "Priya")
    client.cookies.set("session", issue_session(priya))
    theirs = await _post(client, when="2026-07-18T04:12:00Z")
    loose = await _post(client, when="2026-07-18T05:12:00Z")
    client.cookies.set("session", issue_session(me))
    mine = await _post(client, when="2026-07-20T09:00:00Z")
    dog = await _make_individual(client, [theirs, mine])
    async with (await _pool(client)).acquire() as c:
        await c.execute("UPDATE sightings SET identified_at=now() WHERE id=$1::uuid", mine)
        secrets = [str(r["id"]) for r in await c.fetch(
            "SELECT p.id FROM photos p WHERE p.sighting_id = ANY($1::uuid[])", [theirs, loose])]
        secrets += [str(r["capture_id"]) for r in await c.fetch(
            "SELECT capture_id FROM sightings WHERE id = ANY($1::uuid[])", [theirs, loose])]
    return dog, mine, [theirs, loose, *secrets]


@pytest.mark.asyncio
async def test_no_view_that_gives_only_the_day_gives_away_the_sighting(authed_client):
    client, me = authed_client
    dog, mine, secrets = await _world(client, me)
    for path in ("/dogs", f"/dogs/{dog}", "/unmatched", "/recognised"):
        r = await client.get(path)
        assert r.status_code == 200 and "/shared-photo/" in r.text, path
        for secret in secrets:
            assert secret not in r.text, f"{path} names the sighting, photo or upload"
        assert "04:12" not in r.text and "05:12" not in r.text, f"{path} gives the time"
    page = (await client.get(f"/dogs/{dog}")).json()
    own = next(s for s in page["sightings"] if s["mine"])
    assert mine in own["thumb_url"], "your own photo keeps its direct link"


@pytest.mark.asyncio
async def test_the_link_opens_without_a_session_and_carries_no_date(authed_client):
    client, me = authed_client
    await _world(client, me)
    url = (await client.get("/unmatched")).json()["sightings"][0]["thumb_url"]
    assert re.match(r"https?://", url), "the phone apps need a whole address"
    client.cookies.clear()
    r = await client.get(urlsplit(url).path)
    assert r.status_code == 200 and r.headers["content-type"] == "image/webp"
    assert r.content[8:12] == b"WEBP"
    assert "last-modified" not in r.headers and "etag" not in r.headers


@pytest.mark.asyncio
async def test_altered_expired_and_deleted_links_are_not_found(authed_client):
    client, _ = authed_client
    good = urlsplit(shared_photos.link("sightings/x/gone.webp")).path
    old = urlsplit(shared_photos.link("sightings/x/gone.webp", now=1_000_000)).path
    for path in (good, old, good[:-2] + "AA", "/shared-photo/x", "/shared-photo/!!", "/shared-photo/é"):
        assert (await client.get(path)).status_code == 404, path


def test_a_link_is_the_same_all_hour_and_lasts_at_least_one():
    a, b = (shared_photos.link("sightings/x/p.webp", now=t) for t in (7200, 10799))
    assert a == b != shared_photos.link("sightings/x/p.webp", now=10800)
