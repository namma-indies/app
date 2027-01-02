"""A rough date is stored with how rough it is, and never counted as a month it
was not known to be in (migration 0054)."""
import io

import pytest
from PIL import Image

from app import aggregates
from app.ids import uuid7


def _photo():
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (120, 80, 40)).save(buf, "JPEG")
    return {"photos": ("a.jpg", buf.getvalue(), "image/jpeg")}


FORM = {"geo_source": "none", "captured_at": "2023-04-15T12:00:00Z"}


@pytest.mark.parametrize("sent,stored", [({}, "exact"), ({"date_precision": "season"}, "season")])
async def test_a_sighting_keeps_its_precision_everywhere(authed_client, sent, stored):
    client, _ = authed_client
    made = await client.post("/sighting", data={**FORM, **sent}, files=_photo())
    assert made.status_code == 201
    async with client._transport.app.state.pool.acquire() as conn:
        # The capture row comes from the insert trigger, which copies it.
        assert await conn.fetchval("SELECT date_precision FROM captures") == stored
    (item,) = (await client.get("/dex")).json()["sightings"]
    assert item["date_precision"] == stored


async def test_a_capture_reports_its_precision(authed_client, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "multi_animal_enabled", True)
    monkeypatch.setattr(settings, "media_jobs_enabled", True)
    client, _ = authed_client
    made = await client.post("/capture", data={**FORM, "date_precision": "year"}, files=_photo())
    assert made.status_code == 201
    assert (await client.get(f"/capture/{made.json()['capture_id']}")).json()["date_precision"] == "year"
    assert (await client.post("/capture", data={**FORM, "date_precision": "ish"}, files=_photo())).status_code == 422


async def test_only_dates_known_to_the_month_are_counted_in_one(authed_client):
    client, oid = authed_client
    async with client._transport.app.state.pool.acquire() as conn:
        for precision in ("exact", "day", "month", "season", "year"):
            await conn.execute("INSERT INTO sightings(id,observer_id,captured_at,geo_source,date_precision) "
                "VALUES($1,$2,'2023-04-15T12:00Z','none',$3)", uuid7(), oid, precision)
        assert (await aggregates.city_totals(conn))["sightings"] == 5
        assert [(m["month"], m["sightings"]) for m in await aggregates.city_months(conn)] == [("2023-04", 3)]
