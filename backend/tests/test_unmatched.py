"""Sightings with no individual: what My street shows beside the known dogs."""
import pytest

from app.ids import uuid7
from app.security import issue_session
from tests.test_dogs_route import MINE, _make_individual, _pool, _post, _second_observer
from tests.real_ids import real_ids


async def _get(client):
    r = await client.get("/unmatched")
    assert r.status_code == 200
    return r.json()["sightings"]


@pytest.mark.asyncio
async def test_requires_auth(app_client):
    assert (await app_client.get("/unmatched")).status_code == 401


@pytest.mark.asyncio
async def test_a_sighting_is_here_or_on_a_dog_never_both(authed_client):
    client, _ = authed_client
    known = await _post(client, when="2026-07-19T09:00:00Z")
    await _post(client, when="2026-07-21T09:00:00Z")
    await _make_individual(client, [known])

    assert [s["day"] for s in await _get(client)] == ["2026-07-21"]
    assert [d["last_seen"] for d in (await client.get("/dogs")).json()["dogs"]] == ["2026-07-19"]


@pytest.mark.asyncio
async def test_yours_is_exact(authed_client):
    client, _ = authed_client
    await _post(client)
    [s] = await _get(client)
    assert (s["lat"], s["lng"], s["precision"], s["cell_m"]) == (*MINE, "exact", None)
    assert s["mine"] is True and s["observer"] is None and s["thumb_url"]


@pytest.mark.asyncio
async def test_someone_elses_says_no_more_than_the_map(authed_client):
    """Its cell and its day: two points in one cell come back identical, the
    place is the one /map gives, and there is no time and no id."""
    client, me = authed_client
    priya = await _second_observer(client, "Priya")
    client.cookies.set("session", issue_session(priya))
    await _post(client, lat=12.9660, lng=77.5940, when="2026-07-19T04:12:00Z")
    await _post(client, lat=12.9690, lng=77.5960, when="2026-07-19T15:40:00Z")
    client.cookies.set("session", issue_session(me))

    a, b = await _get(client)
    pins = real_ids((await client.get("/map")).json())["sightings"]
    assert {(p["lat"], p["lng"]) for p in pins} == {(a["lat"], a["lng"])} == {(b["lat"], b["lng"])}
    assert (a["lat"], a["lng"]) not in {(12.9660, 77.5940), (12.9690, 77.5960)}
    assert a["precision"] == "area" and a["cell_m"] == 1000.0
    assert set(a) == {"mine", "observer", "day", "date_precision", "species", "thumb_url", "lat", "lng",
                      "precision", "cell_m", "place"}
    assert a["observer"] == "Priya" and a["day"] == "2026-07-19"


@pytest.mark.asyncio
async def test_hidden_blocked_and_placeless_sightings_are_absent(authed_client):
    client, me = authed_client
    priya = await _second_observer(client, "Priya")
    client.cookies.set("session", issue_session(priya))
    await _post(client)
    client.cookies.set("session", issue_session(me))
    hidden, placeless = await _post(client), await _post(client)
    assert len(await _get(client)) == 3

    async with (await _pool(client)).acquire() as c:
        await c.execute("UPDATE sightings SET review_status='pending' WHERE id=$1::uuid", hidden)
        await c.execute("UPDATE sightings SET geog=NULL WHERE id=$1::uuid", placeless)
        await c.execute("INSERT INTO observer_blocks (id, blocker_id, blocked_id) VALUES ($1,$2,$3)",
                        uuid7(), me, priya)
    assert await _get(client) == []


@pytest.mark.asyncio
async def test_a_hidden_name_is_not_given(authed_client):
    client, me = authed_client
    priya = await _second_observer(client, "Priya")
    client.cookies.set("session", issue_session(priya))
    await _post(client)
    await client.put("/me/name-hidden", json={"hidden": True})
    client.cookies.set("session", issue_session(me))
    [s] = await _get(client)
    assert s["observer"] is None and s["mine"] is False
