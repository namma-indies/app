"""Suggesting a name for an animal you have seen, and settling it (#4). See app/names.py."""
import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.aggregates import countable_sighting, visible_to
from app.auth.deps import require_moderator, require_observer
from app.capture_contracts import AnimalDetails
from app.deps import get_conn
from app.ids import uuid7
from app.names import MAX_PER_PERSON, OPEN, name_key, naming, removed_keys, suggested_names
from app.config import settings
from app.moderation_ops import action_reason, record_action
from app.moderator_alerts import alert_moderators
from app.ratelimit import Limit, check, name_limit

logger = logging.getLogger(__name__)
router = APIRouter()


class NameIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=80)

    @field_validator("name")
    @classmethod
    def a_name(cls, value: str) -> str:
        # The same rules as the "known name" on an upload.
        return " ".join((AnimalDetails(known_name=value).known_name or "").split())


class RulingIn(NameIn):
    reason: str = Field(max_length=500)


class ReportIn(NameIn):
    note: str | None = Field(default=None, max_length=500)


async def _lock(conn, individual_id: UUID, observer_id: UUID) -> None:
    """Hold the account and the animal still: an account being deleted must not
    gain a row, and two taps must not both pass the checks below."""
    if not await conn.fetchval(
            "SELECT 1 FROM observers WHERE id=$1 AND deleted_at IS NULL FOR SHARE", observer_id):
        raise HTTPException(401)
    if not await conn.fetchval(
            "SELECT 1 FROM individuals WHERE id=$1 AND merged_into IS NULL "
            "AND status IS DISTINCT FROM 'merged' FOR NO KEY UPDATE", individual_id):
        raise HTTPException(404, "no such animal")


async def _sees(conn, individual_id: UUID, viewer: UUID) -> bool | None:
    """True if the viewer logged a sighting of this animal, False if they can
    only see other people's, None if it is not theirs to see at all."""
    return await conn.fetchval(
        f"SELECT bool_or(s.observer_id = $2) FROM sightings s "
        f"WHERE s.individual_id = $1 AND {countable_sighting()} AND {visible_to('$2')}",
        individual_id, viewer)


async def _names(conn, individual_id: UUID, viewer: UUID) -> dict:
    return {"name": await conn.fetchval("SELECT name FROM individuals WHERE id=$1", individual_id),
            "suggested_names": (await suggested_names(conn, [individual_id], viewer)).get(individual_id, [])}


@router.post("/dogs/{individual_id}/names", status_code=201)
async def suggest(individual_id: UUID, body: NameIn,
                  observer_id: UUID = Depends(require_observer), conn=Depends(get_conn)):
    """Suggest a name. It is shown as a suggestion; it does not name the animal."""
    if not any(ch.isalpha() for ch in body.name):
        raise HTTPException(422, "A name needs at least one letter.")
    await check(conn, f"dog_name:obs:{observer_id}", name_limit())
    async with conn.transaction():
        await _lock(conn, individual_id, observer_id)
        seen = await _sees(conn, individual_id, observer_id)
        if seen is None:
            raise HTTPException(404, "no such animal")
        if not seen:
            raise HTTPException(403, "Only people who have logged this animal can suggest a name.")
        key = name_key(body.name)
        if key in (await removed_keys(conn, [individual_id])).get(individual_id, ()):
            raise HTTPException(409, "A moderator has removed that name from this animal.")
        mine = {name_key(r["name"]) for r in await conn.fetch(
            "SELECT name FROM individual_names WHERE individual_id=$1 AND proposed_by=$2 "
            f"AND status IN {OPEN}",
            individual_id, observer_id)}
        if key not in mine:
            if len(mine) >= MAX_PER_PERSON:
                raise HTTPException(409, f"You have suggested {MAX_PER_PERSON} names already. Take one back first.")
            await conn.execute(
                "INSERT INTO individual_names (id, individual_id, name, proposed_by, status) "
                "VALUES ($1,$2,$3,$4,'proposed')", uuid7(), individual_id, body.name, observer_id)
    return await _names(conn, individual_id, observer_id)


async def _reject(conn, individual_id: UUID, name: str, by: UUID, *, only: UUID | None) -> dict:
    async with conn.transaction():
        await _lock(conn, individual_id, by)
        rows = await conn.fetch(
            # A moderator also takes down the settled name; taking back your own
            # suggestion does not unname an animal someone else has named.
            f"SELECT id, name, status FROM individual_names WHERE individual_id=$1 "
            f"AND (status IN {OPEN} OR ($2::uuid IS NULL AND status='active')) "
            "AND ($2::uuid IS NULL OR proposed_by=$2)", individual_id, only)
        rows = [r for r in rows if name_key(r["name"]) == name_key(name)]
        ids = [r["id"] for r in rows]
        if not ids:
            raise HTTPException(404, "no such suggestion")
        await conn.execute(
            "UPDATE individual_names SET status='rejected', resolved_by=$2, resolved_at=now() WHERE id=ANY($1::uuid[])",
            ids, by)
        if any(r["status"] == "active" for r in rows):
            await conn.execute(
                "UPDATE individuals SET name=NULL, named_by=NULL, named_at=NULL, updated_at=now() WHERE id=$1",
                individual_id)
    return await _names(conn, individual_id, by)


