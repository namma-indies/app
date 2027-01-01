"""Suggesting a name for an animal you have seen (#4). See app/names.py."""
import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.aggregates import countable_sighting, visible_to
from app.auth.deps import require_moderator, require_observer
from app.capture_contracts import AnimalDetails
from app.deps import get_conn
from app.ids import uuid7
from app.names import MAX_PER_PERSON, name_key, removed_keys, suggested_names
from app.ratelimit import check, name_limit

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
    return {"names": (await suggested_names(conn, [individual_id], viewer)).get(individual_id, [])}


@router.post("/dogs/{individual_id}/names", status_code=201)
async def suggest(individual_id: UUID, body: NameIn,
                  observer_id: UUID = Depends(require_observer), conn=Depends(get_conn)):
    """Suggest a name. It is shown as a suggestion; it does not name the animal."""
    if not any(ch.isalpha() for ch in body.name):
        raise HTTPException(422, "A name needs at least one letter.")
    await check(conn, f"name:obs:{observer_id}", name_limit())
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
            "SELECT name FROM individual_names WHERE individual_id=$1 AND proposed_by=$2 AND status='proposed'",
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
            "SELECT id, name FROM individual_names WHERE individual_id=$1 AND status='proposed' "
            "AND ($2::uuid IS NULL OR proposed_by=$2)", individual_id, only)
        ids = [r["id"] for r in rows if name_key(r["name"]) == name_key(name)]
        if not ids:
            raise HTTPException(404, "no such suggestion")
        await conn.execute(
            "UPDATE individual_names SET status='rejected', resolved_by=$2, resolved_at=now() WHERE id=ANY($1::uuid[])",
            ids, by)
    return await _names(conn, individual_id, by)


@router.post("/dogs/{individual_id}/names/withdraw")
async def withdraw(individual_id: UUID, body: NameIn,
                   observer_id: UUID = Depends(require_observer), conn=Depends(get_conn)):
    """Take back your own suggestion. Anyone else's of the same name stays."""
    return await _reject(conn, individual_id, body.name, observer_id, only=observer_id)


@router.post("/dogs/{individual_id}/names/remove")
async def remove(individual_id: UUID, body: NameIn,
                 moderator_id: UUID = Depends(require_moderator), conn=Depends(get_conn)):
    """A moderator takes a name off an animal, whoever suggested it."""
    result = await _reject(conn, individual_id, body.name, moderator_id, only=None)
    logger.info("moderator=%s removed a suggested name from individual=%s", moderator_id, individual_id)
    return result
