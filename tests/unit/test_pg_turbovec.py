"""Unit tests for the pg_turbovec module (index introspection, health, search, DDL).

The expected behaviours here were verified against a real pg_turbovec 2.16.4 on
PostgreSQL 19.0 (see ``docs/pg_turbovec.md``); the integration test re-checks
them whenever the extension is available.
"""

from __future__ import annotations

from typing import Any

import pytest
from _fakes import FakeDatabase, FakeRoutingDriver
from _mcp_test_helpers import create_connected_server_and_client_session

from mcpg.config import load_settings
from mcpg.pg_turbovec import (
    TurboVecError,
    TurboVecTuning,
    audit_turbovec_indexes,
    create_turbovec_index,
    get_turbovec_index_health,
    get_turbovec_index_metadata,
    get_turbovec_status,
    list_turbovec_indexes,
    require_untenanted,
    turbovec_recall_at_k,
    turbovec_search,
)
from mcpg.server import create_server
from mcpg.sql import SqlDriver

_EXT_PROBE = "FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace"
_COLUMN_TYPE = "FROM pg_attribute a"
_BY_INDEX = "AND n.nspname = %s AND i.relname = %s"
_BY_TABLE = "AND n.nspname = %s AND t.relname = %s"


class _Driver:
    """SqlDriver double: answers the extension probe, then routes by substring."""

    def __init__(self, *, installed: bool = True, ext_schema: str = "turbovec", handlers: Any = None) -> None:
        self.installed = installed
        self.ext_schema = ext_schema
        self.handlers: list[tuple[str, Any]] = handlers or []
        self.calls: list[tuple[str, list[Any] | None, bool]] = []

    async def execute_query(
        self,
        query: str,
        params: list[Any] | None = None,
        *,
        force_readonly: bool = False,
        row_limit: int | None = None,
    ) -> list[SqlDriver.RowResult] | None:
        self.calls.append((query, params, force_readonly))
        if _EXT_PROBE in query:
            return [SqlDriver.RowResult(cells={"schema": self.ext_schema})] if self.installed else []
        for substring, rows in self.handlers:
            if substring in query:
                if isinstance(rows, Exception):
                    raise rows
                return [SqlDriver.RowResult(cells=dict(r)) for r in rows]
        return []

    def probe_calls(self) -> list[tuple[str, list[Any] | None, bool]]:
        return [c for c in self.calls if _EXT_PROBE in c[0]]

    def non_probe_calls(self) -> list[tuple[str, list[Any] | None, bool]]:
        return [c for c in self.calls if _EXT_PROBE not in c[0]]

    def call_containing(self, text: str) -> tuple[str, list[Any] | None, bool]:
        return next(c for c in self.calls if text in c[0])


def _index_row(**over: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "schema": "public",
        "index": "items_emb_ip",
        "table": "items",
        "columns": ["emb"],
        "opclass": "vec_ip_ops",
        "reloptions": ["bit_width=4", "lists=316", "dim=64", "future=x"],
        "definition": "CREATE INDEX items_emb_ip ON public.items USING turbovec (emb turbovec.vec_ip_ops)",
        "size_bytes": 880 * 1024,
        "is_expression": False,
        "is_partial": False,
        "is_valid": True,
    }
    row.update(over)
    return row


def _expr_row(column: str = "pv", opclass: str = "vec_cosine_ops", **over: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "index": f"items_{column}",
        "columns": [],
        "opclass": opclass,
        "reloptions": None,
        "is_expression": True,
        "definition": (
            f"CREATE INDEX items_{column} ON public.items USING turbovec "
            f"(((({column})::real[])::turbovec.vector) turbovec.{opclass})"
        ),
    }
    fields.update(over)
    return _index_row(**fields)


_UNSET: Any = object()


def _column(
    typname: str = "vector", type_schema: str = "turbovec", owner: Any = _UNSET
) -> tuple[str, list[dict[str, Any]]]:
    """A column-type row. ``owner`` is the extension that owns the type (default: inferred like a real install)."""
    if owner is _UNSET:
        owner = "pg_turbovec" if type_schema == "turbovec" else "vector" if typname in {"vector", "halfvec"} else None
    return (_COLUMN_TYPE, [{"typname": typname, "type_schema": type_schema, "type_extension": owner}])


# --------------------------------------------------------------------------
# Introspection
# --------------------------------------------------------------------------


async def test_list_is_empty_and_does_no_catalog_work_when_the_extension_is_absent() -> None:
    driver = _Driver(installed=False)

    assert await list_turbovec_indexes(driver) == []  # type: ignore[arg-type]
    assert driver.non_probe_calls() == []


async def test_list_maps_rows_and_parses_reloptions() -> None:
    driver = _Driver(handlers=[("ORDER BY n.nspname", [_index_row()])])

    [info] = await list_turbovec_indexes(driver)  # type: ignore[arg-type]

    assert (info.table_schema, info.index, info.table, info.columns) == ("public", "items_emb_ip", "items", ["emb"])
    assert (info.opclass, info.metric) == ("vec_ip_ops", "inner_product")
    assert (info.bit_width, info.lists, info.dim) == (4, 316, 64)
    assert info.size_bytes == 880 * 1024
    assert info.is_expression is False
    assert info.index_options["future"] == "x"
    assert all(readonly for _q, _p, readonly in driver.calls)


@pytest.mark.parametrize(
    ("opclass", "metric"),
    [("vec_ip_ops", "inner_product"), ("vec_cosine_ops", "cosine"), ("vec_l2_ops", "l2"), ("vec_l1_ops", "l1")],
)
async def test_list_derives_the_metric_from_the_operator_class(opclass: str, metric: str) -> None:
    driver = _Driver(handlers=[("ORDER BY n.nspname", [_index_row(opclass=opclass)])])

    [info] = await list_turbovec_indexes(driver)  # type: ignore[arg-type]

    assert info.metric == metric


async def test_list_leaves_the_metric_empty_for_the_colbert_operator_class() -> None:
    driver = _Driver(handlers=[("ORDER BY n.nspname", [_index_row(opclass="vec_colbert_ops")])])

    [info] = await list_turbovec_indexes(driver)  # type: ignore[arg-type]

    assert (info.opclass, info.metric) == ("vec_colbert_ops", None)


async def test_list_reports_an_expression_index_without_plain_columns() -> None:
    driver = _Driver(handlers=[("ORDER BY n.nspname", [_expr_row()])])

    [info] = await list_turbovec_indexes(driver)  # type: ignore[arg-type]

    assert (info.is_expression, info.columns, info.metric) == (True, [], "cosine")
    assert info.definition is not None and "::real[]" in info.definition


async def test_list_tolerates_odd_reloptions() -> None:
    # A float-valued bit_width was accepted by the extension (stored as text); it must not break listing.
    row = _index_row(reloptions=["bit_width=4.5", "lists=abc", "graph=true", "no-equals", "=novalue", None])
    driver = _Driver(handlers=[("ORDER BY n.nspname", [row])])

    [info] = await list_turbovec_indexes(driver)  # type: ignore[arg-type]

    assert (info.bit_width, info.lists) == (None, None)
    assert info.index_options["graph"] is True


async def test_metadata_binds_schema_and_index_as_parameters() -> None:
    driver = _Driver(handlers=[(_BY_INDEX, [_index_row()])])

    info = await get_turbovec_index_metadata(driver, "public", "items_emb_ip")  # type: ignore[arg-type]

    assert info.index == "items_emb_ip"
    assert driver.non_probe_calls()[-1][1] == ["public", "items_emb_ip"]


