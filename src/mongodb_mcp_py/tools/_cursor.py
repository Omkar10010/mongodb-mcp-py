"""Cursor result collection with AC-S05 caps.

``find`` and ``aggregate`` both iterate a cursor while respecting two
caps from the Session:

  * ``max_documents_per_query`` — how many documents can be returned.
  * ``max_response_bytes`` — total encoded byte budget for the result.

Both caps are independent — whichever fires first wins. The byte cap is
measured against the bson Extended JSON encoding (the wrapper's wire
format) so the cap reflects what actually leaves the server.

The helper returns ``(docs, truncated)`` where ``truncated`` is True if
iteration stopped because of a cap. There's a small over-approximation:
if the cursor's true length equals the doc cap exactly, ``truncated`` may
still be ``True``. Callers can request ``cap + 1`` from Mongo's own limit
to disambiguate (the helper's per-iteration check then catches the
overflow doc instead of letting Mongo silently drop it).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from mongodb_mcp_py.security import to_extended_json


def collect_capped(
    cursor: Iterable[Any],
    *,
    doc_cap: int,
    byte_cap: int,
) -> tuple[list[Any], bool]:
    """Iterate ``cursor``, accumulating docs under both caps."""
    docs: list[Any] = []
    # Track the running encoded size of the list `[doc1, doc2, ...]`. Two
    # bytes for the surrounding brackets; each appended doc adds its own
    # length plus the two-byte ", " separator (skipped for the first doc).
    running_size = 2
    truncated = False
    for i, doc in enumerate(cursor):
        if i >= doc_cap:
            truncated = True
            break
        encoded_len = len(to_extended_json(doc))
        addition = encoded_len + (2 if docs else 0)
        if running_size + addition > byte_cap:
            truncated = True
            break
        docs.append(doc)
        running_size += addition
    return docs, truncated
