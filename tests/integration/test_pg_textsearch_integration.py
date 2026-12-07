"""Integration tests for the pg_textsearch module against a real PostgreSQL.

Two tests run everywhere: they prove the catalog SQL is valid and that the
module degrades cleanly when the extension is absent (CI images do not ship
pg_textsearch). The end-to-end test needs the extension and is skipped
otherwise. To run it, point ``MCPG_TEST_DATABASE_URL`` at a database on a
server where ``pg_textsearch`` is in ``shared_preload_libraries`` (PostgreSQL
17+; pg_textsearch 1.6.0 adds PostgreSQL 19) and the connecting role may
``CREATE EXTENSION``::

    MCPG_TEST_DATABASE_URL=postgresql://... uv run pytest tests/integration/test_pg_textsearch_integration.py -v

The expectations below were first established by hand against pg_textsearch
1.6.0 on PostgreSQL 19.0; see ``docs/pg_textsearch.md``.
"""

from __future__ import annotations

import psycopg
import pytest

from mcpg.database import Database
from mcpg.pg_textsearch import (
    _LIST_INDEXES_SQL,
    TextSearchError,
    create_textsearch_index,
    get_textsearch_index_metadata,
    get_textsearch_index_stats,
    get_textsearch_status,
    list_textsearch_indexes,
    maintain_textsearch_index,
    textsearch_run,
)

_SCHEMA = "mcpg_textsearch_it"
_RUN = {"schema": _SCHEMA, "table": "docs", "column": "body", "index": "docs_bm25"}


async def _exists(database: Database, sql: str) -> bool:
    return bool(await database.driver().execute_query(sql, force_readonly=True))


async def _installed(database: Database) -> bool:
    return await _exists(database, "SELECT 1 FROM pg_extension WHERE extname = 'pg_textsearch'")


async def _available(database: Database) -> bool:
    return await _exists(database, "SELECT 1 FROM pg_available_extensions WHERE name = 'pg_textsearch'")


async def test_catalog_queries_are_valid_sql_without_the_extension(connected_database: Database) -> None:
    if await _installed(connected_database):
        pytest.skip("pg_textsearch is installed here; the end-to-end test covers this")

    driver = connected_database.driver()
    # The extension is absent, so the module short-circuits...
    assert await list_textsearch_indexes(driver) == []
    status = await get_textsearch_status(driver)
    assert status.installed is False
    assert status.notes  # says what is missing
    with pytest.raises(TextSearchError, match="not installed"):
        await get_textsearch_index_metadata(driver, "public", "nope")

    # ...so run the catalog SELECT directly: it only reads pg_index / pg_class /
    # pg_am and must parse and execute on any PostgreSQL.
    rows = await driver.execute_query(_LIST_INDEXES_SQL, force_readonly=True)
    assert isinstance(rows, list)


async def test_ddl_search_and_maintenance_refuse_politely_without_the_extension(
    connected_database: Database,
) -> None:
    if await _installed(connected_database):
        pytest.skip("pg_textsearch is installed here; the end-to-end test covers this")
    driver = connected_database.driver()

    with pytest.raises(TextSearchError, match="not installed"):
        await create_textsearch_index(
            connected_database,
            schema="public",
            table="t",
            column="c",
            index="i",
            text_config="english",
            concurrently=False,
        )
    with pytest.raises(TextSearchError, match="not installed"):
        await textsearch_run(driver, schema="public", table="t", column="c", index="i", query="q")
    with pytest.raises(TextSearchError, match="not installed"):
        await maintain_textsearch_index(driver, schema="public", index="i", action="compact")


async def _setup_extension_and_schema(database: Database) -> None:
    if not await _available(database):
        pytest.skip("pg_textsearch is not available on this server")
    try:
        await database.run_unmanaged("CREATE EXTENSION IF NOT EXISTS pg_textsearch")
    except psycopg.Error as exc:
        # Without shared_preload_libraries this fails with "library not loaded".
        pytest.skip(f"cannot create the pg_textsearch extension here: {exc}")
    await database.run_unmanaged(f"DROP SCHEMA IF EXISTS {_SCHEMA} CASCADE")
    await database.run_unmanaged(f"CREATE SCHEMA {_SCHEMA}")
    await database.run_unmanaged(f"CREATE TABLE {_SCHEMA}.docs (id int PRIMARY KEY, body text)")
    await database.run_unmanaged(
        f"INSERT INTO {_SCHEMA}.docs VALUES "
        "(1, 'neonatal jaundice is common in newborn infants'),"
        "(2, 'adult liver disease and jaundice in cirrhosis'),"
        "(3, 'cardiac surgery outcomes in elderly patients'),"
        "(4, 'the quick brown fox jumps over the lazy dog')"
    )