async def test_metadata_errors_when_missing_or_the_extension_is_absent_or_the_name_is_bad() -> None:
    with pytest.raises(TurboVecError, match="no pg_turbovec index"):
        await get_turbovec_index_metadata(_Driver(), "public", "nope")  # type: ignore[arg-type]
    with pytest.raises(TurboVecError, match="not installed"):
        await get_turbovec_index_metadata(_Driver(installed=False), "public", "x")  # type: ignore[arg-type]
    with pytest.raises(TurboVecError):
        await get_turbovec_index_metadata(_Driver(), "", "x")  # type: ignore[arg-type]


# --------------------------------------------------------------------------
# Status
# --------------------------------------------------------------------------


def _status_driver(
    *,
    installed: bool = True,
    available: bool = True,
    loaded: bool = True,
    configured: bool = False,
    version: str = "2.16.4",
) -> _Driver:
    """``configured``: a value set with ALTER DATABASE is visible to current_setting() even when not loaded."""
    settings = {"oversample": "1", "probes": "16", "search_k": "32"} if loaded else {}
    if configured and not loaded:
        settings = {"oversample": "20"}
    return _Driver(
        handlers=[
            ("SELECT extversion", [{"extversion": version}] if installed else []),
            ("pg_available_extensions", [{"default_version": "2.16.4"}] if available else []),
            ("current_setting('turbovec.", [settings]),
            ("FROM pg_settings WHERE name LIKE", [{"n": 22 if loaded else 0}]),
            ("count(*) AS n", [{"n": 2}]),
        ]
    )


async def test_status_when_the_files_are_not_installed_on_the_server() -> None:
    status = await get_turbovec_status(_status_driver(installed=False, available=False))  # type: ignore[arg-type]

    assert (status.installed, status.available) == (False, False)
    assert "not available on this server" in status.notes[0]


async def test_status_when_available_but_not_created() -> None:
    status = await get_turbovec_status(_status_driver(installed=False))  # type: ignore[arg-type]

    assert (status.installed, status.available) == (False, True)
    assert "enable_extension" in status.notes[0]


async def test_status_reports_version_settings_and_index_count() -> None:
    status = await get_turbovec_status(_status_driver())  # type: ignore[arg-type]

    assert (status.installed, status.available, status.version) == (True, True, "2.16.4")
    assert status.library_loaded is True
    assert status.settings == {"oversample": "1", "probes": "16", "search_k": "32"}
    assert status.index_count == 2
    assert any("No shared_preload_libraries" in n for n in status.notes)
    assert any("first query on each new connection" in n for n in status.notes)


async def test_status_explains_that_the_settings_need_the_library_loaded() -> None:
    status = await get_turbovec_status(_status_driver(loaded=False))  # type: ignore[arg-type]

    assert status.library_loaded is False
    assert status.settings == {}
    assert any("LOAD" in n for n in status.notes)


async def test_a_configured_value_does_not_make_the_library_look_loaded() -> None:
    # ALTER DATABASE ... SET turbovec.oversample = 20 is visible to current_setting() before the library loads, but
    # pg_settings lists no turbovec.* rows until it does (verified on 2.16.4).
    status = await get_turbovec_status(_status_driver(loaded=False, configured=True))  # type: ignore[arg-type]

    assert status.settings == {"oversample": "20"}
    assert status.library_loaded is False
    assert any("not loaded in this session" in n for n in status.notes)


async def test_status_notes_when_the_installed_extensions_files_are_gone() -> None:
    status = await get_turbovec_status(_status_driver(available=False))  # type: ignore[arg-type]

    assert (status.installed, status.available) == (True, False)
    assert "files are missing" in status.notes[0]


# --------------------------------------------------------------------------
# Health
# --------------------------------------------------------------------------


def _health_driver() -> _Driver:
    return _Driver(
        handlers=[
            (_BY_INDEX, [_index_row()]),
            ("SELECT %s::regclass::oid", [{"oid": 4242}]),
            (
                "index_degradation(",
                [
                    {
                        "degraded": False,
                        "lists": 0,
                        "n_vectors": 20000,
                        "scan_fraction": 1.0,
                        "est_slowdown": 1.0,
                        "recovery": None,
                    }
                ],
            ),
            (
                "turbovec_check(",
                [
                    {
                        "wire_version": 8,
                        "kind": "single",
                        "n_vectors": 20000,
                        "slot_count": 20000,
                        "count_matches": True,
                        "duplicate_id": None,
                        "is_corrupt": False,
                        "tombstone_density": 0.0,
                        "reason": None,
                    }
                ],
            ),
        ]
    )


async def test_health_combines_degradation_and_integrity() -> None:
    health = await get_turbovec_index_health(_health_driver(), "public", "items_emb_ip")  # type: ignore[arg-type]

    assert (health.degraded, health.n_vectors, health.est_slowdown) == (False, 20000, 1.0)
    assert (health.kind, health.slot_count, health.count_matches, health.is_corrupt) == ("single", 20000, True, False)
    assert health.tombstone_density == 0.0
    assert health.recovery is None and health.reason is None


async def test_health_calls_the_extension_schema_qualified_with_a_bound_quoted_name() -> None:
    driver = _health_driver()

    await get_turbovec_index_health(driver, "public", "items_emb_ip")  # type: ignore[arg-type]

    sql, params, readonly = driver.call_containing("index_degradation(")
    assert sql.startswith('SELECT * FROM "turbovec".index_degradation(')
    assert params == [4242] and readonly is True
    assert driver.call_containing("SELECT %s::regclass::oid")[1] == ['"public"."items_emb_ip"']


async def test_health_resolves_the_index_name_once_so_both_reports_describe_the_same_index() -> None:
    driver = _health_driver()

    await get_turbovec_index_health(driver, "public", "items_emb_ip")  # type: ignore[arg-type]

    resolutions = [c for c in driver.calls if "::regclass" in c[0]]
    assert len(resolutions) == 1  # the other two calls use the resolved oid
    assert driver.call_containing("turbovec_check(")[1] == [4242]


async def test_health_needs_an_existing_turbovec_index() -> None:
    with pytest.raises(TurboVecError, match="no pg_turbovec index"):
        await get_turbovec_index_health(_Driver(), "public", "nope")  # type: ignore[arg-type]


# --------------------------------------------------------------------------
# turbovec_search
# --------------------------------------------------------------------------

_SEARCH = {"schema": "public", "table": "items", "column": "emb", "query_vector": [0.5, 1.0], "columns": ["id"]}


def _search_driver(
    *,
    rows: list[dict[str, Any]] | None = None,
    index_rows: Any = None,
    column: Any = None,
    oversample: Any = "20",
    quoted: str | None = None,
) -> _Driver:
    """``oversample`` is what the search statement reports it ran with (its ``session_oversample`` column)."""
    base = rows if rows is not None else [{"c_0": 1, "distance": -2.5}, {"c_0": 2, "distance": -1.0}]
    handlers: list[tuple[str, Any]] = [
        column or _column(),
        (_BY_TABLE, index_rows if index_rows is not None else [_index_row()]),
        ("AS distance", [{"session_oversample": oversample, **row} for row in base]),
    ]
    if quoted is not None:
        handlers.insert(0, ("quote_ident(", [{"q": quoted}]))
    return _Driver(handlers=handlers)


