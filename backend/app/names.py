"""Names people suggest for an animal, and who settles which one is theirs.

`individual_names` (migration 0012) is a log: one row per claim, never
overwritten. Anyone who has logged an animal may suggest; that starts
something and decides nothing.

WHO SETTLES IT
--------------
The person who knows the animal best (#4, #56): whoever has logged it in the
most different weeks, then on the most different days. Time spent, not
uploads, because forty photographs in one afternoon say nothing about knowing
a dog. It is worked out per animal on each read and never stored, so nobody
carries it to a street they have never been to, and it passes by itself to
someone who comes to know the animal better.

Nobody holds it on one week's acquaintance (`MIN_WEEKS`), and a tie is
nobody's: then a moderator may choose. Only whoever holds it may change a
settled name, which is what "later changes need their okay" comes to.

The chosen row becomes `active` and `individuals.name` caches it. The name it
replaces becomes `superseded`, and is still listed as something people call
the animal.

WHOSE SUGGESTIONS SHOW
----------------------
Only those of someone with a sighting of this animal that the viewer could
see: the same `countable_sighting` and `visible_to` rules as the card. So a
name leaves with the sighting it rests on, with a ban, with an account being
deleted, and between two people where one has blocked the other.

Suggestions are listed oldest first. Not most-suggested first, which would be
a vote, and would read as one.

TAKING ONE DOWN
---------------
Nothing is deleted. Withdrawing your own marks it `rejected`, resolved by you,
and you may suggest it again. A moderator's removal is `rejected`, resolved by
someone else, and that name stays off that animal whoever suggests it next,
including through the "known name" on a later upload.
"""
import unicodedata
from uuid import UUID

from app.aggregates import countable_sighting, visible_to
from app.name_privacy import shown_name

# Open suggestions one person may have on one animal: a dog with two or three
# names is ordinary, a list of ten from one person is noise.
MAX_PER_PERSON = 3

# Different weeks someone must have logged an animal in before it is theirs to
# name.
MIN_WEEKS = 2

# Claims that stand: a name that was settled once and replaced is still one.
OPEN = "('proposed','superseded')"


def name_key(name: str) -> str:
    """Two spellings that differ only in case or spacing are one name."""
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


async def suggested_names(conn, ids: list[UUID], viewer: UUID) -> dict[UUID, list[dict]]:
    if not ids:
        return {}
    rows = await conn.fetch(
        f"""
        SELECT n.individual_id, n.name, n.proposed_by, {shown_name()} AS shown, i.name AS settled
        FROM individual_names n
        JOIN individuals i ON i.id = n.individual_id
        JOIN observers o ON o.id = n.proposed_by
        WHERE n.individual_id = ANY($1::uuid[]) AND n.status IN {OPEN}
          AND EXISTS (SELECT 1 FROM sightings s
                      WHERE s.individual_id = n.individual_id AND s.observer_id = n.proposed_by
                        AND {countable_sighting()} AND {visible_to('$2')})
        ORDER BY n.created_at, n.id
        """, ids, viewer)
    if not rows:
        return {}
    removed = await removed_keys(conn, ids)
    found: dict[UUID, dict[str, dict]] = {}
    for r in rows:
        key = name_key(r["name"])
        if key in removed.get(r["individual_id"], ()) or (r["settled"] and key == name_key(r["settled"])):
            continue
        entry = found.setdefault(r["individual_id"], {}).setdefault(
            key, {"name": r["name"], "mine": False, "people": set(), "by": []})
        if r["proposed_by"] in entry["people"]:
            continue
        entry["people"].add(r["proposed_by"])
        if r["proposed_by"] == viewer:
            entry["mine"] = True
        elif r["shown"]:
            entry["by"].append(r["shown"])
    return {iid: [{**e, "people": len(e["people"])} for e in names.values()] for iid, names in found.items()}


async def best_known_by(conn, individual_id: UUID) -> UUID | None:
    """The one person who knows this animal best, if there is one.

    The same for every viewer, so it does not look at blocks: who may name an
    animal cannot depend on who is asking. A rough date ("summer 2023") is
    stored as the middle of its period, which is no day anyone was there, so
    it counts towards neither weeks nor days.
    """
    local = "(s.captured_at AT TIME ZONE 'Asia/Kolkata')"
    top = await conn.fetch(
        f"""SELECT s.observer_id, count(DISTINCT date_trunc('week', {local})) AS weeks,
                   count(DISTINCT {local}::date) AS days
            FROM sightings s WHERE s.individual_id = $1 AND {countable_sighting()}
              AND s.date_precision IN ('exact','day')
            GROUP BY s.observer_id ORDER BY weeks DESC, days DESC LIMIT 2""", individual_id)
    if not top or top[0]["weeks"] < MIN_WEEKS:
        return None
    if len(top) == 2 and (top[0]["weeks"], top[0]["days"]) == (top[1]["weeks"], top[1]["days"]):
        return None
    return top[0]["observer_id"]


async def naming(conn, individual_id: UUID, viewer: UUID) -> dict:
    """What this viewer may do about the animal's name. Who knows it best is
    not named to anyone else: that would say who is where, week after week."""
    moderator = bool(await conn.fetchval(
        "SELECT trust_tier = 'moderator' AND NOT store_reviewer FROM observers WHERE id = $1", viewer))
    best = await best_known_by(conn, individual_id)
    return {"can_remove_names": moderator,
            "settles_name": "knows_best" if best == viewer
            else "moderator" if best is None and moderator else None}


async def removed_keys(conn, ids: list[UUID]) -> dict[UUID, set[str]]:
    """Names a moderator took off each animal."""
    out: dict[UUID, set[str]] = {}
    for r in await conn.fetch(
            "SELECT individual_id, name FROM individual_names WHERE individual_id = ANY($1::uuid[]) "
            "AND status = 'rejected' AND resolved_by IS DISTINCT FROM proposed_by", ids):
        out.setdefault(r["individual_id"], set()).add(name_key(r["name"]))
    return out
