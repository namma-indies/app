"""Suggested names: who may suggest, who sees them, and that none becomes the name."""
import asyncio

import pytest

from app.ids import uuid7
from app.security import issue_session
from tests.test_dog_page import _sql
from tests.test_dogs_route import _make_individual, _post, _second_observer


def _as(client, observer):
    client.cookies.set("session", issue_session(observer))


async def _shared_dog(client, me):
    """One animal, logged once by me and once by Priya. Signed in as me."""
    priya = await _second_observer(client, "Priya")
    _as(client, priya)
    theirs = await _post(client)
    _as(client, me)
    return await _make_individual(client, [theirs, await _post(client)]), priya, theirs


async def _suggest(client, iid, name):
    return await client.post(f"/dogs/{iid}/names", json={"name": name})


async def _shown(client, iid):
    page = (await client.get(f"/dogs/{iid}")).json()
    card = next(d for d in (await client.get("/dogs")).json()["dogs"] if d["id"] == str(iid))
    assert page["suggested_names"] == card["suggested_names"]
    return page["suggested_names"]


@pytest.mark.asyncio
async def test_a_suggestion_is_shown_and_does_not_name_the_animal(authed_client):
    client, me = authed_client
    iid, priya, _ = await _shared_dog(client, me)
    r = await _suggest(client, iid, "  Kalu ")
    assert r.status_code == 201
    assert r.json() == {"names": [{"name": "Kalu", "mine": True, "people": 1, "by": []}]}
    _as(client, priya)
    await _suggest(client, iid, "Blackie")
    await _suggest(client, iid, "KALU")
    assert await _shown(client, iid) == [
        {"name": "Kalu", "mine": True, "people": 2, "by": await _names_of(client, me)},
        {"name": "Blackie", "mine": True, "people": 1, "by": []}], "oldest first, one entry per name"
    assert (await client.get(f"/dogs/{iid}")).json()["name"] is None
    assert {r["status"] for r in await _sql(client, "SELECT status FROM individual_names")} == {"proposed"}


async def _names_of(client, observer):
    name = (await _sql(client, "SELECT display_name FROM observers WHERE id=$1", observer))[0][0]
    return [name] if name else []


@pytest.mark.asyncio
async def test_only_someone_who_logged_the_animal_may_suggest(authed_client):
    client, me = authed_client
    iid, _, _ = await _shared_dog(client, me)
    passer_by = await _second_observer(client, "Bruno's friend")
    _as(client, passer_by)
    assert (await _suggest(client, iid, "Bruno")).status_code == 403
    assert (await _suggest(client, uuid7(), "Bruno")).status_code == 404
    client.cookies.clear()
    assert (await _suggest(client, iid, "Bruno")).status_code == 401
    assert await _sql(client, "SELECT 1 FROM individual_names") == []


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["", "   ", "123", "🐕", "x" * 81, "a\nb"])
async def test_what_is_not_a_name_is_refused(authed_client, name):
    client, _ = authed_client
    iid = await _make_individual(client, [await _post(client)])
    assert (await _suggest(client, iid, name)).status_code == 422


@pytest.mark.asyncio
async def test_repeats_and_double_taps_count_once_and_each_person_has_three(authed_client):
    client, _ = authed_client
    iid = await _make_individual(client, [await _post(client)])
    assert {r.status_code for r in await asyncio.gather(*(_suggest(client, iid, "ಕಾಳು") for _ in range(4)))} == {201}
    assert len(await _sql(client, "SELECT 1 FROM individual_names")) == 1
    for name in ("Kalu", "Blackie"):
        assert (await _suggest(client, iid, name)).status_code == 201
    assert (await _suggest(client, iid, "Raja")).status_code == 409
    assert (await client.post(f"/dogs/{iid}/names/withdraw", json={"name": "Kalu"})).status_code == 200
    assert (await _suggest(client, iid, "Raja")).status_code == 201