async def test_search_orders_by_the_metrics_qualified_operator() -> None:
    driver = _search_driver()

    result = await turbovec_search(driver, **_SEARCH)  # type: ignore[arg-type]

    sql, params, readonly = driver.call_containing("AS distance")
    assert readonly is True
    assert 't."emb" OPERATOR("turbovec".<#>) %s::"turbovec".vector' in sql
    assert sql.count('OPERATOR("turbovec".<#>)') == 2  # projection + ORDER BY
    assert sql.rstrip().endswith("LIMIT %s")
    assert params == ["[0.5,1.0]", "[0.5,1.0]", 10]
    assert [(h.row, h.distance) for h in result.hits] == [({"id": 1}, -2.5), ({"id": 2}, -1.0)]
    assert (result.metric, result.operator, result.warnings) == ("inner_product", "<#>", [])


@pytest.mark.parametrize(
    ("metric", "operator", "opclass"),
    [
        ("inner_product", "<#>", "vec_ip_ops"),
        ("cosine", "<=>", "vec_cosine_ops"),
        ("l2", "<->", "vec_l2_ops"),
        ("l1", "<+>", "vec_l1_ops"),
    ],
)
async def test_search_picks_the_operator_for_each_metric(metric: str, operator: str, opclass: str) -> None:
    driver = _search_driver(index_rows=[_index_row(opclass=opclass)])

    result = await turbovec_search(driver, **_SEARCH, metric=metric)  # type: ignore[arg-type]

    assert f'OPERATOR("turbovec".{operator})' in driver.call_containing("AS distance")[0]
    assert (result.operator, result.warnings) == (operator, [])


async def test_search_casts_a_pgvector_column_through_real_array() -> None:
    driver = _search_driver(column=_column("vector", "public"), index_rows=[_expr_row("emb")], quoted="emb")

    result = await turbovec_search(driver, **_SEARCH, metric="cosine")  # type: ignore[arg-type]

    sql = driver.call_containing("AS distance")[0]
    assert '((t."emb"::real[])::"turbovec".vector) OPERATOR("turbovec".<=>) %s::"turbovec".vector' in sql
    assert result.warnings == []


async def test_search_casts_a_halfvec_column_too() -> None:
    driver = _search_driver(
        column=_column("halfvec", "public"), index_rows=[_expr_row("emb", "vec_l2_ops")], quoted="emb"
    )

    result = await turbovec_search(driver, **_SEARCH, metric="l2")  # type: ignore[arg-type]

    assert result.warnings == []


async def test_search_drops_rows_with_a_null_distance() -> None:
    # A row whose vector is NULL has a NULL distance (verified on 2.16.4).
    rows = [{"c_0": 1, "distance": -2.0}, {"c_0": 2, "distance": None}, {"c_0": 3, "distance": -1.0}]
    driver = _search_driver(rows=rows)

    result = await turbovec_search(driver, **_SEARCH)  # type: ignore[arg-type]

    assert [h.row["id"] for h in result.hits] == [1, 3]


async def test_search_warns_when_no_index_matches_the_metric() -> None:
    driver = _search_driver(index_rows=[_index_row(opclass="vec_ip_ops")])

    result = await turbovec_search(driver, **_SEARCH, metric="cosine")  # type: ignore[arg-type]

    assert len(result.warnings) == 1
    assert "vec_cosine_ops" in result.warnings[0] and "exact sequential scan" in result.warnings[0]


async def test_search_warns_when_the_table_has_no_turbovec_index_at_all() -> None:
    driver = _search_driver(index_rows=[])

    result = await turbovec_search(driver, **_SEARCH)  # type: ignore[arg-type]

    assert result.warnings and "sequential scan" in result.warnings[0]


async def test_search_warns_when_an_index_covers_a_different_column() -> None:
    driver = _search_driver(index_rows=[_index_row(columns=["other"])])

    result = await turbovec_search(driver, **_SEARCH)  # type: ignore[arg-type]

    assert result.warnings


async def test_search_quotes_identifiers_and_binds_the_vector() -> None:
    driver = _search_driver(column=_column(), index_rows=[_index_row(columns=["e;mb"])])

    await turbovec_search(
        driver,  # type: ignore[arg-type]
        schema='s"x',
        table="t;drop table users",
        column="e;mb",
        query_vector=[1.0],
        columns=["i d"],
    )

    sql, params, _ = driver.call_containing("AS distance")
    assert '"s""x"."t;drop table users"' in sql
    assert 't."e;mb"' in sql and 't."i d" AS "c_0"' in sql
    assert params[:2] == ["[1.0]", "[1.0]"]  # the vector is bound, not interpolated


async def test_search_wraps_a_failure_such_as_a_dimension_mismatch() -> None:
    err = RuntimeError("turbovec amgettuple: query dim 2 != index dim 8")
    driver = _Driver(handlers=[_column(), (_BY_TABLE, [_index_row()]), ("AS distance", err)])

    with pytest.raises(TurboVecError, match="search failed: turbovec amgettuple: query dim 2 != index dim 8"):
        await turbovec_search(driver, **_SEARCH)  # type: ignore[arg-type]


async def test_search_rejects_an_unsupported_or_missing_column() -> None:
    with pytest.raises(TurboVecError, match=r"has type pg_catalog.text"):
        await turbovec_search(_Driver(handlers=[_column("text", "pg_catalog")]), **_SEARCH)  # type: ignore[arg-type]
    with pytest.raises(TurboVecError, match="does not exist"):
        await turbovec_search(_Driver(), **_SEARCH)  # type: ignore[arg-type]


async def test_search_requires_the_extension() -> None:
    with pytest.raises(TurboVecError, match="not installed"):
        await turbovec_search(_Driver(installed=False), **_SEARCH)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"metric": "hamming"}, "metric"),
        ({"limit": 0}, "limit"),
        ({"limit": 1001}, "limit"),
        ({"limit": True}, "limit"),
        ({"query_vector": []}, "query_vector"),
        ({"query_vector": [1.0, float("nan")]}, "finite"),
        ({"query_vector": [float("inf")]}, "finite"),
        ({"query_vector": [True]}, "finite"),
        ({"query_vector": ["1"]}, "finite"),
        ({"query_vector": "[1,2]"}, "query_vector"),
        ({"columns": []}, "columns"),
        ({"columns": ["ok", ""]}, "column"),
        ({"schema": ""}, "schema"),
    ],
)
async def test_search_validates_its_arguments_before_any_sql(kwargs: dict[str, Any], message: str) -> None:
    driver = _search_driver()

    with pytest.raises(TurboVecError, match=message):
        await turbovec_search(driver, **{**_SEARCH, **kwargs})  # type: ignore[arg-type]
    assert driver.calls == []


# --------------------------------------------------------------------------
# create_turbovec_index
# --------------------------------------------------------------------------


class _Database:
    """Database double: hands out the fake driver and records autocommit DDL."""

    def __init__(self, *, installed: bool = True, column: Any = None, fail_with: Exception | None = None) -> None:
        self._driver = _Driver(installed=installed, handlers=[column or _column()])
        self.ddl: list[str] = []
        self._fail_with = fail_with

    def driver(self) -> _Driver:
        return self._driver

    async def run_unmanaged(self, sql: str) -> None:
        if self._fail_with is not None:
            raise self._fail_with
        self.ddl.append(sql)


_CREATE = {"schema": "public", "table": "items", "column": "emb", "index": "items_emb_ip"}


