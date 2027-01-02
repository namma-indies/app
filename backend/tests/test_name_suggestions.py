"""Suggested names: who may suggest, who sees them, and who settles one."""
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
    assert r.json() == {"name": None, "suggested_names": [{"name": "Kalu", "mine": True, "people": 1, "by": []}]}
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
    assert [(n["mine"], n["people"]) for n in r.json()["suggested_names"]] == [(False, 1)]
    assert (await _suggest(client, iid, "Kalu")).json()["suggested_names"][0]["people"] == 2
    assert len(await _sql(client, "SELECT 1 FROM individual_names")) == 3, "the log keeps the one taken back"


@pytest.mark.asyncio
async def test_a_moderators_removal_holds_for_that_animal(authed_client):
    client, me = authed_client
    iid, priya, theirs = await _shared_dog(client, me)
    await _suggest(client, iid, "Rude")
    assert (await client.post(f"/dogs/{iid}/names/remove", json={"name": "Rude", "reason": "An insult"})).status_code == 404
    _as(client, priya)
    assert (await client.get(f"/dogs/{iid}")).json()["can_remove_names"] is False
    await _sql(client, "UPDATE observers SET trust_tier='moderator' WHERE id=$1", priya)
    assert (await client.get(f"/dogs/{iid}")).json()["can_remove_names"] is True
    assert (await client.post(f"/dogs/{iid}/names/remove", json={"name": "Rude", "reason": "An insult"})).json() == {"name": None, "suggested_names": []}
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


async def _known_dog(client, me, *, mine, theirs):
    """One animal, logged by me and by Priya on the given days. Signed in as me."""
    priya = await _second_observer(client, "Priya")
    ids = []
    for who, days in ((priya, theirs), (me, mine)):
        _as(client, who)
        ids += [await _post(client, when=f"2026-{d}T09:00:00Z") for d in days]
    return await _make_individual(client, ids), priya


async def _settle(client, iid, name):
    return await client.post(f"/dogs/{iid}/names/settle", json={"name": name})


async def _role(client, iid):
    return (await client.get(f"/dogs/{iid}")).json()["settles_name"]


@pytest.mark.asyncio
async def test_whoever_knows_them_best_settles_it_and_only_they_can_change_it(authed_client):
    client, me = authed_client
    # Priya has more sightings, all in one week. Mine are spread over three.
    iid, priya = await _known_dog(client, me, mine=["10-01", "10-12", "10-20"],
                                  theirs=["10-05", "10-06", "10-07", "10-08"])
    _as(client, priya)
    await _suggest(client, iid, "Bruno")
    assert await _role(client, iid) is None
    assert (await _settle(client, iid, "Bruno")).status_code == 403
    _as(client, me)
    await _suggest(client, iid, "Kaju")
    assert await _role(client, iid) == "knows_best"
    r = await _settle(client, iid, "kaju")
    assert r.json()["name"] == "Kaju"
    assert [n["name"] for n in r.json()["suggested_names"]] == ["Bruno"]
    assert next(d for d in (await client.get("/dogs")).json()["dogs"] if d["id"] == str(iid))["name"] == "Kaju"
    _as(client, priya)
    assert (await _settle(client, iid, "Bruno")).status_code == 403
    _as(client, me)
    r = await _settle(client, iid, "Bruno")
    assert r.json()["name"] == "Bruno"
    assert [n["name"] for n in r.json()["suggested_names"]] == ["Kaju"], "the old name is still one people use"
    assert (await _settle(client, iid, "Kaju")).json()["name"] == "Kaju"
    assert (await _settle(client, iid, "Nobody said this")).status_code == 404
    row = (await _sql(client, "SELECT named_by, named_at FROM individuals WHERE id=$1", iid))[0]
    assert row["named_by"] == me and row["named_at"]


@pytest.mark.asyncio
@pytest.mark.parametrize("mine,theirs", [
    (["10-05"], []),                                    # one week is not knowing a dog
    (["10-05", "10-12"], ["10-06", "10-13"]),           # a tie is nobody's
])
async def test_when_nobody_knows_them_best_a_moderator_may_settle_it(authed_client, mine, theirs):
    client, me = authed_client
    iid, _ = await _known_dog(client, me, mine=mine, theirs=theirs)
    await _suggest(client, iid, "Kaju")
    assert await _role(client, iid) is None
    assert (await _settle(client, iid, "Kaju")).status_code == 403
    await _sql(client, "UPDATE observers SET trust_tier='moderator' WHERE id=$1", me)
    assert await _role(client, iid) == "moderator"
    assert (await _settle(client, iid, "Kaju")).json()["name"] == "Kaju"


@pytest.mark.asyncio
@pytest.mark.parametrize("precision,role", [("day", "knows_best"), ("month", None), ("season", None), ("year", None)])
async def test_a_rough_date_does_not_count_as_a_week(authed_client, precision, role):
    """"Summer 2023" is kept as a day in the middle, which nobody said they were there."""
    client, me = authed_client
    iid, _ = await _known_dog(client, me, mine=["10-05", "10-12", "10-20"], theirs=[])
    await _sql(client, "UPDATE sightings SET date_precision=$1", precision)
    assert await _role(client, iid) == role


