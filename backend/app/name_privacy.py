"""What other people are shown as your name.

Anyone signed in can see who logged a sighting. The name they see is the one
the person chose (`observers.public_name`), or failing that the one they typed
when they joined. It is never any part of an email address: an account made by
email is filed under the part before the @, and testers were told to type
their whole address as their name, so until someone in either group chooses a
name they are "someone". So is anyone who hides their name (`name_hidden`),
for what they logged before as much as after.

`shown_name` is the one rule, in SQL so that a withheld name never leaves the
database on its way to another person's screen. **Anything that shows one
person's name to another reads it through here**, not from
`observers.display_name`. Moderator views (reports, the held queue, the
observer list, the audit log) use `staff_name`, which withholds nothing: a
moderator has to know whose upload they are ruling on. Moderators using the
ordinary map and dog pages see what everyone else does.

It withholds the name, not the sighting, the photo or the note, and it does
not stop anyone blocking or reporting. Someone without a shown name is still
counted: a dog logged by three people says three.

A daily @nammaindies post credits a handle in public, so nothing of theirs is
offered or posted while the name is hidden (app/social.py).
"""
import re
import unicodedata
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth.deps import require_observer
from app.deps import get_conn
from app.ratelimit import Limit, check

router = APIRouter()

# What stands in for a name where one has to be said. On the map it is sent in
# place of the name rather than leaving it empty, because installed apps offer
# "report" and "block" only on a sighting that names somebody.
SOMEONE = "someone"

MAX_NAME = 40  # also a CHECK on the column (migration 0053)
# Enough to fix a typo and change your mind, not to be a new person each hour.
NAME_CHANGES = Limit(10, 86400)
_ADDRESS = re.compile(r"\S@\S")


def shown_name(alias: str = "o") -> str:
    """SQL for the name other people may see for this `observers` row; NULL
    when there is none they may."""
    o = alias
    return (f"CASE WHEN {o}.name_hidden THEN NULL"
            f" WHEN {o}.public_name IS NOT NULL THEN {o}.public_name"
            f" WHEN {o}.display_name ~ '[^[:space:]]@[^[:space:]]' THEN NULL"
            # Only where sign-in wrote it: someone who typed "asha" and later
            # proved asha@... chose that name.
            f" WHEN {o}.created_via = 'email' AND lower(btrim({o}.display_name)) = lower(split_part({o}.email, '@', 1))"
            f" THEN NULL ELSE {o}.display_name END")


def staff_name(alias: str = "o") -> str:
    """SQL for the name a moderator sees: what they chose, or how they joined."""
    return f"COALESCE({alias}.public_name, {alias}.display_name)"


class NameHidden(BaseModel):
    hidden: bool


class PublicName(BaseModel):
    name: str


@router.put("/me/name-hidden")
async def set_name_hidden(body: NameHidden, observer_id: UUID = Depends(require_observer),
                          conn=Depends(get_conn)):
    await conn.execute("UPDATE observers SET name_hidden=$2, updated_at=now() WHERE id=$1",
                       observer_id, body.hidden)
    return {"name_hidden": body.hidden}


@router.put("/me/name")
async def set_public_name(body: PublicName, observer_id: UUID = Depends(require_observer),
                          conn=Depends(get_conn)):
    # Invisible and direction-changing characters go: they can only make a
    # name look like something it isn't. Joiners stay, Indian scripts need them.
    name = "".join(c for c in unicodedata.normalize("NFC", body.name)
                   if c in "\u200c\u200d" or c.isspace() or unicodedata.category(c)[0] != "C")
    name = " ".join(name.split())
    if not any(c.isalnum() for c in name):
        raise HTTPException(422, "Type a name.")
    if len(name) > MAX_NAME:
        raise HTTPException(422, f"Keep it to {MAX_NAME} characters.")
    if _ADDRESS.search(name):
        raise HTTPException(422, "Other people see this, so don't use an email address.")
    await check(conn, f"name:obs:{observer_id}", NAME_CHANGES)
    await conn.execute("UPDATE observers SET public_name=$2, updated_at=now() WHERE id=$1", observer_id, name)
    return {"public_name": name}