async def test_create_builds_a_native_index_with_the_default_operator_class() -> None:
    db = _Database()

    result = await create_turbovec_index(db, **_CREATE)  # type: ignore[arg-type]

    expected = (
        'CREATE INDEX CONCURRENTLY "items_emb_ip" ON "public"."items" USING turbovec ("emb" "turbovec".vec_ip_ops)'
    )
    assert db.ddl == [expected]
    assert (result.create_sql, result.expression, result.concurrently, result.options) == (expected, False, True, {})
    assert (result.metric, result.opclass) == ("inner_product", "vec_ip_ops")


@pytest.mark.parametrize(
    ("metric", "opclass"),
    [("inner_product", "vec_ip_ops"), ("cosine", "vec_cosine_ops"), ("l2", "vec_l2_ops"), ("l1", "vec_l1_ops")],
)
async def test_create_selects_the_operator_class_for_the_metric(metric: str, opclass: str) -> None:
    db = _Database()

    await create_turbovec_index(db, **_CREATE, metric=metric)  # type: ignore[arg-type]

    assert f'"emb" "turbovec".{opclass})' in db.ddl[0]


async def test_create_indexes_a_pgvector_column_through_the_fixed_cast_expression() -> None:
    db = _Database(column=_column("vector", "public"))

    result = await create_turbovec_index(db, **_CREATE, metric="cosine")  # type: ignore[arg-type]

    assert db.ddl[0].endswith('USING turbovec ((("emb"::real[])::"turbovec".vector) "turbovec".vec_cosine_ops)')
    assert result.expression is True


async def test_create_renders_the_options_and_can_skip_concurrently() -> None:
    db = _Database()

    result = await create_turbovec_index(  # type: ignore[arg-type]
        db, **_CREATE, bit_width=2, lists=316, dim=64, concurrently=False
    )

    assert db.ddl[0].startswith('CREATE INDEX "items_emb_ip" ON')
    assert db.ddl[0].endswith("WITH (bit_width = 2, lists = 316, dim = 64)")
    assert result.options == {"bit_width": 2, "lists": 316, "dim": 64}


async def test_create_quotes_identifiers() -> None:
    db = _Database()

    await create_turbovec_index(db, schema='s"x', table="t;drop", column="e mb", index="I")  # type: ignore[arg-type]

    assert db.ddl[0].startswith('CREATE INDEX CONCURRENTLY "I" ON "s""x"."t;drop" USING turbovec ("e mb"')


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"bit_width": 0}, "bit_width"),
        ({"bit_width": 5}, "bit_width"),
        ({"bit_width": True}, "bit_width"),
        ({"bit_width": 4.5}, "bit_width"),
        ({"lists": -1}, "lists"),
        ({"lists": 1_000_001}, "lists"),
        ({"dim": 12}, "multiple of 8"),
        ({"dim": 5}, "multiple of 8"),
        ({"dim": 70000}, "dim"),
        ({"dim": -8}, "dim"),
        ({"dim": True}, "dim"),
        ({"metric": "hamming"}, "metric"),
        ({"concurrently": "yes"}, "concurrently"),
        ({"index": ""}, "index"),
    ],
)
async def test_create_validates_its_arguments_before_running_anything(kwargs: dict[str, Any], message: str) -> None:
    db = _Database()

    with pytest.raises(TurboVecError, match=message):
        await create_turbovec_index(db, **{**_CREATE, **kwargs})  # type: ignore[arg-type]
    assert db.ddl == [] and db.driver().calls == []


async def test_create_accepts_the_documented_boundary_values() -> None:
    db = _Database()

    await create_turbovec_index(db, **_CREATE, bit_width=1, lists=0, dim=0)  # type: ignore[arg-type]
    await create_turbovec_index(db, **_CREATE, bit_width=4, lists=1_000_000, dim=65528)  # type: ignore[arg-type]

    assert "bit_width = 1, lists = 0, dim = 0" in db.ddl[0]  # dim 0 means "auto"
    assert "bit_width = 4, lists = 1000000, dim = 65528" in db.ddl[1]


async def test_create_requires_the_extension_and_runs_no_ddl_without_it() -> None:
    db = _Database(installed=False)

    with pytest.raises(TurboVecError, match="enable_extension"):
        await create_turbovec_index(db, **_CREATE)  # type: ignore[arg-type]
    assert db.ddl == []


async def test_create_refuses_a_column_that_is_not_a_vector() -> None:
    db = _Database(column=_column("text", "pg_catalog"))

    with pytest.raises(TurboVecError, match=r"has type pg_catalog.text"):
        await create_turbovec_index(db, **_CREATE)  # type: ignore[arg-type]
    assert db.ddl == []


async def test_create_probes_the_primary() -> None:
    db = _Database()

    await create_turbovec_index(db, **_CREATE)  # type: ignore[arg-type]

    assert db.driver().probe_calls() and all(ro is False for _q, _p, ro in db.driver().probe_calls())


async def test_create_wraps_ddl_failures_and_explains_a_leftover_invalid_index() -> None:
    db = _Database(fail_with=RuntimeError("turbovec ambuild: dim mismatch"))
    db.driver().handlers.append(("NOT ix.indisvalid", [{"ours": True, "building": False}]))

    with pytest.raises(TurboVecError) as excinfo:
        await create_turbovec_index(db, **_CREATE)  # type: ignore[arg-type]

    message = str(excinfo.value)
    assert "CREATE INDEX failed: turbovec ambuild: dim mismatch" in message
    assert 'DROP INDEX CONCURRENTLY "public"."items_emb_ip"' in message
    # pg_stat_progress_create_index hides other roles' builds, so the advice says to confirm first.
    assert "Confirm no CREATE INDEX is still running" in message


async def test_a_failed_build_without_a_leftover_index_adds_no_hint() -> None:
    db = _Database(fail_with=RuntimeError("boom"))

    with pytest.raises(TurboVecError) as excinfo:
        await create_turbovec_index(db, **_CREATE)  # type: ignore[arg-type]

    assert "INVALID" not in str(excinfo.value)


def test_require_untenanted_refuses_when_tenant_roles_are_configured() -> None:
    require_untenanted(None, ())
    with pytest.raises(TurboVecError, match="MCPG_DEFAULT_ROLE"):
        require_untenanted("tenant_a", ())
    with pytest.raises(TurboVecError, match="MCPG_ALLOWED_ROLES"):
        require_untenanted(None, ("tenant_a",))


# --------------------------------------------------------------------------
# Tool registration (through a real MCP session)
# --------------------------------------------------------------------------

_DB = "postgresql://u:p@localhost/db"
_READ = load_settings({"MCPG_DATABASE_URL": _DB})
_NO_DDL = load_settings({"MCPG_DATABASE_URL": _DB, "MCPG_ACCESS_MODE": "unrestricted", "MCPG_ALLOW_DDL": "false"})
_DDL = load_settings({"MCPG_DATABASE_URL": _DB, "MCPG_ACCESS_MODE": "unrestricted", "MCPG_ALLOW_DDL": "true"})
_READ_TOOLS = {
    "get_turbovec_status",
    "list_turbovec_indexes",
    "get_turbovec_index_metadata",
    "get_turbovec_index_health",
    "turbovec_search",
    "turbovec_recall_at_k",
}


async def _listed(settings: Any) -> set[str]:
    server = create_server(settings, database=FakeDatabase(FakeRoutingDriver({})))  # type: ignore[arg-type]
    async with create_connected_server_and_client_session(server) as client:
        return {tool.name for tool in (await client.list_tools()).tools}


