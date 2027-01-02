"""Keeping your name off what other people see (app/name_privacy.py)."""
import re
from pathlib import Path
from uuid import UUID

import pytest

from app import social
from app.auth.email_login import absorb_passcode_observers
from app.ids import uuid7
from app.name_privacy import shown_name
from tests import social_fixtures as fx
from tests.test_erasure import _as, _mentions, _pool, _rich_world
from tests.real_ids import real_ids

APP = Path(__file__).resolve().parent.parent / "app"


async def _hide(client, who, hidden=True):
    _as(client, who)
    r = await client.put("/me/name-hidden", json={"hidden": hidden})
    assert r.status_code == 200 and r.json() == {"name_hidden": hidden}


async def _seen_by(client, viewer, dog):
    """Every view that names another person, as `viewer` gets it."""
    _as(client, viewer)
    out = {}
    for path in ("/map", "/dogs", f"/dogs/{dog}", "/recognised", "/proposals", "/dex", "/blocks"):
        r = await client.get(path)
        assert r.status_code == 200, path
        out[path] = real_ids(r.json())
    return out


@pytest.mark.asyncio
async def test_names_show_until_someone_hides_theirs(authed_client):
    client, me = authed_client
    assert (await client.get("/me")).json()["name_hidden"] is False
    await _hide(client, me)
    assert (await client.get("/me")).json()["name_hidden"] is True
    assert (await client.put("/me/name-hidden", json={})).status_code == 422


@pytest.mark.asyncio
async def test_a_hidden_name_is_on_no_view_another_person_has_and_comes_back(authed_client):
    client, owner = authed_client
    w = await _rich_world(client, owner)  # everything here is logged before the name is hidden
    async with (await _pool(client)).acquire() as c:
        await c.execute("UPDATE sightings SET identified_at = now() WHERE id = $1", UUID(w["theirs"]))
    before = await _seen_by(client, w["viewer"], w["dog"])
    for path in ("/map", "/dogs", f"/dogs/{w['dog']}", "/recognised"):
        assert _mentions(before[path], "Owner"), f"{path} should name them while they are shown"

    await _hide(client, owner)
    for viewer in (w["viewer"], w["moderator"]):  # a moderator's ordinary views are like anyone's
        for path, body in (await _seen_by(client, viewer, w["dog"])).items():
            assert not _mentions(body, "Owner"), f"{path} still names someone who hid their name"

    after = await _seen_by(client, w["viewer"], w["dog"])
    # The sighting stays, and still says it is somebody's: installed apps offer
    # report and block only on a sighting that names someone.
    (pin,) = [s for s in after["/map"]["sightings"] if s["id"] == w["mine"]]
    assert pin["observer"] == "someone" and pin["mine"] is False
    (dog,) = after["/dogs"]["dogs"]
    assert dog["observers"] == [] and dog["observer_count"] == 2

    await _hide(client, owner, False)
    assert _mentions((await _seen_by(client, w["viewer"], w["dog"]))["/map"], "Owner")


@pytest.mark.asyncio
async def test_blocking_someone_does_not_reveal_their_name(authed_client):
    client, owner = authed_client
    w = await _rich_world(client, owner)
    await _hide(client, owner)
    _as(client, w["viewer"])
    assert (await client.post(f"/sighting/{w['mine']}/block")).status_code == 201
    assert [b["name"] for b in (await client.get("/blocks")).json()["blocks"]] == ["someone"]


@pytest.mark.asyncio
async def test_moderators_still_see_who_posted_what_they_rule_on(authed_client):
    client, owner = authed_client
    w = await _rich_world(client, owner)
    await _hide(client, owner)
    _as(client, w["moderator"])
    assert _mentions((await client.get("/moderation/queue")).json(), "Owner")
    assert _mentions((await client.get("/stats/observers")).json(), "Owner")


@pytest.mark.asyncio
async def test_nothing_of_theirs_is_posted_with_their_handle(migrated_db):
    conn = migrated_db
    oid = await fx.observer(conn)
    sid, pids = await fx.legacy_sighting(conn, oid)
    assert await social.postable_photos(conn, sid) == pids and await social.can_share(conn, oid)
    await conn.execute("UPDATE observers SET name_hidden = true WHERE id = $1", oid)
    assert await social.postable_photos(conn, sid) == [] and not await social.can_share(conn, oid)


