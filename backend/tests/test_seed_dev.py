import asyncpg
import pytest

from app.config import settings
from scripts import seed_dev


@pytest.mark.parametrize("url", [
    "postgresql://postgres:x@db.example.com:5432/indiedex", "https://s3.ap-south-1.amazonaws.com", "not a url"])
def test_refuses_anything_not_on_this_machine(url):
    with pytest.raises(SystemExit):
        seed_dev.require_local("postgresql://postgres@127.0.0.1:5433/indiedex_dev", url)


async def test_seeded_screens_have_something_on_them(app_client):
    from app.deps import get_storage
    from app.security import issue_session

    conn = await asyncpg.connect(settings.test_database_url)
    try:
        await seed_dev.seed(conn, get_storage())
        me = await conn.fetchval("SELECT id FROM observers WHERE display_name = $1", seed_dev.ME)
    finally:
        await conn.close()
    app_client.cookies.set("session", issue_session(me))

    async def get(path):
        reply = await app_client.get(path)
        assert reply.status_code == 200, reply.text
        return reply.json()

    assert (await get("/me"))["is_moderator"]
    assert len((await get("/dogs"))["dogs"]) == len(seed_dev.DOGS)
    assert (await get("/dex"))["sightings"]
    assert {s["mine"] for s in (await get("/map"))["sightings"]} == {True, False}
    assert (await get("/proposals"))["proposals"]