async def test_read_tools_register_for_read_access_and_the_ddl_tool_does_not() -> None:
    listed = await _listed(_READ)

    assert listed >= _READ_TOOLS
    assert "create_turbovec_index" not in listed


async def test_the_ddl_tool_needs_unrestricted_mode_and_the_ddl_opt_in() -> None:
    assert "create_turbovec_index" not in await _listed(_NO_DDL)
    assert "create_turbovec_index" in await _listed(_DDL)


async def test_list_tool_returns_an_empty_list_without_the_extension() -> None:
    server = create_server(_READ, database=FakeDatabase(FakeRoutingDriver({"pg_extension": []})))  # type: ignore[arg-type]
    async with create_connected_server_and_client_session(server) as client:
        result = await client.call_tool("list_turbovec_indexes", {})

    assert not result.is_error
    assert result.structured_content in ({"result": []}, [])


async def test_status_tool_reports_not_available() -> None:
    server = create_server(_READ, database=FakeDatabase(FakeRoutingDriver({"pg_extension": []})))  # type: ignore[arg-type]
    async with create_connected_server_and_client_session(server) as client:
        result = await client.call_tool("get_turbovec_status", {})

    assert not result.is_error and result.structured_content is not None
    assert (result.structured_content["installed"], result.structured_content["available"]) == (False, False)


async def test_search_tool_surfaces_a_validation_error_as_a_tool_error() -> None:
    server = create_server(_READ, database=FakeDatabase(FakeRoutingDriver({})))  # type: ignore[arg-type]
    async with create_connected_server_and_client_session(server) as client:
        result = await client.call_tool(
            "turbovec_search",
            {"schema": "public", "table": "t", "column": "e", "query_vector": [1.0], "columns": ["id"], "limit": 0},
        )

    assert result.is_error and "limit" in str(result.content)


async def test_create_tool_is_refused_when_tenant_roles_are_configured() -> None:
    settings = load_settings(
        {
            "MCPG_DATABASE_URL": _DB,
            "MCPG_ACCESS_MODE": "unrestricted",
            "MCPG_ALLOW_DDL": "true",
            "MCPG_DEFAULT_ROLE": "tenant_a",
            "MCPG_ALLOWED_ROLES": "tenant_a",
        }
    )
    server = create_server(settings, database=FakeDatabase(FakeRoutingDriver({})))  # type: ignore[arg-type]
    async with create_connected_server_and_client_session(server) as client:
        result = await client.call_tool(
            "create_turbovec_index",
            {"schema": "public", "table": "items", "column": "emb", "index_name": "i"},
        )

    assert result.is_error and "MCPG_DEFAULT_ROLE" in str(result.content)


# --------------------------------------------------------------------------
# Tuning: per-call arguments and server defaults (verified on 2.16.4)
# --------------------------------------------------------------------------


async def test_without_tuning_the_vector_and_limit_stay_bound_parameters() -> None:
    driver = _search_driver()

    result = await turbovec_search(driver, **_SEARCH)  # type: ignore[arg-type]

    sql, params, _ = driver.call_containing("AS distance")
    assert not sql.startswith("SET LOCAL") and params == ["[0.5,1.0]", "[0.5,1.0]", 10]
    assert result.settings_applied == {}


async def test_tuning_is_applied_with_set_local_in_the_same_statement() -> None:
    driver = _search_driver()

    result = await turbovec_search(  # type: ignore[arg-type]
        driver, **_SEARCH, tuning=TurboVecTuning(oversample=20, rerank_multiplier=256, search_k=1000, probes=64)
    )

    sql, params, readonly = driver.call_containing("AS distance")
    assert sql.startswith(
        "SET LOCAL turbovec.oversample = 20.0; SET LOCAL turbovec.rerank_multiplier = 256.0; "
        "SET LOCAL turbovec.search_k = 1000; SET LOCAL turbovec.probes = 64; SELECT "
    )
    # A multi-statement call cannot take bound parameters: the validated vector and limit are written in.
    assert params is None and readonly is True
    assert """OPERATOR("turbovec".<#>) '[0.5,1.0]'::"turbovec".vector""" in sql and sql.endswith("LIMIT 10")
    assert result.settings_applied == {
        "oversample": "20.0",
        "rerank_multiplier": "256.0",
        "search_k": "1000",
        "probes": "64",
    }
    assert [h.row["id"] for h in result.hits] == [1, 2]


async def test_only_the_settings_that_are_given_are_set() -> None:
    driver = _search_driver()

    result = await turbovec_search(driver, **_SEARCH, tuning=TurboVecTuning(search_k=500))  # type: ignore[arg-type]

    assert driver.call_containing("AS distance")[0].startswith("SET LOCAL turbovec.search_k = 500; SELECT ")
    assert result.settings_applied == {"search_k": "500"}


async def test_server_defaults_fill_the_gaps_and_the_per_call_value_wins() -> None:
    driver = _search_driver()
    defaults = TurboVecTuning(oversample=20, search_k=1000, probes=32)

    result = await turbovec_search(  # type: ignore[arg-type]
        driver, **_SEARCH, tuning=TurboVecTuning(search_k=50), defaults=defaults
    )

    assert result.settings_applied == {"oversample": "20.0", "search_k": "50", "probes": "32"}


async def test_server_defaults_alone_are_applied() -> None:
    driver = _search_driver()

    result = await turbovec_search(driver, **_SEARCH, defaults=TurboVecTuning(oversample=8))  # type: ignore[arg-type]

    assert result.settings_applied == {"oversample": "8.0"}
    assert driver.call_containing("AS distance")[0].startswith("SET LOCAL turbovec.oversample = 8.0; SELECT ")


@pytest.mark.parametrize(
    ("session_value", "warns"), [(None, True), ("1", True), ("1.0", True), ("20", False), ("4.5", False)]
)
async def test_search_warns_when_oversample_is_left_at_its_default(session_value: str | None, *, warns: bool) -> None:
    driver = _search_driver(oversample=session_value)

    result = await turbovec_search(driver, **_SEARCH)  # type: ignore[arg-type]

    flagged = [w for w in result.warnings if "turbovec.oversample is at its default of 1" in w]
    assert bool(flagged) is warns
    if warns:
        assert "27%" in flagged[0] and "97%" in flagged[0] and "MCPG_TURBOVEC_OVERSAMPLE" in flagged[0]


async def test_no_oversample_warning_when_it_is_set_for_the_call_or_by_the_server() -> None:
    # In a real database the SET LOCAL is visible to the same statement, so it reports 20.0.
    for kwargs in ({"tuning": TurboVecTuning(oversample=20)}, {"defaults": TurboVecTuning(oversample=20)}):
        driver = _search_driver(oversample="20.0")

        result = await turbovec_search(driver, **_SEARCH, **kwargs)  # type: ignore[arg-type]

        assert not any("oversample" in w for w in result.warnings)


@pytest.mark.parametrize("where", ["tuning", "defaults"])
async def test_an_explicit_oversample_of_one_still_warns(where: str) -> None:
    # Review finding: explicitly asking for the low-recall value must not silence the caveat.
    driver = _search_driver(oversample="1.0")

    result = await turbovec_search(driver, **_SEARCH, **{where: TurboVecTuning(oversample=1)})  # type: ignore[arg-type]

    assert any("oversample is at its default of 1" in w for w in result.warnings)