@pytest.mark.asyncio
async def test_signing_in_with_email_keeps_a_passcode_accounts_choice(migrated_db):
    conn = migrated_db
    old, new = uuid7(), uuid7()
    await conn.execute("INSERT INTO observers (id, display_name, created_via, name_hidden) "
                       "VALUES ($1, 't@example.org', 'passcode', true)", old)
    await conn.execute("INSERT INTO observers (id, display_name, email, created_via) "
                       "VALUES ($1, 't', 't@example.org', 'email')", new)
    assert await absorb_passcode_observers(conn, target=new, email="t@example.org") == 1
    assert await conn.fetchval("SELECT name_hidden FROM observers WHERE id = $1", new) is True


@pytest.mark.asyncio
@pytest.mark.parametrize("via,name,email,shown", [
    ("email", "asha.r", "asha.r@example.org", None),          # never asked: sign-in's own guess
    ("passcode", " Asha.R@Example.org ", None, None),          # told to type their address
    ("passcode", "Asha", None, "Asha"),                        # typed a name
    ("passcode", "@asha", None, "@asha"),                      # a handle is not an address
    ("email", "Asha", "ar@example.org", "Asha"),
    ("magic_link", "akash", "akash@example.org", "akash"),     # named by hand
])
async def test_no_part_of_an_address_is_shown_until_a_name_is_chosen(migrated_db, via, name, email, shown):
    oid = uuid7()
    await migrated_db.execute("INSERT INTO observers (id, display_name, email, created_via) VALUES ($1,$2,$3,$4)",
                              oid, name, email, via)
    async def seen():
        return await migrated_db.fetchval(f"SELECT {shown_name('o')} FROM observers o WHERE id = $1", oid)
    assert await seen() == shown
    # Chosen, it shows, even when it is the part before the @.
    await migrated_db.execute("UPDATE observers SET public_name = 'asha.r' WHERE id = $1", oid)
    assert await seen() == "asha.r"
    await migrated_db.execute("UPDATE observers SET name_hidden = true WHERE id = $1", oid)
    assert await seen() is None


@pytest.mark.asyncio
async def test_choosing_a_name_changes_what_others_see(authed_client):
    client, owner = authed_client
    w = await _rich_world(client, owner)
    async with (await _pool(client)).acquire() as c:
        await c.execute("UPDATE observers SET created_via='email', email='secretname@example.org', "
                        "display_name='secretname' WHERE id=$1", owner)
    for path, body in (await _seen_by(client, w["viewer"], w["dog"])).items():
        assert not _mentions(body, "secretname"), f"{path} shows part of an address"
    _as(client, w["moderator"])
    assert _mentions((await client.get("/moderation/queue")).json(), "secretname")

    _as(client, owner)
    me = (await client.get("/me")).json()
    assert me["shown_name"] is None and me["public_name"] is None
    for bad in ("", "  ", "\u202e\u200b", "me@example.org", "x" * 41, "🐕"):
        assert (await client.put("/me/name", json={"name": bad})).status_code == 422, bad
    r = await client.put("/me/name", json={"name": "  ಆಶಾ \u202e  R "})
    assert r.json() == {"public_name": "ಆಶಾ R"}
    assert (await client.get("/me")).json()["shown_name"] == "ಆಶಾ R"
    assert "ಆಶಾ R" in [s["observer"] for s in (await _seen_by(client, w["viewer"], w["dog"]))["/map"]["sightings"]]


@pytest.mark.asyncio
async def test_a_chosen_name_does_not_strand_passcode_sightings_and_comes_along(migrated_db):
    conn = migrated_db
    old, new = uuid7(), uuid7()
    await conn.execute("INSERT INTO observers (id, display_name, created_via, public_name) "
                       "VALUES ($1, 't@example.org', 'passcode', 'Tara')", old)
    await conn.execute("INSERT INTO observers (id, display_name, email, created_via) "
                       "VALUES ($1, 't', 't@example.org', 'email')", new)
    assert await absorb_passcode_observers(conn, target=new, email="t@example.org") == 1
    names = {r["id"]: r["public_name"] for r in await conn.fetch("SELECT id, public_name FROM observers")}
    assert names[new] == "Tara" and names[old] is None  # nothing left behind for a deletion to miss


def test_every_view_reads_names_through_the_rule():
    """Other people's views use `shown_name`, moderators' use `staff_name`."""

    allowed = {"name_privacy.py"}
    direct = {str(p.relative_to(APP)) for p in APP.rglob("*.py")
              if re.search(r"\bo\w*\.(display|public)_name\b", p.read_text())}
    assert direct <= allowed, "read names with app.name_privacy.shown_name, or staff_name for moderators"
