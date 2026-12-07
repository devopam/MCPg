"""Integration tests for the pg_turbovec module against a real PostgreSQL.

Two tests run everywhere: they prove the catalog SQL is valid and that the
module degrades cleanly when the extension is absent (CI images do not ship
pg_turbovec). The rest need the extension and are skipped otherwise. To run
them, point ``MCPG_TEST_DATABASE_URL`` at a database on a server where
``pg_turbovec`` is installed (it needs no ``shared_preload_libraries`` entry; the
connecting role must be allowed to ``CREATE EXTENSION``). The pgvector-column
checks additionally need pgvector and are skipped without it::

    MCPG_TEST_DATABASE_URL=postgresql://... uv run pytest tests/integration/test_pg_turbovec_integration.py -v

Each test works in its own uniquely named schema, so it can never drop or
alter objects that already exist in the target database.

The expectations below were first established by hand against pg_turbovec
2.16.4 on PostgreSQL 19.0; see ``docs/pg_turbovec.md``.
"""

from __future__ import annotations

import contextlib
import random
import uuid
from collections.abc import AsyncIterator

import psycopg
import pytest

from mcpg.config import load_settings
from mcpg.database import Database
from mcpg.pg_turbovec import (
    _LIST_INDEXES_SQL,
    TurboVecError,
    TurboVecTuning,
    create_turbovec_index,
    get_turbovec_index_health,
    get_turbovec_index_metadata,
    get_turbovec_status,
    list_turbovec_indexes,
    turbovec_recall_at_k,
    turbovec_search,
)

_DIM = 8


async def _exists(database: Database, sql: str) -> bool:
    return bool(await database.driver().execute_query(sql, force_readonly=True))


async def _installed(database: Database) -> bool:
    return await _exists(database, "SELECT 1 FROM pg_extension WHERE extname = 'pg_turbovec'")


async def _available(database: Database, name: str) -> bool:
    return await _exists(database, f"SELECT 1 FROM pg_available_extensions WHERE name = '{name}'")


async def test_catalog_queries_are_valid_sql_without_the_extension(connected_database: Database) -> None:
    if await _installed(connected_database):
        pytest.skip("pg_turbovec is installed here; the end-to-end tests cover this")
    driver = connected_database.driver()

    assert await list_turbovec_indexes(driver) == []
    status = await get_turbovec_status(driver)
    assert status.installed is False and status.notes
    with pytest.raises(TurboVecError, match="not installed"):
        await get_turbovec_index_metadata(driver, "public", "nope")
    # The catalog SELECT only reads pg_index / pg_class / pg_am / pg_opclass and must run on any PostgreSQL.
    assert isinstance(await driver.execute_query(_LIST_INDEXES_SQL, force_readonly=True), list)


async def test_ddl_search_and_health_refuse_politely_without_the_extension(connected_database: Database) -> None:
    if await _installed(connected_database):
        pytest.skip("pg_turbovec is installed here; the end-to-end tests cover this")
    driver = connected_database.driver()

    with pytest.raises(TurboVecError, match="not installed"):
        await create_turbovec_index(
            connected_database, schema="public", table="t", column="c", index="i", concurrently=False
        )
    with pytest.raises(TurboVecError, match="not installed"):
        await turbovec_search(driver, schema="public", table="t", column="c", query_vector=[1.0], columns=["id"])
    with pytest.raises(TurboVecError, match="not installed"):
        await get_turbovec_index_health(driver, "public", "i")