@router.post("/dogs/{individual_id}/names/withdraw")
async def withdraw(individual_id: UUID, body: NameIn,
                   observer_id: UUID = Depends(require_observer), conn=Depends(get_conn)):
    """Take back your own suggestion. Anyone else's of the same name stays."""
    return await _reject(conn, individual_id, body.name, observer_id, only=observer_id)


async def _rule(conn, individual_id: UUID, body: RulingIn, moderator_id: UUID, *, removed: bool) -> None:
    """Close the reports about this name and put the ruling in the audit log.
    The ledger's target is the animal, so the name goes in front of the reason."""
    reason = action_reason(body.reason)
    await conn.execute(
        "UPDATE name_reports SET resolved_at=now() WHERE individual_id=$1 AND name_key=$2 AND resolved_at IS NULL",
        individual_id, name_key(body.name))
    await record_action(conn, moderator_id=moderator_id, target_kind="individual_name", target_id=individual_id,
                        action="hide" if removed else "dismiss", reason=f"“{body.name}”: {reason}"[:500],
                        previous_state="shown", new_state="removed" if removed else "shown")


@router.post("/dogs/{individual_id}/names/remove")
async def remove(individual_id: UUID, body: RulingIn,
                 moderator_id: UUID = Depends(require_moderator), conn=Depends(get_conn)):
    """A moderator takes a name off an animal, whoever suggested it."""
    async with conn.transaction():
        result = await _reject(conn, individual_id, body.name, moderator_id, only=None)
        await _rule(conn, individual_id, body, moderator_id, removed=True)
    logger.info("moderator=%s removed a suggested name from individual=%s", moderator_id, individual_id)
    return result


@router.post("/dogs/{individual_id}/names/keep", status_code=204)
async def keep(individual_id: UUID, body: RulingIn,
               moderator_id: UUID = Depends(require_moderator), conn=Depends(get_conn)):
    """A reported name is fine. Reporting it again reopens it."""
    async with conn.transaction():
        await _lock(conn, individual_id, moderator_id)
        await _rule(conn, individual_id, body, moderator_id, removed=False)


@router.post("/dogs/{individual_id}/names/report", status_code=204)
async def report(individual_id: UUID, body: ReportIn,
                 observer_id: UUID = Depends(require_observer), conn=Depends(get_conn)):
    """Tell the moderators about a name, suggested or settled, that this person
    can see. It stays up until a moderator rules: taking it down on reports
    alone would let two people unname an animal."""
    await check(conn, f"report:obs:{observer_id}", Limit(settings.rl_report_times, settings.rl_report_window_s))
    note = (body.note or "").strip() or None
    key = name_key(body.name)
    async with conn.transaction():
        await _lock(conn, individual_id, observer_id)
        if await _sees(conn, individual_id, observer_id) is None:
            raise HTTPException(404, "no such animal")
        now = await _names(conn, individual_id, observer_id)
        if key not in {name_key(n) for n in [now["name"] or "", *(s["name"] for s in now["suggested_names"])]}:
            raise HTTPException(404, "no such name")
        # A second tap changes nothing; a report after a ruling reopens it.
        opened = await conn.fetchval(
            """INSERT INTO name_reports (individual_id, name_key, reporter_id, note) VALUES ($1,$2,$3,$4)
               ON CONFLICT (individual_id, name_key, reporter_id) DO UPDATE
                   SET note=EXCLUDED.note, opened_at=now(), resolved_at=NULL
                   WHERE name_reports.resolved_at IS NOT NULL
               RETURNING opened_at""", individual_id, key, observer_id, note)
        if opened is not None:
            await alert_moderators(conn, event_key=f"name_report:{uuid7()}", category="report_name",
                                   subject_id=individual_id)


@router.post("/dogs/{individual_id}/names/settle")
async def settle(individual_id: UUID, body: NameIn,
                 observer_id: UUID = Depends(require_observer), conn=Depends(get_conn)):
    """Make a suggestion the animal's name: for whoever knows it best, or a
    moderator while nobody does. Asked again inside the lock, since a sighting
    logged meanwhile can change who that is."""
    async with conn.transaction():
        await _lock(conn, individual_id, observer_id)
        if await _sees(conn, individual_id, observer_id) is None:
            raise HTTPException(404, "no such animal")
        if (await naming(conn, individual_id, observer_id))["settles_name"] is None:
            raise HTTPException(403, "The person who has logged them over the most weeks chooses their name.")
        key = name_key(body.name)
        # Chosen from what this person is shown, so nothing a moderator removed
        # and nothing from someone they have blocked.
        shown = (await suggested_names(conn, [individual_id], observer_id)).get(individual_id, [])
        if key not in {name_key(n["name"]) for n in shown}:
            raise HTTPException(404, "no such suggestion")
        chosen = next(r for r in await conn.fetch(
            f"SELECT id, name FROM individual_names WHERE individual_id=$1 AND status IN {OPEN} "
            "ORDER BY created_at, id", individual_id) if name_key(r["name"]) == key)
        await conn.execute(
            "UPDATE individual_names SET status='superseded' WHERE individual_id=$1 AND status='active'", individual_id)
        await conn.execute(
            "UPDATE individual_names SET status='active', resolved_by=$2, resolved_at=now() WHERE id=$1",
            chosen["id"], observer_id)
        await conn.execute(
            "UPDATE individuals SET name=$2, named_by=$3, named_at=now(), updated_at=now() WHERE id=$1",
            individual_id, chosen["name"], observer_id)
    return await _names(conn, individual_id, observer_id)
