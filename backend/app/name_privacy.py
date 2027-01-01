"""Hiding your name from other people.

Anyone signed in can see who logged a sighting. Someone who would rather not
be named turns `observers.name_hidden` on, and every surface other people see
says "someone" instead, for what they logged before as much as after.

`shown_name` is the one rule, in SQL so that a hidden name never leaves the
database on its way to another person's screen. **Anything that shows one
person's name to another reads it through here**, not from
`observers.display_name`. The exceptions are the moderator views (reports, the
held queue, the observer list, the audit log), which keep the name: a
moderator has to know whose upload they are ruling on. Moderators using the
ordinary map and dog pages see what everyone else does.

It hides the name, not the sighting, the photo or the note, and it does not
stop anyone blocking or reporting. Someone hidden is still counted: a dog
logged by three people says three.

A daily @nammaindies post credits a handle in public, so nothing of theirs is
offered or posted while the name is hidden (app/social.py).
"""
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.auth.deps import require_observer
from app.deps import get_conn

router = APIRouter()

# What stands in for a name where one has to be said. On the map it is sent in
# place of the name rather than leaving it empty, because installed apps offer
# "report" and "block" only on a sighting that names somebody.
SOMEONE = "someone"


def shown_name(alias: str = "o") -> str:
    """SQL for the name other people may see for this `observers` row; NULL
    when they have hidden it."""
    return f"CASE WHEN {alias}.name_hidden THEN NULL ELSE {alias}.display_name END"


class NameHidden(BaseModel):
    hidden: bool


@router.put("/me/name-hidden")
async def set_name_hidden(body: NameHidden, observer_id: UUID = Depends(require_observer),
                          conn=Depends(get_conn)):
    await conn.execute("UPDATE observers SET name_hidden=$2, updated_at=now() WHERE id=$1",
                       observer_id, body.hidden)
    return {"name_hidden": body.hidden}
