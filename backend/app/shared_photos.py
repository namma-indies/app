"""Links to other people's photographs that say nothing about the sighting.

A photo in the store is filed under its sighting's id, so a signed link to it
spells that id out. That undoes what an animal's page withholds: the id is on
the map's pin too, which has the time and the grid cell, and ids are made in
time order (uuid7), so it gives the upload time by itself. The store also
answers with a Last-Modified header, which is the same time again.

So where a surface gives someone else's sighting a day and nothing finer, its
photo is served from here. The link is the thumbnail's key and an expiry,
encrypted, and the answer carries no date. Your own photos keep their direct
links: you already know when and where you took them.

The encryption is deterministic (AES-SIV) so that a link stays the same for an
hour and a browser can reuse what it has. Nothing may hand these out next to a
sighting's id, or the two can be paired up again.

WHAT THIS CANNOT DO
-------------------
Both the map and an animal's page show the picture itself. Someone who
compares the pictures, by eye or by their bytes, can still tell which pin is
which animal. Only what the map says about a pin decides what that gives away.
"""
import asyncio
import base64
import hashlib
import time

from botocore.exceptions import ClientError
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESSIV
from fastapi import APIRouter, Depends, HTTPException, Response

from app.config import settings
from app.deps import get_storage
from app.photos import thumb_key
from app.storage.s3 import S3Storage

router = APIRouter()

_HOUR = 3600
# Enough for a screenful at once, few enough that one long list cannot hold
# the whole box.
_reads = asyncio.Semaphore(16)


def _cipher() -> AESSIV:
    return AESSIV(hashlib.sha512(b"shared-photo:" + settings.session_secret.encode()).digest())


def link(s3_key: str, now: float | None = None) -> str:
    """An opaque link to this photo's thumbnail, good for one to two hours.

    Absolute, because the phone apps load pictures from wherever a link says
    and do not share an origin with the API."""
    expires = (int(time.time() if now is None else now) // _HOUR + 2) * _HOUR
    sealed = _cipher().encrypt(f"{expires}:{thumb_key(s3_key)}".encode(), None)
    token = base64.urlsafe_b64encode(sealed).rstrip(b"=").decode()
    return f"{settings.public_base_url.rstrip('/')}/shared-photo/{token}"


def _open(token: str) -> str | None:
    try:
        sealed = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        expires, _, key = _cipher().decrypt(sealed, None).decode().partition(":")
    except (InvalidTag, ValueError):
        return None
    return key if int(expires) > time.time() else None


async def thumb_urls(storage: S3Storage, photos: list[tuple[str, bool]]) -> list[str]:
    """Thumbnail links for (s3_key, mine) pairs, in order: a direct one for
    the viewer's own photo, an opaque one for anybody else's."""
    own = iter(await storage.urls([thumb_key(key) for key, mine in photos if mine]))
    return [next(own) if mine else link(key) for key, mine in photos]


# No session: an <img> in the phone apps does not send one. Holding the link
# is the permission, as it is with the store's own signed links.
@router.get("/shared-photo/{token}")
async def shared_photo(token: str, storage: S3Storage = Depends(get_storage)):
    key = _open(token)
    if key is None:
        raise HTTPException(404, "no such photo")
    try:
        async with _reads:
            data = await storage.get(key)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404", "NotFound", "AccessDenied"):
            # AccessDenied is how S3 says "missing" to an identity that may not list.
            raise HTTPException(404, "no such photo") from exc
        raise
    return Response(data, media_type="image/jpeg" if key.endswith((".jpg", ".jpeg")) else "image/webp",
                    headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"})