async def test_the_oversample_value_is_read_in_the_search_statement_not_a_separate_call() -> None:
    # A separate probe could hit a different pooled connection than the search (review finding).
    driver = _search_driver()

    await turbovec_search(driver, **_SEARCH)  # type: ignore[arg-type]

    sql = driver.call_containing("AS distance")[0]
    assert "current_setting('turbovec.oversample', true) AS session_oversample" in sql
    assert not any(c[0].startswith("SELECT current_setting") for c in driver.calls)


async def test_with_no_rows_the_warning_falls_back_to_what_was_requested() -> None:
    quiet = await turbovec_search(
        _search_driver(rows=[]),
        **_SEARCH,
        tuning=TurboVecTuning(oversample=20),  # type: ignore[arg-type]
    )
    loud = await turbovec_search(_search_driver(rows=[]), **_SEARCH)  # type: ignore[arg-type]

    assert not any("oversample" in w for w in quiet.warnings)
    assert any("oversample" in w for w in loud.warnings)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"oversample": 0.99}, "oversample"),
        ({"oversample": 100.5}, "oversample"),
        ({"oversample": float("nan")}, "oversample"),
        ({"oversample": float("inf")}, "oversample"),
        ({"oversample": True}, "oversample"),
        ({"oversample": "20"}, "oversample"),
        ({"rerank_multiplier": 0.5}, "rerank_multiplier"),
        ({"rerank_multiplier": 1025}, "rerank_multiplier"),
        ({"search_k": 0}, "search_k"),
        ({"search_k": 100001}, "search_k"),
        ({"search_k": 1.5}, "search_k"),
        ({"search_k": True}, "search_k"),
        ({"probes": 0}, "probes"),
        ({"probes": 65537}, "probes"),
        ({"probes": "16"}, "probes"),
    ],
)
def test_tuning_rejects_values_outside_the_extensions_ranges(kwargs: dict[str, Any], message: str) -> None:
    with pytest.raises(TurboVecError, match=message):
        TurboVecTuning(**kwargs)


def test_tuning_accepts_the_range_boundaries() -> None:
    low = TurboVecTuning(oversample=1, rerank_multiplier=1, search_k=1, probes=1)
    high = TurboVecTuning(oversample=100, rerank_multiplier=1024, search_k=100000, probes=65536)

    assert low.assignments() == {"oversample": "1.0", "rerank_multiplier": "1.0", "search_k": "1", "probes": "1"}
    assert high.assignments() == {
        "oversample": "100.0",
        "rerank_multiplier": "1024.0",
        "search_k": "100000",
        "probes": "65536",
    }


def test_rendered_setting_values_are_only_numbers() -> None:
    rendered = TurboVecTuning(oversample=2.5, rerank_multiplier=16, search_k=32, probes=16).assignments()

    assert all(value.replace(".", "", 1).isdigit() for value in rendered.values())


async def test_the_search_tool_applies_call_arguments_over_server_defaults() -> None:
    routes = {
        "JOIN pg_namespace n ON n.oid = e.extnamespace": [{"schema": "turbovec"}],
        "FROM pg_attribute a": [{"typname": "vector", "type_schema": "turbovec", "type_extension": "pg_turbovec"}],
        "AND n.nspname = %s AND t.relname = %s": [_index_row()],
        "AS distance": [{"c_0": 1, "distance": -2.5, "session_oversample": "4.0"}],
    }
    driver = FakeRoutingDriver(routes)
    settings = load_settings(
        {"MCPG_DATABASE_URL": _DB, "MCPG_TURBOVEC_SEARCH_K": "500", "MCPG_TURBOVEC_OVERSAMPLE": "4"}
    )
    server = create_server(settings, database=FakeDatabase(driver))  # type: ignore[arg-type]
    args = {"schema": "public", "table": "items", "column": "emb", "query_vector": [1.0], "columns": ["id"]}
    async with create_connected_server_and_client_session(server) as client:
        defaults_only = await client.call_tool("turbovec_search", args)
        overridden = await client.call_tool("turbovec_search", {**args, "oversample": 20, "probes": 8})

    assert defaults_only.structured_content["settings_applied"] == {"oversample": "4.0", "search_k": "500"}
    assert overridden.structured_content["settings_applied"] == {
        "oversample": "20.0",
        "search_k": "500",
        "probes": "8",
    }
    sent = [q for q, _p, _r in driver.calls if "AS distance" in q]
    assert sent[1].startswith("SET LOCAL turbovec.oversample = 20.0; SET LOCAL turbovec.search_k = 500; ")


async def test_the_search_tool_rejects_an_out_of_range_setting_without_touching_the_database() -> None:
    driver = FakeRoutingDriver({})
    server = create_server(_READ, database=FakeDatabase(driver))  # type: ignore[arg-type]
    async with create_connected_server_and_client_session(server) as client:
        result = await client.call_tool(
            "turbovec_search",
            {
                "schema": "public",
                "table": "t",
                "column": "e",
                "query_vector": [1.0],
                "columns": ["id"],
                "oversample": 500,
            },
        )

    assert result.is_error and "oversample" in str(result.content)
    assert driver.calls == []  # rejected at the tool boundary, before any SQL


# --------------------------------------------------------------------------
# Hardening found in review (verified against the real extension)
# --------------------------------------------------------------------------


async def test_a_user_defined_type_that_merely_shares_the_name_is_refused() -> None:
    # Casting it to real[] would run its cast function with the pool's privileges.
    column = _column("vector", "evil", owner=None)

    with pytest.raises(TurboVecError, match=r"has type evil\.vector"):
        await turbovec_search(_search_driver(column=column), **_SEARCH)  # type: ignore[arg-type]
    db = _Database(column=_column("halfvec", "evil", owner=None))
    with pytest.raises(TurboVecError, match=r"has type evil\.halfvec"):
        await create_turbovec_index(db, **_CREATE)  # type: ignore[arg-type]
    assert db.ddl == []


async def test_a_type_owned_by_another_extension_is_refused() -> None:
    with pytest.raises(TurboVecError, match="has type"):
        await turbovec_search(_search_driver(column=_column("vector", "public", owner="other_ext")), **_SEARCH)  # type: ignore[arg-type]


async def test_the_column_type_is_looked_up_by_owning_extension() -> None:
    driver = _search_driver()

    await turbovec_search(driver, **_SEARCH)  # type: ignore[arg-type]

    assert "pg_depend" in driver.call_containing("FROM pg_attribute a")[0]


async def test_a_column_named_like_the_extension_schema_does_not_corrupt_the_cast() -> None:
    # Review finding: a global str.replace on the column name also rewrote the cast's schema qualifier.
    driver = _search_driver(column=_column("vector", "public"), index_rows=[_expr_row("turbovec")])

    await turbovec_search(driver, **{**_SEARCH, "column": "turbovec"})  # type: ignore[arg-type]

    sql = driver.call_containing("AS distance")[0]
    assert '((t."turbovec"::real[])::"turbovec".vector) OPERATOR("turbovec".<#>)' in sql
    assert '"t."' not in sql


async def test_create_reads_the_column_type_on_the_primary() -> None:
    db = _Database()

    await create_turbovec_index(db, **_CREATE)  # type: ignore[arg-type]

    assert db.driver().call_containing("FROM pg_attribute a")[2] is False  # not read-only, so not a replica


