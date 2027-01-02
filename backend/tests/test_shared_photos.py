"""What every view may say about someone else's sighting: the day, and nothing
that gives the time of it by another route."""
import re
from urllib.parse import urlsplit
from uuid import UUID

import pytest

from app import shared_photos
from app.ids import uuid7
from app.opaque_ids import either, seal, unseal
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
    proposal = uuid7()
    async with (await _pool(client)).acquire() as c:
        await c.execute("INSERT INTO match_proposals (id, sighting_id, candidate_sighting_id, score, method) "
                        "VALUES ($1, $2::uuid, $3::uuid, 0.6, 'test')", proposal, mine, loose)
        await c.execute("UPDATE sightings SET identified_at=now() WHERE id=$1::uuid", mine)
        secrets = [str(r["id"]) for r in await c.fetch(
            "SELECT p.id FROM photos p WHERE p.sighting_id = ANY($1::uuid[])", [theirs, loose])]
        secrets += [str(r["capture_id"]) for r in await c.fetch(
            "SELECT capture_id FROM sightings WHERE id = ANY($1::uuid[])", [theirs, loose])]
    return dog, mine, [theirs, loose, str(proposal), *secrets]


@pytest.mark.asyncio
async def test_no_view_that_gives_only_the_day_gives_away_the_sighting(authed_client):
    client, me = authed_client
    dog, mine, secrets = await _world(client, me)
    for path in ("/dogs", f"/dogs/{dog}", "/unmatched", "/recognised", "/map", "/proposals"):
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


@pytest.mark.asyncio
async def test_the_map_gives_the_day_and_keeps_the_time_to_yourself(authed_client):
    client, me = authed_client
    _, mine, _ = await _world(client, me)
    pins = (await client.get("/map")).json()["sightings"]
    own = next(p for p in pins if p["mine"])
    assert own["id"] == mine and own["captured_at"].startswith("2026-07-20T09:00") and own["day"] is None
    others = [p for p in pins if not p["mine"]]
    assert len(others) == 2
    for p in others:
        assert p["day"] == "2026-07-18"
        # A moment, for installed apps, that stands for the day.
        assert p["captured_at"] == "2026-07-18T00:00:00+05:30"
        assert p["date_precision"] == "day"
    assert own["date_precision"] == "exact"
    async with (await _pool(client)).acquire() as c:
        await c.execute("UPDATE sightings SET date_precision='season' WHERE observer_id <> $1", me)
    pins = (await client.get("/map")).json()["sightings"]
    assert {p["date_precision"] for p in pins if not p["mine"]} == {"season"}, "a rough date stays rough"


@pytest.mark.asyncio
async def test_same_day_pins_are_not_in_the_order_they_were_uploaded(authed_client):
    client, me = authed_client
    client.cookies.set("session", issue_session(await _second_observer(client, "Priya")))
    for hour in range(6):
        await _post(client, when=f"2026-07-18T{hour:02}:12:00Z")
    client.cookies.set("session", issue_session(me))
    ids = [p["id"] for p in (await client.get("/map")).json()["sightings"]]
    assert len(ids) == 6 and ids == sorted(ids, reverse=True), "ordered by the id sent, which says nothing"


@pytest.mark.asyncio
async def test_a_map_photo_link_is_not_the_one_on_the_animals_page(authed_client):
    """The map gives an area and the animal's page does not, so an equal link
    would say which pin is which animal."""
    client, me = authed_client
    dog, _, _ = await _world(client, me)
    links = {path: set(re.findall(r"/shared-photo/[\w-]+", (await client.get(path)).text))
             for path in ("/map", "/proposals", f"/dogs/{dog}", "/unmatched")}
    assert all(links.values())
    assert not links["/map"] & (links[f"/dogs/{dog}"] | links["/unmatched"])
    assert not links["/proposals"] & (links[f"/dogs/{dog}"] | links["/unmatched"])


@pytest.mark.asyncio
async def test_a_match_card_opens_the_whole_photo_and_its_ids_still_work(authed_client):
    client, me = authed_client
    await _world(client, me)
    (card,) = (await client.get("/proposals")).json()["proposals"]
    assert card["a"]["mine"] and not card["b"]["mine"]
    full, thumb = [await client.get(urlsplit(card["b"][k]).path) for k in ("photo_url", "thumb_url")]
    assert full.status_code == thumb.status_code == 200 and full.content != thumb.content
    r = await client.post(f"/proposal/{card['id']}", data={"verdict": "different"})
    assert r.status_code == 200, r.text
    assert (await client.get("/proposals")).json()["proposals"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("sealed", [True, False])
async def test_report_and_block_take_the_id_on_the_pin_and_a_plain_one(authed_client, sealed):
    client, me = authed_client
    _, _, (theirs, loose, *_) = await _world(client, me)
    pins = {p["id"] for p in (await client.get("/map")).json()["sightings"]}
    given = {real: str(seal(UUID(real))) for real in (theirs, loose)}
    assert set(given.values()) < pins
    report, block = (given[s] if sealed else s for s in (theirs, loose))
    assert (await client.post(f"/sighting/{report}/report", data={"reason": "other"})).status_code == 200
    assert (await client.post(f"/sighting/{block}/block")).status_code == 201
    async with (await _pool(client)).acquire() as c:
        assert str(await c.fetchval("SELECT sighting_id FROM sighting_reports")) == theirs
        assert str(await c.fetchval("SELECT via_sighting_id FROM observer_blocks")) == loose
    assert all(p["mine"] for p in (await client.get("/map")).json()["sightings"])


def test_a_sealed_id_keeps_no_trace_of_when_it_was_made():
    a, b = uuid7(), uuid7()     # made together, so they start the same
    assert a.bytes[:4] == b.bytes[:4] and seal(a).bytes[:4] != seal(b).bytes[:4]
    assert seal(a) == seal(a) and unseal(seal(a)) == a and a in either(seal(a)) and a in either(a)