@pytest.mark.asyncio
async def test_a_moderator_does_not_overrule_the_person_who_knows_them(authed_client):
    client, me = authed_client
    iid, priya = await _known_dog(client, me, mine=["10-05", "10-12"], theirs=["10-06"])
    await _suggest(client, iid, "Rude")
    await _settle(client, iid, "Rude")
    await _sql(client, "UPDATE observers SET trust_tier='moderator' WHERE id=$1", priya)
    _as(client, priya)
    await _suggest(client, iid, "Bruno")
    assert (await _settle(client, iid, "Bruno")).status_code == 403
    # But may take a name down, settled or not.
    r = await client.post(f"/dogs/{iid}/names/remove", json={"name": "Rude", "reason": "An insult"})
    assert r.json()["name"] is None and [n["name"] for n in r.json()["suggested_names"]] == ["Bruno"]
    assert (await _sql(client, "SELECT name FROM individuals WHERE id=$1", iid))[0]["name"] is None
    _as(client, me)
    assert (await _suggest(client, iid, "rude")).status_code == 409


@pytest.mark.asyncio
async def test_someone_who_hides_their_name_is_counted_and_not_named(authed_client):
    client, me = authed_client
    iid, priya, _ = await _shared_dog(client, me)
    _as(client, priya)
    await _suggest(client, iid, "Kalu")
    await client.put("/me/name-hidden", json={"hidden": True})
    _as(client, me)
    assert await _shown(client, iid) == [{"name": "Kalu", "mine": False, "people": 1, "by": []}]


async def _report(client, iid, name, **more):
    return await client.post(f"/dogs/{iid}/names/report", json={"name": name, **more})


async def _queue(client):
    return (await client.get("/moderation/names")).json()["items"]


@pytest.mark.asyncio
async def test_a_reported_name_reaches_moderators_who_keep_or_remove_it(authed_client):
    client, me = authed_client
    iid, priya, _ = await _shared_dog(client, me)
    await _suggest(client, iid, "Rude")
    mod = await _second_observer(client, "Mod")
    await _sql(client, "UPDATE observers SET trust_tier='moderator' WHERE id=$1", mod)
    _as(client, priya)
    assert (await client.get("/moderation/names")).status_code == 404
    assert (await _report(client, iid, "rude", note=" It is a slur ")).status_code == 204
    assert (await _report(client, iid, "Rude")).status_code == 204, "a second tap is not a second report"
    assert (await _report(client, iid, "Never said")).status_code == 404
    assert [n["name"] for n in await _shown(client, iid)] == ["Rude"], "up until a moderator rules"
    assert [r["category"] for r in await _sql(client, "SELECT category FROM moderator_alerts")] == ["report_name"]

    _as(client, mod)
    (item,) = await _queue(client)
    assert (item["name"], item["reports"], item["notes"], item["settled"]) == ("Rude", 1, ["It is a slur"], False)
    assert (await client.post(f"/dogs/{iid}/names/keep", json={"name": "Rude", "reason": " "})).status_code == 422
    assert (await client.post(f"/dogs/{iid}/names/keep", json={"name": "Rude", "reason": "It is fine"})).status_code == 204
    assert await _queue(client) == []

    _as(client, priya)
    await _report(client, iid, "Rude")
    _as(client, mod)
    assert len(await _queue(client)) == 1, "reported again after a ruling"
    await client.post(f"/dogs/{iid}/names/remove", json={"name": "Rude", "reason": "An insult"})
    assert await _queue(client) == [] and await _shown(client, iid) == []
    log = (await client.get("/moderation/audit")).json()["items"]
    assert [(a["action"], a["target_kind"], a["reason"]) for a in log] == [
        ("hide", "individual_name", "“Rude”: An insult"), ("dismiss", "individual_name", "“Rude”: It is fine")]


@pytest.mark.asyncio
async def test_a_settled_name_can_be_reported_and_a_withdrawn_one_leaves_the_queue(authed_client):
    client, me = authed_client
    iid, priya = await _known_dog(client, me, mine=["10-05", "10-12"], theirs=["10-06"])
    for name in ("Kaju", "Oops"):
        await _suggest(client, iid, name)
    await _settle(client, iid, "Kaju")
    _as(client, priya)
    assert (await _report(client, iid, "Kaju")).status_code == 204
    assert (await _report(client, iid, "Oops")).status_code == 204
    _as(client, me)
    await client.post(f"/dogs/{iid}/names/withdraw", json={"name": "Oops"})
    await _sql(client, "UPDATE observers SET trust_tier='moderator' WHERE id=$1", me)
    assert [(i["name"], i["settled"]) for i in await _queue(client)] == [("Kaju", True)]