@pytest.mark.asyncio
async def test_taking_yours_back_leaves_the_others_and_may_be_undone(authed_client):
    client, me = authed_client
    iid, priya, _ = await _shared_dog(client, me)
    await _suggest(client, iid, "Kalu")
    _as(client, priya)
    assert (await client.post(f"/dogs/{iid}/names/withdraw", json={"name": "Kalu"})).status_code == 404
    await _suggest(client, iid, "Kalu")
    r = await client.post(f"/dogs/{iid}/names/withdraw", json={"name": "kalu"})
    assert [(n["mine"], n["people"]) for n in r.json()["names"]] == [(False, 1)]
    assert (await _suggest(client, iid, "Kalu")).json()["names"][0]["people"] == 2
    assert len(await _sql(client, "SELECT 1 FROM individual_names")) == 3, "the log keeps the one taken back"


@pytest.mark.asyncio
async def test_a_moderators_removal_holds_for_that_animal(authed_client):
    client, me = authed_client
    iid, priya, theirs = await _shared_dog(client, me)
    await _suggest(client, iid, "Rude")
    assert (await client.post(f"/dogs/{iid}/names/remove", json={"name": "Rude"})).status_code == 404
    _as(client, priya)
    assert (await client.get(f"/dogs/{iid}")).json()["can_remove_names"] is False
    await _sql(client, "UPDATE observers SET trust_tier='moderator' WHERE id=$1", priya)
    assert (await client.get(f"/dogs/{iid}")).json()["can_remove_names"] is True
    assert (await client.post(f"/dogs/{iid}/names/remove", json={"name": "Rude"})).json() == {"names": []}
    _as(client, me)
    assert (await _suggest(client, iid, "RUDE")).status_code == 409
    # Nor does it come back as the known name on someone's upload.
    await _sql(client, "INSERT INTO individual_names (id, individual_id, name, proposed_by) VALUES ($1,$2,'rude',$3)",
               uuid7(), iid, priya)
    assert await _shown(client, iid) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("gone", ["block", "ban", "leaving", "sighting hidden"])
async def test_a_name_goes_where_its_suggesters_sightings_go(authed_client, gone):
    client, me = authed_client
    iid, priya, theirs = await _shared_dog(client, me)
    _as(client, priya)
    await _suggest(client, iid, "Kalu")
    _as(client, me)
    assert await _shown(client, iid) == [{"name": "Kalu", "mine": False, "people": 1, "by": ["Priya"]}]
    if gone == "block":
        await _sql(client, "INSERT INTO observer_blocks (id, blocker_id, blocked_id) VALUES ($1,$2,$3)", uuid7(), priya, me)
    elif gone == "sighting hidden":
        await _sql(client, "UPDATE sightings SET review_status='pending' WHERE id=$1::uuid", theirs)
    else:
        column = {"ban": "banned_at", "leaving": "deletion_requested_at"}[gone]
        await _sql(client, f"UPDATE observers SET {column}=now() WHERE id=$1", priya)
    assert await _shown(client, iid) == []


@pytest.mark.asyncio
async def test_a_settled_name_is_not_also_a_suggestion(authed_client):
    client, _ = authed_client
    iid = await _make_individual(client, [await _post(client)], name="Kaju")
    await _suggest(client, iid, "kaju")
    await _suggest(client, iid, "Bruno")
    assert [n["name"] for n in await _shown(client, iid)] == ["Bruno"]
    assert (await client.get(f"/dogs/{iid}")).json()["name"] == "Kaju"


@pytest.mark.asyncio
async def test_someone_who_hides_their_name_is_counted_and_not_named(authed_client):
    client, me = authed_client
    iid, priya, _ = await _shared_dog(client, me)
    _as(client, priya)
    await _suggest(client, iid, "Kalu")
    await client.put("/me/name-hidden", json={"hidden": True})
    _as(client, me)
    assert await _shown(client, iid) == [{"name": "Kalu", "mine": False, "people": 1, "by": []}]
