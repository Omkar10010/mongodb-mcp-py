"""Integration test fixtures.

Requires a running Docker daemon. If Docker isn't reachable (e.g. local
Windows dev where Docker Desktop isn't running) the ``mongo_container``
fixture calls ``pytest.skip`` so the whole integration suite is skipped
cleanly rather than failing with an opaque connection error.

CI runs these on Linux where Docker is present.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest


@pytest.fixture(scope="session")
def mongo_container() -> Iterator[Any]:
    """Start a MongoDB container for the duration of the test session.

    Pinned image so CI runs and local runs see the same Mongo version. The
    container's default credentials (test/test) and ``test`` database are
    fine for our purposes — the tests only read default DB names.
    """
    pytest.importorskip("testcontainers.mongodb")
    from testcontainers.mongodb import MongoDbContainer

    # Construction of MongoDbContainer / its internal Docker client AND .start()
    # can both raise DockerException when the daemon is unreachable, so wrap
    # the whole setup in one try/except.
    try:
        container = MongoDbContainer("mongo:7.0")
        container.start()
    except Exception as exc:  # noqa: BLE001 — any failure here is "Docker not usable"
        pytest.skip(f"Could not start MongoDB testcontainer (Docker reachable?): {exc}")

    try:
        yield container
    finally:
        try:
            container.stop()
        except Exception:  # noqa: BLE001 — teardown is best-effort
            pass


@pytest.fixture(scope="session")
def seeded_mongo_url(mongo_container: Any) -> Iterator[str]:
    """Mongo with a small read-only dataset in the ``test`` database.

    Seeded once per session; tests assume the data exists. Teardown drops
    the whole DB so re-runs don't accumulate duplicate-index errors.

    Schema (loose):

      * ``test.users`` — 3 docs with ``name`` (str) and ``age`` (int), plus
        sparse ``email`` (str) and ``active`` (bool); unique-sparse index on
        ``email``.
      * ``test.events`` — 2 docs with a ``type`` field.
    """
    from pymongo import MongoClient

    url = mongo_container.get_connection_url()
    client = MongoClient(url)
    try:
        db = client["test"]
        db["users"].insert_many(
            [
                {"name": "alice", "age": 30, "email": "a@x.com"},
                {"name": "bob", "age": 25, "active": True},
                {"name": "carol", "age": 28, "email": "c@x.com"},
            ]
        )
        db["events"].insert_many(
            [{"type": "login"}, {"type": "logout"}]
        )
        db["users"].create_index("email", unique=True, sparse=True)
        yield url
    finally:
        try:
            client.drop_database("test")
        finally:
            client.close()
