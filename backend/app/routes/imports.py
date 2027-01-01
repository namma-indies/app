"""Which of these old photos has this person already added?

A bulk add names each photo after its own bytes (`import-<sha256>`) and sends
that as the upload's `client_token`, so the same photo picked again is the same
upload: the intake answers with the sighting it already made. That is enough to
be correct, but only after the whole photo has crossed the network. This asks
first, so picking the same album twice on a slow connection costs one small
request.

Scoped to the caller. Whether somebody else holds a photo is not answered.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, StringConstraints

from app.auth.deps import require_observer
from app.deps import get_conn

router = APIRouter()


class Tokens(BaseModel):
    tokens: list[Annotated[str, StringConstraints(max_length=200)]] = Field(max_length=200)


@router.post("/imports/known")
async def known_imports(body: Tokens, observer_id: UUID = Depends(require_observer), conn=Depends(get_conn)):
    # captures alone covers both doors: a /sighting upload gets a capture row
    # with the same token (migration 0015), and deleting an upload deletes it.
    rows = await conn.fetch(
        "SELECT client_token FROM captures WHERE observer_id=$1 AND client_token = ANY($2::text[])",
        observer_id, body.tokens)
    return {"known": [r["client_token"] for r in rows]}
