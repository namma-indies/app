"""Keeping your name off what other people see (app/name_privacy.py)."""
import re
from pathlib import Path
from uuid import UUID

import pytest

from app import social
from app.auth.email_login import absorb_passcode_observers
from app.ids import uuid7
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


# Where `display_name` may be read straight from the table, and why. Anywhere
# else, a name on its way to another person goes through `shown_name`.
READS_THE_REAL_NAME = {
    "name_privacy.py": "the rule itself",
    "routes/moderation.py": "moderator views, and /me: your own name",
    "routes/stats.py": "moderator-only observer list",
    "aggregates.py": "moderator-only observer list",
    "abuse.py": "moderator-only abuse signals",
    "screening.py": "moderator-only held queue",
}


def test_every_other_view_reads_names_through_the_rule():
    direct = {str(p.relative_to(APP)) for p in APP.rglob("*.py")
              if re.search(r"\b\w+\.display_name\b", p.read_text())}
    assert direct <= set(READS_THE_REAL_NAME), (
        "read names with app.name_privacy.shown_name, or say here why other people never see this one")
