"""Reading sealed ids back in tests.

Other people's sightings go out under sealed ids (app/opaque_ids.py). A test
that asks "is this sighting on the map?" by its stored id would find nothing
either way, and one that asks "is it gone?" would pass for the wrong reason. So
tests about what is shown, rather than how it is named, read through here.
"""
import time
from uuid import UUID

from app.opaque_ids import unseal

_DAY_MS = 86_400_000


def real_ids(value):
    """A response body with every sealed id turned back into the stored one."""
    if isinstance(value, dict):
        return {k: real_ids(v) for k, v in value.items()}
    if isinstance(value, list):
        return [real_ids(v) for v in value]
    if isinstance(value, str) and len(value) == 36:
        try:
            given = UUID(value)
        except ValueError:
            return value
        # Ids made by this run carry today's date; a sealed one is noise.
        if abs((given.int >> 80) - time.time() * 1000) > _DAY_MS:
            return str(unseal(given))
    return value