@pytest.fixture
async def items_schema(connected_database: Database) -> AsyncIterator[str]:
    """A uniquely named schema with an ``items`` table of random vectors; dropped afterwards.

    Holds a native ``turbovec.vector`` column and, when pgvector is available, a
    pgvector ``vector`` and a ``halfvec`` column with the same values.
    """
    database = connected_database
    if not await _available(database, "pg_turbovec"):
        pytest.skip("pg_turbovec is not available on this server")
    # Remember what this fixture installs so teardown restores the database: otherwise a second run against
    # the same DSN would find the extension already present and skip the extension-absent tests.
    created: list[str] = []
    if not await _installed(database):
        try:
            await database.run_unmanaged("CREATE EXTENSION pg_turbovec")
        except psycopg.Error as exc:
            pytest.skip(f"cannot create the pg_turbovec extension here: {exc}")
        created.append("pg_turbovec")
    has_pgvector = False
    if await _available(database, "vector"):
        if await _exists(database, "SELECT 1 FROM pg_extension WHERE extname = 'vector'"):
            has_pgvector = True
        else:
            try:
                await database.run_unmanaged("CREATE EXTENSION vector")
                created.append("vector")
                has_pgvector = True
            except psycopg.Error:
                has_pgvector = False

    schema = f"mcpg_tv_it_{uuid.uuid4().hex[:10]}"
    await database.run_unmanaged(f"CREATE SCHEMA {schema}")
    try:
        extra = f", pv vector({_DIM}), hv halfvec({_DIM})" if has_pgvector else ""
        await database.run_unmanaged(f"CREATE TABLE {schema}.items (id int PRIMARY KEY, emb turbovec.vector{extra})")
        rng = random.Random(7)
        values = []
        for i in range(1, 301):
            vec = "[" + ",".join(f"{rng.random():.4f}" for _ in range(_DIM)) + "]"
            values.append(f"({i}, '{vec}'::turbovec.vector" + (f", '{vec}', '{vec}')" if has_pgvector else ")"))
        cols = "id, emb" + (", pv, hv" if has_pgvector else "")
        await database.run_unmanaged(f"INSERT INTO {schema}.items ({cols}) VALUES {','.join(values)}")
        # A row with no vector: its distance is NULL. (A literal NULL for a turbovec.vector is rejected.)
        await database.run_unmanaged(f"INSERT INTO {schema}.items (id) VALUES (1000)")
        database_state = has_pgvector
        yield f"{schema}|{int(database_state)}"
    finally:
        await database.run_unmanaged(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        for name in reversed(created):  # pg_turbovec was created first, so it is dropped last
            # Another test's objects may still depend on it; the next run will simply reuse it.
            with contextlib.suppress(psycopg.Error):
                await database.run_unmanaged(f"DROP EXTENSION IF EXISTS {name}")


def _split(fixture_value: str) -> tuple[str, bool]:
    schema, flag = fixture_value.split("|")
    return schema, flag == "1"


async def test_the_extension_enforces_what_the_tools_validate(connected_database: Database, items_schema: str) -> None:
    """Facts established by hand against 2.16.4 that the tool validation mirrors."""
    schema, _ = _split(items_schema)
    for with_clause, fragment in [
        ("WITH (bit_width=0)", "bit_width"),  # bit_width 1..4
        ("WITH (bit_width=5)", "bit_width"),
        ("WITH (lists=-1)", "lists"),  # lists >= 0
        ("WITH (dim=70000)", "dim"),  # dim upper bound
        ("WITH (dim=12)", "multiple of 8"),  # dim is 0 (auto) or a multiple of 8
        ("WITH (dim=16)", "dim mismatch"),  # a dim that differs from the data fails at build
        ("WITH (nonsense=1)", "nonsense"),  # unknown option
    ]:
        with pytest.raises(psycopg.Error, match=fragment):
            await connected_database.run_unmanaged(
                f"CREATE INDEX bad ON {schema}.items USING turbovec (emb turbovec.vec_ip_ops) {with_clause}"
            )
    with pytest.raises(psycopg.Error, match="multicolumn"):
        await connected_database.run_unmanaged(f"CREATE INDEX bad ON {schema}.items USING turbovec (emb, id)")
    with pytest.raises(psycopg.Error, match="type modifier"):
        await connected_database.run_unmanaged(f"CREATE TABLE {schema}.typmod (v turbovec.vector(8))")


async def test_end_to_end_on_a_native_vector_column(connected_database: Database, items_schema: str) -> None:
    schema, _ = _split(items_schema)
    driver = connected_database.driver()
    status = await get_turbovec_status(driver)
    assert (status.installed, status.available) == (True, True) and status.version

    created = await create_turbovec_index(
        connected_database, schema=schema, table="items", column="emb", index="items_emb_ip", bit_width=4
    )
    assert created.expression is False and created.create_sql.startswith("CREATE INDEX CONCURRENTLY")

    listed = [i for i in await list_turbovec_indexes(driver) if i.table_schema == schema]
    assert [(i.index, i.metric, i.bit_width) for i in listed] == [("items_emb_ip", "inner_product", 4)]
    info = await get_turbovec_index_metadata(driver, schema, "items_emb_ip")
    assert (info.table, info.columns, info.opclass, info.is_expression) == ("items", ["emb"], "vec_ip_ops", False)

    health = await get_turbovec_index_health(driver, schema, "items_emb_ip")
    assert health.degraded is False and health.is_corrupt is False and health.count_matches is True
    assert health.n_vectors == 300  # the vector-less row is not indexed

    # Inner product is not self-maximising for unnormalised vectors, so check ordering, not identity:
    # five hits, closest first (smaller distance), and the vector-less row never appears.
    query = await _vector_of(driver, schema, 5)
    result = await turbovec_search(
        driver, schema=schema, table="items", column="emb", query_vector=query, columns=["id"], limit=5
    )
    assert _index_warnings(result) == [] and result.operator == "<#>"
    assert len(result.hits) == 5 and 1000 not in {h.row["id"] for h in result.hits}
    assert [h.distance for h in result.hits] == sorted(h.distance for h in result.hits)
    # Wrong dimension is a typed error, not a driver traceback.
    with pytest.raises(TurboVecError, match="search failed"):
        await turbovec_search(
            driver, schema=schema, table="items", column="emb", query_vector=[1.0, 2.0], columns=["id"]
        )
    # With only an inner-product index, a cosine search works but says it is an exact scan.
    cosine = await turbovec_search(
        driver, schema=schema, table="items", column="emb", query_vector=query, columns=["id"], metric="cosine", limit=3
    )
    assert cosine.hits[0].row["id"] == 5
    assert _index_warnings(cosine) and "exact sequential scan" in _index_warnings(cosine)[0]


async def test_a_mixed_case_index_name_works(connected_database: Database, items_schema: str) -> None:
    schema, _ = _split(items_schema)
    driver = connected_database.driver()
    await create_turbovec_index(
        connected_database, schema=schema, table="items", column="emb", index="Items_L2", metric="l2", lists=4
    )

    info = await get_turbovec_index_metadata(driver, schema, "Items_L2")
    assert (info.metric, info.lists) == ("l2", 4)
    health = await get_turbovec_index_health(driver, schema, "Items_L2")
    assert health.n_vectors == 300


async def test_pgvector_columns_are_indexed_through_the_cast_expression(
    connected_database: Database, items_schema: str
) -> None:
    schema, has_pgvector = _split(items_schema)
    if not has_pgvector:
        pytest.skip("pgvector is not available on this server")
    driver = connected_database.driver()
    for column, metric, index in (("pv", "cosine", "items_pv_cos"), ("hv", "l2", "items_hv_l2")):
        created = await create_turbovec_index(
            connected_database, schema=schema, table="items", column=column, index=index, metric=metric
        )
        assert created.expression is True and "::real[]" in created.create_sql

    infos = {i.index: i for i in await list_turbovec_indexes(driver) if i.table_schema == schema}
    assert infos["items_pv_cos"].is_expression and infos["items_pv_cos"].metric == "cosine"
    assert infos["items_hv_l2"].columns == []  # an expression index lists no plain columns

    query = await _vector_of(driver, schema, 9)
    for column, metric in (("pv", "cosine"), ("hv", "l2")):
        result = await turbovec_search(
            driver,
            schema=schema,
            table="items",
            column=column,
            query_vector=query,
            columns=["id"],
            metric=metric,
            limit=3,
        )
        assert result.hits[0].row["id"] == 9
        assert _index_warnings(result) == []  # the matching expression index exists


async def test_a_failed_create_reports_the_extensions_error(connected_database: Database, items_schema: str) -> None:
    schema, _ = _split(items_schema)

    # A dim that differs from the data is rejected by the extension at build time...
    with pytest.raises(TurboVecError, match=r"CREATE INDEX failed: .*dim mismatch"):
        await create_turbovec_index(
            connected_database,
            schema=schema,
            table="items",
            column="emb",
            index="items_bad_dim",
            dim=16,
            concurrently=False,
        )
    # ...and vectors whose dimensionality is not a multiple of 8 cannot be indexed at all.
    await connected_database.run_unmanaged(f"CREATE TABLE {schema}.odd (id int PRIMARY KEY, e turbovec.vector)")
    await connected_database.run_unmanaged(f"INSERT INTO {schema}.odd VALUES (1, '[1,2,3,4,5]'), (2, '[5,4,3,2,1]')")
    with pytest.raises(TurboVecError, match=r"CREATE INDEX failed: .*multiple of 8"):
        await create_turbovec_index(
            connected_database, schema=schema, table="odd", column="e", index="odd_i", concurrently=False
        )
    with pytest.raises(TurboVecError, match="has type"):
        await create_turbovec_index(connected_database, schema=schema, table="items", column="id", index="i")


def _index_warnings(result: object) -> list[str]:
    """The warnings about index coverage; the separate oversample reminder is checked on its own."""
    return [w for w in result.warnings if "oversample" not in w]  # type: ignore[attr-defined]


async def _vector_of(driver: object, schema: str, row_id: int) -> list[float]:
    rows = await driver.execute_query(  # type: ignore[attr-defined]
        f"SELECT emb::text AS t FROM {schema}.items WHERE id = %s", params=[row_id], force_readonly=True
    )
    text = rows[0].cells["t"]
    return [float(x) for x in text.strip("[]").split(",")]


async def test_per_call_and_default_tuning_apply_to_one_query_and_do_not_leak(
    connected_database: Database, items_schema: str, database_url: str
) -> None:
    """``SET LOCAL turbovec.x = n; SELECT ...`` works through the driver and stays inside that query.

    The no-leak check uses a pool of exactly one connection, so the baseline probe, the tuned searches and the
    final probe all run on the *same* backend: if a setting were retained, the final probe would see it.
    """
    schema, _ = _split(items_schema)
    await create_turbovec_index(connected_database, schema=schema, table="items", column="emb", index="items_emb_ip")
    single = Database(
        load_settings({"MCPG_DATABASE_URL": database_url, "MCPG_POOL_MIN_SIZE": "1", "MCPG_POOL_MAX_SIZE": "1"})
    )
    await single.connect()
    try:
        driver = single.driver()
        query = await _vector_of(driver, schema, 5)
        args = {
            "schema": schema,
            "table": "items",
            "column": "emb",
            "query_vector": query,
            "columns": ["id"],
            "limit": 5,
        }

        async def session_oversample() -> str | None:
            rows = await driver.execute_query(
                "SELECT current_setting('turbovec.oversample', true) AS v", force_readonly=True
            )
            return rows[0].cells["v"]

        baseline = await session_oversample()
        # The target database may already set oversample (ALTER DATABASE ... SET), so the expectation follows it.
        baseline_is_low = baseline is None or float(baseline) <= 1.0

        # Without tuning the session's own value applies; the result warns exactly when that is the low default.
        plain = await turbovec_search(driver, **args)
        assert plain.settings_applied == {}
        warned = any("turbovec.oversample is at its default of 1" in w for w in plain.warnings)
        assert warned is baseline_is_low

        # Per-call tuning is applied, reported, and removes the warning.
        tuned = await turbovec_search(
            driver, **args, tuning=TurboVecTuning(oversample=20, rerank_multiplier=256, search_k=100, probes=4)
        )
        assert tuned.settings_applied == {
            "oversample": "20.0",
            "rerank_multiplier": "256.0",
            "search_k": "100",
            "probes": "4",
        }
        assert not any("oversample" in w for w in tuned.warnings)
        assert len(tuned.hits) == 5  # the call works; that it changes neighbours is shown on clustered data below

        # An explicit oversample of 1 still warns, even though it was passed on purpose.
        explicit_one = await turbovec_search(driver, **args, tuning=TurboVecTuning(oversample=1))
        assert any("oversample is at its default of 1" in w for w in explicit_one.warnings)

        # Server-wide defaults fill in; the per-call value still wins.
        both = await turbovec_search(
            driver, **args, tuning=TurboVecTuning(search_k=50), defaults=TurboVecTuning(oversample=8, search_k=900)
        )
        assert both.settings_applied == {"oversample": "8.0", "search_k": "50"}

        # None of it leaked onto the (single) pooled connection: the session value is what it was before.
        assert await session_oversample() == baseline

        # And the setting really reaches the query: it is visible inside the same call.
        seen = await driver.execute_query(
            "SET LOCAL turbovec.oversample = 20; SELECT current_setting('turbovec.oversample') AS v",
            force_readonly=True,
        )
        assert seen[0].cells["v"] == "20"
        assert await session_oversample() == baseline  # and still not retained afterwards
    finally:
        await single.close()


async def test_tuning_changes_which_neighbours_a_clustered_search_returns(
    connected_database: Database, items_schema: str
) -> None:
    """On tightly clustered data the default recalls few of the true neighbours; ``oversample`` recovers them.

    The reference is an exact sequential scan with the same operator. The assertion is monotone (tuned is at
    least as good as default) rather than a fixed recall, so it holds across extension versions.
    """
    schema, _ = _split(items_schema)
    driver = connected_database.driver()
    rng = random.Random(11)
    dim, clusters, per_cluster = 16, 12, 150
    centres = [[rng.uniform(-1, 1) for _ in range(dim)] for _ in range(clusters)]
    await connected_database.run_unmanaged(f"CREATE TABLE {schema}.clustered (id int PRIMARY KEY, emb turbovec.vector)")
    rows = []
    for i in range(clusters * per_cluster):
        point = [c + rng.uniform(-0.15, 0.15) for c in centres[i % clusters]]
        rows.append(f"({i}, '[" + ",".join(f"{x:.5f}" for x in point) + "]')")
    await connected_database.run_unmanaged(f"INSERT INTO {schema}.clustered VALUES {','.join(rows)}")
    await create_turbovec_index(
        connected_database, schema=schema, table="clustered", column="emb", index="clustered_ip", bit_width=2
    )

    async def ids(vector: list[float], **tuning: float) -> set[int]:
        found = await turbovec_search(
            driver,
            schema=schema,
            table="clustered",
            column="emb",
            query_vector=vector,
            columns=["id"],
            limit=10,
            tuning=TurboVecTuning(**tuning),  # type: ignore[arg-type]
        )
        return {h.row["id"] for h in found.hits}

    async def exact(vector: list[float]) -> set[int]:
        literal = "[" + ",".join(repr(x) for x in vector) + "]"
        got = await driver.execute_query(
            "SET LOCAL enable_indexscan = off; SET LOCAL enable_bitmapscan = off; "
            f"SELECT id FROM {schema}.clustered "
            f"""ORDER BY emb OPERATOR("turbovec".<#>) '{literal}'::"turbovec".vector LIMIT 10""",
            force_readonly=True,
        )
        return {r.cells["id"] for r in got or []}

    default_overlap = tuned_overlap = 0
    for query_id in range(0, clusters * per_cluster, 97)[:15]:
        vector = await _vector_of_table(driver, schema, "clustered", query_id)
        truth = await exact(vector)
        default_overlap += len(truth & await ids(vector))
        tuned_overlap += len(truth & await ids(vector, oversample=20, rerank_multiplier=256, search_k=2000))
    # Both searches must be running through the turbovec index (an exact scan would make them identical).
    plan = await driver.execute_query(
        "EXPLAIN (COSTS OFF) "
        f'SELECT id FROM {schema}.clustered ORDER BY emb OPERATOR("turbovec".<#>) '
        f"""'[{",".join("0" for _ in range(dim))}]'::"turbovec".vector LIMIT 10""",
        force_readonly=True,
    )
    assert any("Index Scan using clustered_ip" in str(r.cells) for r in plan or []), plan
    # On this dataset the default setting misses most true neighbours and the tuned one finds them.
    assert tuned_overlap > default_overlap
    assert tuned_overlap >= 0.9 * 10 * 15  # with the knobs raised, recall is high


async def test_a_user_defined_type_named_vector_is_refused(connected_database: Database, items_schema: str) -> None:
    schema, _ = _split(items_schema)
    driver = connected_database.driver()
    await connected_database.run_unmanaged(f"CREATE DOMAIN {schema}.vector AS real[]")
    await connected_database.run_unmanaged(f"CREATE TABLE {schema}.fake (id int PRIMARY KEY, emb {schema}.vector)")

    with pytest.raises(TurboVecError, match=r"has type .*\.vector"):
        await turbovec_search(driver, schema=schema, table="fake", column="emb", query_vector=[1.0] * 8, columns=["id"])
    with pytest.raises(TurboVecError, match=r"has type .*\.vector"):
        await create_turbovec_index(
            connected_database, schema=schema, table="fake", column="emb", index="fake_i", concurrently=False
        )


async def test_a_partial_index_is_not_counted_as_coverage(connected_database: Database, items_schema: str) -> None:
    schema, _ = _split(items_schema)
    driver = connected_database.driver()
    await connected_database.run_unmanaged(
        f'CREATE INDEX items_partial ON {schema}.items USING turbovec (emb "turbovec".vec_ip_ops) WHERE id < 100'
    )
    query = await _vector_of(driver, schema, 5)

    result = await turbovec_search(
        driver, schema=schema, table="items", column="emb", query_vector=query, columns=["id"], limit=3
    )

    assert any("invalid or partial index covering it was not counted" in w for w in result.warnings)


async def test_a_pgvector_column_named_like_the_extension_schema_works(
    connected_database: Database, items_schema: str
) -> None:
    schema, has_pgvector = _split(items_schema)
    if not has_pgvector:
        pytest.skip("pgvector is not available on this server")
    driver = connected_database.driver()
    await connected_database.run_unmanaged(f'CREATE TABLE {schema}.odd (id int PRIMARY KEY, "turbovec" vector({_DIM}))')
    await connected_database.run_unmanaged(
        f"INSERT INTO {schema}.odd VALUES (1, '[1,2,3,4,5,6,7,8]'), (2, '[8,7,6,5,4,3,2,1]')"
    )
    await create_turbovec_index(
        connected_database, schema=schema, table="odd", column="turbovec", index="odd_i", metric="l2"
    )

    result = await turbovec_search(
        driver,
        schema=schema,
        table="odd",
        column="turbovec",
        query_vector=[1, 2, 3, 4, 5, 6, 7, 8],
        columns=["id"],
        metric="l2",
        limit=2,
    )

    assert result.hits[0].row["id"] == 1


async def _vector_of_table(driver: object, schema: str, table: str, row_id: int) -> list[float]:
    rows = await driver.execute_query(  # type: ignore[attr-defined]
        f"SELECT emb::text AS t FROM {schema}.{table} WHERE id = %s", params=[row_id], force_readonly=True
    )
    return [float(x) for x in rows[0].cells["t"].strip("[]").split(",")]


async def test_a_percent_sign_in_identifiers_works_for_untuned_and_tuned_searches(
    connected_database: Database, items_schema: str
) -> None:
    """psycopg parses SQL that carries parameters for placeholders, so ``%`` in a quoted name must be doubled."""
    schema, _ = _split(items_schema)
    driver = connected_database.driver()
    await connected_database.run_unmanaged(f'CREATE TABLE {schema}."t%x" (id int PRIMARY KEY, "e%m" turbovec.vector)')
    await connected_database.run_unmanaged(
        f"""INSERT INTO {schema}."t%x" VALUES (1, '[1,2,3,4,5,6,7,8]'), (2, '[8,7,6,5,4,3,2,1]')"""
    )
    args = {
        "schema": schema,
        "table": "t%x",
        "column": "e%m",
        "query_vector": [1.0] * 8,
        "columns": ["id"],
        "limit": 2,
    }

    untuned = await turbovec_search(driver, **args)
    tuned = await turbovec_search(driver, **args, tuning=TurboVecTuning(oversample=20))

    assert {h.row["id"] for h in untuned.hits} == {1, 2} == {h.row["id"] for h in tuned.hits}


async def test_recall_tool_shows_what_tuning_buys_and_works_on_a_pgvector_column(
    connected_database: Database, items_schema: str
) -> None:
    """``turbovec_recall_at_k`` agrees with the by-hand comparison: tuning raises recall on clustered data."""
    schema, has_pgvector = _split(items_schema)
    driver = connected_database.driver()
    rng = random.Random(11)
    dim, clusters, per_cluster = 16, 12, 150
    centres = [[rng.uniform(-1, 1) for _ in range(dim)] for _ in range(clusters)]
    await connected_database.run_unmanaged(f"CREATE TABLE {schema}.clustered (id int PRIMARY KEY, emb turbovec.vector)")
    rows = []
    for i in range(clusters * per_cluster):
        point = [c + rng.uniform(-0.15, 0.15) for c in centres[i % clusters]]
        rows.append(f"({i}, '[" + ",".join(f"{x:.5f}" for x in point) + "]')")
    await connected_database.run_unmanaged(f"INSERT INTO {schema}.clustered VALUES {','.join(rows)}")
    await create_turbovec_index(
        connected_database, schema=schema, table="clustered", column="emb", index="clustered_ip", bit_width=2
    )
    args = {"schema": schema, "table": "clustered", "column": "emb", "id_column": "id", "k": 10, "sample_size": 15}

    default = await turbovec_recall_at_k(driver, **args)
    tuned = await turbovec_recall_at_k(
        driver, **args, tuning=TurboVecTuning(oversample=20, rerank_multiplier=256, search_k=2000)
    )

    assert default.sample_size == tuned.sample_size == 15
    assert not any("No usable pg_turbovec index" in w for w in default.warnings)  # a valid index exists
    assert not any("planner did not use an index scan" in w for w in default.warnings + tuned.warnings)  # and was used
    assert any("oversample" in w for w in default.warnings) and not any("oversample" in w for w in tuned.warnings)
    assert tuned.settings_applied["oversample"] == "20.0"
    assert tuned.mean_recall > default.mean_recall
    assert tuned.mean_recall >= 0.9
    if has_pgvector:
        await create_turbovec_index(connected_database, schema=schema, table="items", column="pv", index="items_pv_ip")
        pg = await turbovec_recall_at_k(
            driver,
            schema=schema,
            table="items",
            column="pv",
            id_column="id",
            k=5,
            sample_size=5,
            tuning=TurboVecTuning(oversample=20),
        )
        assert pg.sample_size == 5 and 0.0 <= pg.mean_recall <= 1.0
