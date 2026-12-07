"""Integration tests for the pg_textsearch module against a real PostgreSQL.

Two tests run everywhere: they prove the catalog SQL is valid and that the
module degrades cleanly when the extension is absent (CI images do not ship
pg_textsearch). The rest need the extension and are skipped otherwise. To run
them, point ``MCPG_TEST_DATABASE_URL`` at a database on a server where
``pg_textsearch`` is in ``shared_preload_libraries`` (PostgreSQL 17+;
pg_textsearch 1.6.0 adds PostgreSQL 19) and the connecting role may
``CREATE EXTENSION``::

    MCPG_TEST_DATABASE_URL=postgresql://... uv run pytest tests/integration/test_pg_textsearch_integration.py -v

Each test works in its own uniquely named schema, so it can never drop or
alter objects that already exist in the target database.

The expectations below were first established by hand against pg_textsearch
1.6.0 on PostgreSQL 19.0; see ``docs/pg_textsearch.md``.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import AsyncIterator
from typing import Any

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
    hybrid_textsearch_vector_search,
    list_textsearch_indexes,
    maintain_textsearch_index,
    textsearch_run,
)


async def _exists(database: Database, sql: str) -> bool:
    return bool(await database.driver().execute_query(sql, force_readonly=True))


async def _installed(database: Database) -> bool:
    return await _exists(database, "SELECT 1 FROM pg_extension WHERE extname = 'pg_textsearch'")


async def _available(database: Database) -> bool:
    return await _exists(database, "SELECT 1 FROM pg_available_extensions WHERE name = 'pg_textsearch'")


async def test_catalog_queries_are_valid_sql_without_the_extension(connected_database: Database) -> None:
    if await _installed(connected_database):
        pytest.skip("pg_textsearch is installed here; the end-to-end tests cover this")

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
        pytest.skip("pg_textsearch is installed here; the end-to-end tests cover this")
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


@pytest.fixture
async def docs_schema(connected_database: Database) -> AsyncIterator[str]:
    """A uniquely named schema holding a small ``docs`` table; dropped afterwards.

    Skips when the extension cannot be used here. The schema name is random, so
    this can never touch objects that already exist in the database.
    """
    database = connected_database
    if not await _available(database):
        pytest.skip("pg_textsearch is not available on this server")
    # Remember what this fixture installs so teardown restores the database: otherwise a second run against the
    # same DSN would find the extension already present and skip the extension-absent tests.
    created_here = False
    if not await _installed(database):
        try:
            await database.run_unmanaged("CREATE EXTENSION pg_textsearch")
            created_here = True
        except psycopg.Error as exc:
            # Without shared_preload_libraries this fails with "library not loaded".
            pytest.skip(f"cannot create the pg_textsearch extension here: {exc}")
    schema = f"mcpg_ts_it_{uuid.uuid4().hex[:10]}"
    await database.run_unmanaged(f"CREATE SCHEMA {schema}")
    try:
        await database.run_unmanaged(f"CREATE TABLE {schema}.docs (id int PRIMARY KEY, body text)")
        await database.run_unmanaged(
            f"INSERT INTO {schema}.docs VALUES "
            "(1, 'neonatal jaundice is common in newborn infants'),"
            "(2, 'adult liver disease and jaundice in cirrhosis'),"
            "(3, 'cardiac surgery outcomes in elderly patients'),"
            "(4, 'the quick brown fox jumps over the lazy dog'),"
            "(5, NULL)"
        )
        yield schema
    finally:
        await database.run_unmanaged(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        if created_here:
            # Another test's objects may still depend on it; the next run will simply reuse it.
            with contextlib.suppress(psycopg.Error):
                await database.run_unmanaged("DROP EXTENSION IF EXISTS pg_textsearch")


def _run_args(schema: str, index: str = "docs_bm25") -> dict[str, Any]:
    return {"schema": schema, "table": "docs", "column": "body", "index": index}


async def test_the_extension_enforces_what_the_tools_validate(connected_database: Database, docs_schema: str) -> None:
    """Facts established by hand against 1.6.0 that the tool validation mirrors."""
    for with_clause, fragment in [
        ("", "text_config"),  # text_config is required
        ("WITH (text_config='english', k1=0.05)", "k1"),  # k1 lower bound 0.1
        ("WITH (text_config='english', k1=10.5)", "k1"),  # k1 upper bound 10
        ("WITH (text_config='english', b=1.5)", "b"),  # b upper bound 1
        ("WITH (text_config='english', nonsense=1)", "nonsense"),  # unknown option
    ]:
        with pytest.raises(psycopg.Error, match=fragment):
            await connected_database.run_unmanaged(
                f"CREATE INDEX bad ON {docs_schema}.docs USING bm25 (body) {with_clause}"
            )
    with pytest.raises(psycopg.Error, match="multicolumn"):
        await connected_database.run_unmanaged(
            f"CREATE INDEX bad ON {docs_schema}.docs USING bm25 (body, id) WITH (text_config='english')"
        )


async def test_end_to_end_with_the_extension(connected_database: Database, docs_schema: str) -> None:
    """Create, list, inspect, search and maintain a BM25 index (needs pg_textsearch)."""
    driver = connected_database.driver()
    status = await get_textsearch_status(driver)
    assert (status.installed, status.available, status.preloaded) == (True, True, True)
    assert status.library_version == status.version

    created = await create_textsearch_index(
        connected_database,
        schema=docs_schema,
        table="docs",
        column="body",
        index="docs_bm25",
        text_config="english",
        k1=1.5,
        b=0.5,
    )
    assert created.create_sql.startswith("CREATE INDEX CONCURRENTLY")
    assert created.table_schema == docs_schema

    listed = [i for i in await list_textsearch_indexes(driver) if i.table_schema == docs_schema]
    assert [i.index for i in listed] == ["docs_bm25"]
    info = await get_textsearch_index_metadata(driver, docs_schema, "docs_bm25")
    assert (info.table, info.columns, info.text_config) == ("docs", ["body"], "english")
    assert (info.k1, info.b) == (1.5, 0.5)
    assert info.definition is not None and "bm25" in info.definition

    # Ranking: only matching documents, best first, score = -distance > 0. The NULL
    # document yields a NULL distance and must not break the search.
    ranked = await textsearch_run(driver, **_run_args(docs_schema), query="jaundice", columns=["id"])
    assert {h.row["id"] for h in ranked.hits} == {1, 2}
    assert all(h.score > 0 for h in ranked.hits)
    assert [h.score for h in ranked.hits] == sorted((h.score for h in ranked.hits), reverse=True)

    # Filter + rank; the filter's config defaults to the index's own.
    filtered = await textsearch_run(
        driver, **_run_args(docs_schema), query="jaundice", tsquery="jaundice & neonatal", columns=["id"]
    )
    assert filtered.text_config == "english"
    assert filtered.effective_tsquery == "'jaundic' & 'neonat'"
    assert [h.row["id"] for h in filtered.hits] == [1]

    # Phrase, prefix and negation go through the same path.
    phrase = await textsearch_run(
        driver,
        **_run_args(docs_schema),
        query="liver",
        tsquery='"liver disease" -fox',
        tsquery_mode="websearch_to_tsquery",
        columns=["id"],
    )
    assert [h.row["id"] for h in phrase.hits] == [2]
    prefix = await textsearch_run(driver, **_run_args(docs_schema), query="jaundice", tsquery="jaund:*", columns=["id"])
    assert {h.row["id"] for h in prefix.hits} == {1, 2}

    # Typed errors, not driver tracebacks.
    with pytest.raises(TextSearchError, match="no pg_textsearch"):
        await textsearch_run(driver, **_run_args(docs_schema, "nope"), query="jaundice")
    with pytest.raises(TextSearchError, match="is on table 'docs', not 'other'"):
        await textsearch_run(driver, **{**_run_args(docs_schema), "table": "other"}, query="jaundice")
    with pytest.raises(TextSearchError, match="covers column"):
        await textsearch_run(driver, **{**_run_args(docs_schema), "column": "id"}, query="jaundice")

    # Stats + maintenance.
    stats = await get_textsearch_index_stats(driver, docs_schema, "docs_bm25")
    # Five rows, one NULL: the index does not count NULL documents (verified on 1.6.0).
    assert stats.total_docs == 4
    assert (stats.k1, stats.b) == (1.5, 0.5)
    assert stats.size_bytes and stats.size_bytes > 0
    assert len(stats.level_counts) >= 1
    assert "Corpus Statistics" in stats.summary
    for action in ("spill", "compact", "merge"):
        done = await maintain_textsearch_index(driver, schema=docs_schema, index="docs_bm25", action=action)
        assert (done.action, done.table_schema) == (action, docs_schema)
    with pytest.raises(TextSearchError, match="not a pg_textsearch"):
        await maintain_textsearch_index(driver, schema=docs_schema, index="docs_pkey", action="compact")


async def test_a_mixed_case_index_name_works_through_every_code_path(
    connected_database: Database, docs_schema: str
) -> None:
    """``schema.Docs_BM25`` fails on 1.6.0 (folded to lower case); each part must be quoted."""
    driver = connected_database.driver()
    await create_textsearch_index(
        connected_database,
        schema=docs_schema,
        table="docs",
        column="body",
        index="Docs_BM25",
        text_config="english",
        concurrently=False,
    )

    ranked = await textsearch_run(driver, **_run_args(docs_schema, "Docs_BM25"), query="jaundice", columns=["id"])
    assert {h.row["id"] for h in ranked.hits} == {1, 2}
    stats = await get_textsearch_index_stats(driver, docs_schema, "Docs_BM25")
    assert stats.total_docs == 4  # the NULL document is not counted
    for action in ("spill", "compact", "merge"):
        await maintain_textsearch_index(driver, schema=docs_schema, index="Docs_BM25", action=action)


async def test_a_failed_create_reports_the_extensions_error(connected_database: Database, docs_schema: str) -> None:
    await create_textsearch_index(
        connected_database,
        schema=docs_schema,
        table="docs",
        column="body",
        index="docs_bm25",
        text_config="english",
        concurrently=False,
    )

    with pytest.raises(TextSearchError, match=r"CREATE INDEX failed: .*already exists"):
        await create_textsearch_index(
            connected_database,
            schema=docs_schema,
            table="docs",
            column="body",
            index="docs_bm25",
            text_config="english",
            concurrently=False,
        )


async def test_hybrid_search_fuses_the_bm25_and_vector_legs(connected_database: Database, docs_schema: str) -> None:
    """Row 2 is a text match and the nearest vector, so it must win; a row only the vector leg finds ranks lower."""
    if not await _exists(connected_database, "SELECT 1 FROM pg_extension WHERE extname = 'vector'"):
        pytest.skip("pgvector is not installed here")
    schema = docs_schema
    await connected_database.run_unmanaged(f"ALTER TABLE {schema}.docs ADD COLUMN emb vector(2)")
    for doc_id, vec in ((1, "[1,0]"), (2, "[0,1]"), (3, "[0.5,0.5]"), (4, "[1,1]")):
        await connected_database.run_unmanaged(f"UPDATE {schema}.docs SET emb = '{vec}' WHERE id = {doc_id}")
    await create_textsearch_index(
        connected_database, schema=schema, table="docs", column="body", index="docs_bm25", text_config="english"
    )

    hits = await hybrid_textsearch_vector_search(
        connected_database.driver(),
        schema=schema,
        table="docs",
        column="body",
        index="docs_bm25",
        key_field="id",
        vector_column="emb",
        query_text="jaundice",
        query_vector=[0.0, 1.0],
        final_limit=10,
    )

    by_id = {h.id: h for h in hits}
    assert hits[0].id == 2 and hits[0].vector_rank == 1 and hits[0].bm25_rank in (1, 2)
    assert by_id[1].bm25_rank in (1, 2)  # the other 'jaundice' document
    assert by_id[3].bm25_rank is None and by_id[3].vector_rank is not None  # vector leg only
    assert 5 not in by_id  # no vector and no text match: in neither leg
    assert [h.score for h in hits] == sorted((h.score for h in hits), reverse=True)