async def test_the_extension_enforces_what_the_tools_validate(connected_database: Database) -> None:
    """Facts established by hand against 1.6.0 that the tool validation mirrors."""
    await _setup_extension_and_schema(connected_database)
    try:
        for with_clause, fragment in [
            ("", "text_config"),  # text_config is required
            ("WITH (text_config='english', k1=0.05)", "k1"),  # k1 lower bound 0.1
            ("WITH (text_config='english', k1=10.5)", "k1"),  # k1 upper bound 10
            ("WITH (text_config='english', b=1.5)", "b"),  # b upper bound 1
            ("WITH (text_config='english', nonsense=1)", "nonsense"),  # unknown option
        ]:
            with pytest.raises(psycopg.Error, match=fragment):
                await connected_database.run_unmanaged(
                    f"CREATE INDEX bad ON {_SCHEMA}.docs USING bm25 (body) {with_clause}"
                )
        with pytest.raises(psycopg.Error, match="multicolumn"):
            await connected_database.run_unmanaged(
                f"CREATE INDEX bad ON {_SCHEMA}.docs USING bm25 (body, id) WITH (text_config='english')"
            )
    finally:
        await connected_database.run_unmanaged(f"DROP SCHEMA IF EXISTS {_SCHEMA} CASCADE")


async def test_end_to_end_with_the_extension(connected_database: Database) -> None:
    """Create, list, inspect, search and maintain a BM25 index (needs pg_textsearch)."""
    await _setup_extension_and_schema(connected_database)
    driver = connected_database.driver()
    try:
        status = await get_textsearch_status(driver)
        assert (status.installed, status.available, status.preloaded) == (True, True, True)
        assert status.library_version == status.version

        created = await create_textsearch_index(
            connected_database,
            schema=_SCHEMA,
            table="docs",
            column="body",
            index="docs_bm25",
            text_config="english",
            k1=1.5,
            b=0.5,
        )
        assert created.create_sql.startswith("CREATE INDEX CONCURRENTLY")

        listed = [i for i in await list_textsearch_indexes(driver) if i.schema == _SCHEMA]
        assert [i.index for i in listed] == ["docs_bm25"]
        info = await get_textsearch_index_metadata(driver, _SCHEMA, "docs_bm25")
        assert (info.table, info.columns, info.text_config) == ("docs", ["body"], "english")
        assert (info.k1, info.b) == (1.5, 0.5)
        assert info.definition is not None and "bm25" in info.definition

        # Ranking: only matching documents, best first, score = -distance > 0.
        ranked = await textsearch_run(driver, **_RUN, query="jaundice", columns=["id"])
        assert {h.row["id"] for h in ranked.hits} == {1, 2}
        assert all(h.score > 0 for h in ranked.hits)
        assert [h.score for h in ranked.hits] == sorted((h.score for h in ranked.hits), reverse=True)

        # Filter + rank; the filter's config defaults to the index's own.
        filtered = await textsearch_run(driver, **_RUN, query="jaundice", tsquery="jaundice & neonatal", columns=["id"])
        assert filtered.text_config == "english"
        assert filtered.effective_tsquery == "'jaundic' & 'neonat'"
        assert [h.row["id"] for h in filtered.hits] == [1]

        # Phrase, prefix and negation go through the same path.
        phrase = await textsearch_run(
            driver,
            **_RUN,
            query="liver",
            tsquery='"liver disease" -fox',
            tsquery_mode="websearch_to_tsquery",
            columns=["id"],
        )
        assert [h.row["id"] for h in phrase.hits] == [2]
        prefix = await textsearch_run(driver, **_RUN, query="jaundice", tsquery="jaund:*", columns=["id"])
        assert {h.row["id"] for h in prefix.hits} == {1, 2}

        # A wrong index name is a clear typed error, not a driver traceback.
        with pytest.raises(TextSearchError, match="no pg_textsearch"):
            await textsearch_run(driver, **{**_RUN, "index": "nope"}, query="jaundice")

        # Stats + maintenance.
        stats = await get_textsearch_index_stats(driver, _SCHEMA, "docs_bm25")
        assert stats.total_docs == 4
        assert (stats.k1, stats.b) == (1.5, 0.5)
        assert stats.size_bytes and stats.size_bytes > 0
        assert len(stats.level_counts) >= 1
        assert "Corpus Statistics" in stats.summary
        for action in ("spill", "compact", "merge"):
            done = await maintain_textsearch_index(driver, schema=_SCHEMA, index="docs_bm25", action=action)
            assert done.action == action
        with pytest.raises(TextSearchError, match="not a pg_textsearch"):
            await maintain_textsearch_index(driver, schema=_SCHEMA, index="docs_pkey", action="compact")
    finally:
        await connected_database.run_unmanaged(f"DROP SCHEMA IF EXISTS {_SCHEMA} CASCADE")
