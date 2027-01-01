"""Names people suggest for an animal, before any of them is its name.

`individual_names` (migration 0012) is a log: one row per claim, never
overwritten. This module reads and appends the `proposed` ones. What turns a
suggestion into the animal's name is deliberately not here: it is meant to
follow from presence rather than from being first or most popular (#4, #55,
#56), and that rule is not decided. Until it is, nothing writes an `active`
row or `individuals.name`, and the animal keeps its number. The rule can be
added later from what is kept: who suggested what, when, and their sightings.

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
        WHERE n.individual_id = ANY($1::uuid[]) AND n.status = 'proposed'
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


async def removed_keys(conn, ids: list[UUID]) -> dict[UUID, set[str]]:
    """Names a moderator took off each animal."""
    out: dict[UUID, set[str]] = {}
    for r in await conn.fetch(
            "SELECT individual_id, name FROM individual_names WHERE individual_id = ANY($1::uuid[]) "
            "AND status = 'rejected' AND resolved_by IS DISTINCT FROM proposed_by", ids):
        out.setdefault(r["individual_id"], set()).add(name_key(r["name"]))
    return out
