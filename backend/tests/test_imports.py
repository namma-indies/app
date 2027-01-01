"""Adding many old photos at once: the server's half."""
import pytest

from app.config import settings
from app.ids import uuid7
from tests.test_signup_controls import guarded  # noqa: F401  (fixture)


async def _capture(conn, observer, token):
    await conn.execute(
        "INSERT INTO captures(id,observer_id,client_token,kind,captured_at,geo_source) "
        "VALUES($1,$2,$3,'photo',now(),'none')", uuid7(), observer, token)


async def test_known_imports_names_only_your_own(authed_client):
    client, oid = authed_client
    other = uuid7()
    async with client._transport.app.state.pool.acquire() as conn:
        await conn.execute("INSERT INTO observers (id) VALUES ($1)", other)
        await _capture(conn, oid, "import-mine")
        await _capture(conn, other, "import-theirs")
    response = await client.post("/imports/known", json={"tokens": ["import-mine", "import-theirs", "import-new"]})
    assert response.status_code == 200
    assert response.json() == {"known": ["import-mine"]}


async def test_known_imports_needs_a_session_and_a_bounded_list(app_client, authed_client):
    client, _ = authed_client
    assert (await client.post("/imports/known", json={"tokens": ["x"] * 201})).status_code == 422
    client.cookies.clear()
    assert (await client.post("/imports/known", json={"tokens": []})).status_code == 401


@pytest.mark.parametrize("window", ["hour", "day"])
async def test_old_photos_leave_room_for_a_live_sighting(guarded, monkeypatch, window):  # noqa: F811
    client, _ = guarded
    monkeypatch.setattr(settings, f"rl_import_{window}_times", 2)
    monkeypatch.setattr(settings, f"rl_upload_{window}_times", 3)
    assert (await client.post("/sighting?source=import")).status_code == 201
    assert (await client.post("/capture?source=import")).status_code == 201
    paused = await client.post("/capture?source=import")
    assert paused.status_code == 429 and int(paused.headers["Retry-After"]) > 0
    # The refused import spent nothing, so the street photo still goes through.
    assert (await client.post("/capture")).status_code == 201
    # Saying "import" never buys more than the ordinary budget.
    assert (await client.post("/capture")).status_code == 429


async def test_a_replayed_import_gives_its_allowance_back(guarded, monkeypatch):  # noqa: F811
    client, answer = guarded
    monkeypatch.setattr(settings, "rl_import_hour_times", 1)
    answer["replay"] = "state"
    for _ in range(3):
        assert (await client.post("/capture?source=import")).status_code == 201