async def test_search_reads_the_column_type_read_only() -> None:
    driver = _search_driver()

    await turbovec_search(driver, **_SEARCH)  # type: ignore[arg-type]

    assert driver.call_containing("FROM pg_attribute a")[2] is True


@pytest.mark.parametrize("override", [{"is_valid": False}, {"is_partial": True}])
async def test_an_invalid_or_partial_index_does_not_count_as_coverage(override: dict[str, Any]) -> None:
    driver = _search_driver(index_rows=[_index_row(**override)])

    result = await turbovec_search(driver, **_SEARCH)  # type: ignore[arg-type]

    flagged = [w for w in result.warnings if "No usable pg_turbovec index" in w]
    assert len(flagged) == 1 and "invalid or partial index covering it was not counted" in flagged[0]


async def test_a_valid_index_still_counts_when_an_invalid_one_exists_too() -> None:
    rows = [_index_row(index="bad", is_valid=False), _index_row(index="good")]
    driver = _search_driver(index_rows=rows)

    result = await turbovec_search(driver, **_SEARCH)  # type: ignore[arg-type]

    assert not any("No usable" in w for w in result.warnings)


async def test_a_quoted_column_name_is_matched_the_way_postgres_renders_it() -> None:
    # pg_get_indexdef quotes names that need it; the match uses the database's own quote_ident.
    definition = (
        'CREATE INDEX items_x ON public.items USING turbovec (((("My Col")::real[])::turbovec.vector) '
        "turbovec.vec_cosine_ops)"
    )
    driver = _search_driver(
        column=_column("vector", "public"),
        index_rows=[_expr_row("x", definition=definition)],
        quoted='"My Col"',
    )

    result = await turbovec_search(driver, **{**_SEARCH, "column": "My Col"}, metric="cosine")  # type: ignore[arg-type]

    assert not any("No usable" in w for w in result.warnings)
    assert driver.call_containing("quote_ident(")[1] == ["My Col"]


async def test_a_failed_build_that_is_still_running_is_not_reported_as_a_leftover() -> None:
    db = _Database(fail_with=RuntimeError("could not create unique index"))
    db.driver().handlers.append(("NOT ix.indisvalid", [{"ours": True, "building": True}]))

    with pytest.raises(TurboVecError) as excinfo:
        await create_turbovec_index(db, **_CREATE)  # type: ignore[arg-type]

    message = str(excinfo.value)
    assert "still in progress" in message and "DROP INDEX" not in message


async def test_the_identifier_quoting_goes_through_the_shared_helper() -> None:
    db = _Database()

    with pytest.raises(TurboVecError):
        await create_turbovec_index(db, schema="s", table="t", column="c", index="x" * 64)  # type: ignore[arg-type]
    assert db.ddl == []


async def test_an_invalid_index_of_the_same_name_on_another_table_is_a_name_conflict_not_a_leftover() -> None:
    db = _Database(fail_with=RuntimeError("relation already exists"))
    db.driver().handlers.append(("NOT ix.indisvalid", [{"ours": False, "building": False}]))

    with pytest.raises(TurboVecError) as excinfo:
        await create_turbovec_index(db, **_CREATE)  # type: ignore[arg-type]

    message = str(excinfo.value)
    assert "another table or with another access method" in message and "DROP INDEX" not in message


async def test_the_failed_build_lookup_is_scoped_to_this_table_this_database_and_the_turbovec_access_method() -> None:
    db = _Database(fail_with=RuntimeError("boom"))

    with pytest.raises(TurboVecError):
        await create_turbovec_index(db, **_CREATE)  # type: ignore[arg-type]

    sql, params, readonly = db.driver().call_containing("NOT ix.indisvalid")
    assert "am.amname = 'turbovec'" in sql and "p.datname = current_database()" in sql
    assert params == ["items", "public", "items_emb_ip"] and readonly is False


async def test_an_untuned_search_survives_a_percent_sign_in_an_identifier() -> None:
    # psycopg parses SQL that carries parameters for placeholders; a literal % in a quoted name must be doubled.
    driver = _search_driver(index_rows=[_index_row(columns=["e%m"])])

    await turbovec_search(
        driver,  # type: ignore[arg-type]
        schema="s%x",
        table="t%x",
        column="e%m",
        query_vector=[1.0],
        columns=["c%d"],
    )

    sql, params, _ = driver.call_containing("AS distance")
    assert 't."e%%m"' in sql and '"s%%x"."t%%x"' in sql and 't."c%%d" AS "c_0"' in sql
    assert sql.count("%s") == 3 and params is not None and len(params) == 3  # the real placeholders are intact


async def test_a_tuned_search_sends_identifiers_unescaped_because_it_has_no_parameters() -> None:
    driver = _search_driver(index_rows=[_index_row(columns=["e%m"])])

    await turbovec_search(  # type: ignore[arg-type]
        driver, **{**_SEARCH, "column": "e%m", "table": "t%x"}, tuning=TurboVecTuning(oversample=20)
    )

    sql, params, _ = driver.call_containing("AS distance")
    assert params is None and 't."e%m"' in sql and "%%" not in sql


async def test_the_create_tool_clears_the_cache_even_when_the_build_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    # A failed concurrent build can leave an INVALID index, so cached catalog reads may be stale.
    from unittest.mock import AsyncMock

    from mcpg.cache import CacheManager

    clear = AsyncMock()
    monkeypatch.setattr(CacheManager, "clear", clear)
    routes = {
        "JOIN pg_namespace n ON n.oid = e.extnamespace": [{"schema": "turbovec"}],
        "FROM pg_attribute a": [{"typname": "vector", "type_schema": "turbovec", "type_extension": "pg_turbovec"}],
    }
    server = create_server(_DDL, database=FakeDatabase(FakeRoutingDriver(routes), unmanaged_fail=True))  # type: ignore[arg-type]
    async with create_connected_server_and_client_session(server) as client:
        result = await client.call_tool(
            "create_turbovec_index", {"schema": "public", "table": "items", "column": "emb", "index_name": "i"}
        )

    assert result.is_error and "CREATE INDEX failed" in str(result.content)
    clear.assert_awaited_once()


async def test_whole_index_health_is_refused_under_tenant_roles() -> None:
    tenant = load_settings({"MCPG_DATABASE_URL": _DB, "MCPG_DEFAULT_ROLE": "tenant_a"})
    server = create_server(tenant, database=FakeDatabase(FakeRoutingDriver({})))  # type: ignore[arg-type]
    async with create_connected_server_and_client_session(server) as client:
        result = await client.call_tool("get_turbovec_index_health", {"schema": "public", "index": "i"})

    assert result.is_error
    assert "get_turbovec_index_health is disabled" in str(result.content)
    assert "row-level security" in str(result.content)


async def test_audit_omits_the_category_when_the_extension_is_absent() -> None:
    assert await audit_turbovec_indexes(_Driver(installed=False)) is None  # type: ignore[arg-type]


async def test_audit_is_good_with_only_valid_indexes() -> None:
    driver = _Driver(handlers=[(_BY_INDEX, [_index_row()]), ("ORDER BY", [_index_row()])])

    result = await audit_turbovec_indexes(driver)  # type: ignore[arg-type]

    assert result.status == "GOOD" and result.score == 100


async def test_audit_flags_an_invalid_index() -> None:
    driver = _Driver(handlers=[("ORDER BY", [_index_row(is_valid=False)])])

    result = await audit_turbovec_indexes(driver)  # type: ignore[arg-type]

    assert [m.name for m in result.metrics] == ["pg_turbovec:invalid_indexes"]
    assert result.status == "WARNING" and result.score == 70


