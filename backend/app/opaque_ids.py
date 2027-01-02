"""Ids for other people's things that do not say when they were made.

Ids here are uuid7: the first 48 bits are the moment the row was written, to
the millisecond. For a sighting that is the upload, usually seconds after the
photo. So a view that gives someone else's sighting a day and no time cannot
send its id as it is.

`seal` turns an id into another one that gives nothing away: one AES block,
keyed from the session secret. It is still shaped like a UUID, so installed
apps carry it back unchanged when they block, report or answer. It is the same
every time, so a list keeps its keys from one load to the next.

A request may bring either kind: a sealed one from a pin, or a plain one for
the caller's own things, from a moderator's queue, or from a page opened before
this existed. `either` gives both readings of an id, and the row that exists
says which it was.
"""
import hashlib
from uuid import UUID

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from app.config import settings


def _cipher() -> Cipher:
    # ECB is right only because the message is exactly one block and is an id,
    # which is never repeated for two different things.
    key = hashlib.sha256(b"opaque-id:" + settings.session_secret.encode()).digest()
    return Cipher(algorithms.AES(key), modes.ECB())


def seal(real: UUID) -> UUID:
    return UUID(bytes=_cipher().encryptor().update(real.bytes))


def unseal(shown: UUID) -> UUID:
    return UUID(bytes=_cipher().decryptor().update(shown.bytes))


def either(given: UUID) -> list[UUID]:
    """What an id in a request could stand for. At most one of them exists."""
    return [given, unseal(given)]


async def real_sighting(conn, given: UUID) -> UUID:
    """The sighting a request means; the id as given when there is none, so
    the caller's own "no such sighting" answers as it always did."""
    return await conn.fetchval("SELECT id FROM sightings WHERE id = ANY($1::uuid[])", either(given)) or given