_RECALL = {"schema": "public", "table": "items", "column": "emb", "id_column": "id", "k": 3, "sample_size": 2}


def _recall_driver(*, ann: list[int], truth: list[int], index_rows: Any = None) -> _Driver:
    ids = lambda xs: [{"id": x} for x in xs]  # noqa: E731
    return _Driver(
        handlers=[
            _column(),
            (_BY_TABLE, index_rows if index_rows is not None else [_index_row()]),
            ("AS vec", [{"id": 1, "vec": "[0.5,1]"}, {"id": 2, "vec": "[1e-3,-2.5]"}]),
            ("EXPLAIN", [{"QUERY PLAN": "Index Scan using items_emb_ip on items t"}]),
            ("enable_indexscan = off", ids(truth)),
            ("OPERATOR(", ids(ann)),
        ]
    )


async def test_recall_is_the_overlap_between_the_index_and_the_exact_scan() -> None:
    report = await turbovec_recall_at_k(_recall_driver(ann=[1, 2, 9], truth=[1, 2, 3]), **_RECALL)  # type: ignore[arg-type]

    assert report.mean_recall == pytest.approx(2 / 3)
    assert (report.k, report.sample_size, report.metric) == (3, 2, "inner_product")


async def test_recall_applies_the_tuning_to_the_index_query_only() -> None:
    driver = _recall_driver(ann=[1, 2, 3], truth=[1, 2, 3])

    report = await turbovec_recall_at_k(
        driver,
        **_RECALL,
        tuning=TurboVecTuning(oversample=20, search_k=500),  # type: ignore[arg-type]
    )

    exact = [c for c in driver.calls if "enable_indexscan = off" in c[0]]
    ann = [c for c in driver.calls if "OPERATOR(" in c[0] and "enable_indexscan" not in c[0]]
    assert ann and exact
    assert all(
        c[0].startswith("SET LOCAL turbovec.oversample = 20.0; SET LOCAL turbovec.search_k = 500; ") for c in ann
    )
    assert all("turbovec." not in c[0].split("SELECT")[0] for c in exact)
    assert all(c[2] is True for c in driver.calls)  # every statement is read-only
    assert report.settings_applied == {"oversample": "20.0", "search_k": "500"}
    assert not any("oversample" in w for w in report.warnings)


async def test_recall_warns_when_no_index_makes_it_trivial_and_when_oversample_is_low() -> None:
    report = await turbovec_recall_at_k(
        _recall_driver(ann=[1], truth=[1], index_rows=[]),
        **_RECALL,  # type: ignore[arg-type]
    )

    assert any("exact sequential scan" in w for w in report.warnings)
    assert any("oversample" in w for w in report.warnings)


async def test_recall_refuses_a_sampled_vector_that_is_not_a_plain_number_list() -> None:
    driver = _recall_driver(ann=[1], truth=[1])
    driver.handlers.insert(0, ("AS vec", [{"id": 1, "vec": "[1]'; DROP TABLE x; --"}]))

    with pytest.raises(TurboVecError, match="bracketed list of numbers"):
        await turbovec_recall_at_k(driver, **_RECALL)  # type: ignore[arg-type]

    assert not any("DROP" in c[0] for c in driver.calls if "OPERATOR(" in c[0])


@pytest.mark.parametrize(
    "override",
    [
        {"k": 0},
        {"k": 1001},
        {"sample_size": 0},
        {"sample_size": 101},
        {"sample_size": True},
        {"metric": "hamming"},
        {"id_column": ""},
    ],
)
async def test_recall_rejects_bad_arguments_before_touching_the_database(override: dict[str, Any]) -> None:
    driver = _recall_driver(ann=[1], truth=[1])

    with pytest.raises(TurboVecError):
        await turbovec_recall_at_k(driver, **{**_RECALL, **override})  # type: ignore[arg-type]

    assert driver.calls == []


async def test_recall_with_no_rows_reports_zero_samples() -> None:
    driver = _recall_driver(ann=[1], truth=[1])
    driver.handlers.insert(0, ("AS vec", []))

    report = await turbovec_recall_at_k(driver, **_RECALL)  # type: ignore[arg-type]

    assert (report.sample_size, report.mean_recall) == (0, 0.0)


def test_the_tenant_guard_also_covers_an_oidc_role_claim() -> None:
    require_untenanted(None, (), oidc_role_claim=None)
    with pytest.raises(TurboVecError, match="MCPG_OIDC_ROLE_CLAIM"):
        require_untenanted(None, (), oidc_role_claim="role")


async def test_health_is_refused_for_an_oidc_tenant_but_allowed_on_a_secondary() -> None:
    oidc = load_settings(
        {
            "MCPG_DATABASE_URL": _DB,
            "MCPG_OIDC_ISSUER": "https://i",
            "MCPG_OIDC_AUDIENCE": "a",
            "MCPG_OIDC_ROLE_CLAIM": "role",
        }
    )
    server = create_server(oidc, database=FakeDatabase(FakeRoutingDriver({})))  # type: ignore[arg-type]
    async with create_connected_server_and_client_session(server) as client:
        refused = await client.call_tool("get_turbovec_index_health", {"schema": "public", "index": "i"})
        secondary = await client.call_tool(
            "get_turbovec_index_health", {"schema": "public", "index": "i", "database": "primary"}
        )

    assert refused.is_error and "MCPG_OIDC_ROLE_CLAIM" in str(refused.content)
    assert "is disabled" in str(secondary.content)  # "primary" is still the primary; the gate applies to it too


async def test_recall_excludes_null_vectors_from_both_scans() -> None:
    driver = _recall_driver(ann=[1], truth=[1])

    await turbovec_recall_at_k(driver, **_RECALL)  # type: ignore[arg-type]

    scans = [c[0] for c in driver.calls if "OPERATOR(" in c[0] and "EXPLAIN" not in c[0]]
    assert scans and all('"emb" IS NOT NULL' in s for s in scans)


async def test_recall_warns_when_the_planner_did_not_use_an_index() -> None:
    driver = _recall_driver(ann=[1, 2, 3], truth=[1, 2, 3])
    driver.handlers.insert(0, ("EXPLAIN", [{"QUERY PLAN": "Seq Scan on items t"}]))

    report = await turbovec_recall_at_k(driver, **_RECALL)  # type: ignore[arg-type]

    assert report.mean_recall == 1.0
    assert any("planner did not use an index scan" in w for w in report.warnings)
    assert sum("EXPLAIN" in c[0] for c in driver.calls) == 1  # checked once, not per sample


async def test_recall_reads_the_oversample_the_queries_actually_ran_with() -> None:
    # No per-call or server value, but the session (or database) already sets oversample = 20.
    driver = _recall_driver(ann=[1, 2, 3], truth=[1, 2, 3])
    driver.handlers.insert(0, ("OPERATOR(", [{"id": 1, "session_oversample": "20"}]))

    report = await turbovec_recall_at_k(driver, **_RECALL)  # type: ignore[arg-type]

    assert not any("oversample" in w for w in report.warnings)


async def test_audit_omits_the_category_when_the_index_probe_fails() -> None:
    driver = _Driver(handlers=[("ORDER BY", RuntimeError("boom"))])

    assert await audit_turbovec_indexes(driver) is None  # type: ignore[arg-type]
