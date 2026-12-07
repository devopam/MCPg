"""Unit tests for the pg_textsearch module (BM25 introspection, search, DDL, maintenance).

The expected behaviours here were verified against a real pg_textsearch 1.6.0
on PostgreSQL 19.0 (see ``docs/pg_textsearch.md``); the integration test
re-checks them whenever the extension is available.
"""

from __future__ import annotations

from typing import Any

import pytest
from _fakes import FakeDatabase, FakeRoutingDriver
from _mcp_test_helpers import create_connected_server_and_client_session

from mcpg.config import load_settings
from mcpg.pg_textsearch import (
    TextSearchError,
    create_textsearch_index,
    get_textsearch_index_metadata,
    get_textsearch_index_stats,
    get_textsearch_status,
    list_textsearch_indexes,
    maintain_textsearch_index,
    textsearch_run,
)
from mcpg.server import create_server
from mcpg.sql import SqlDriver

_EXT_CHECK = "SELECT 1 AS present FROM pg_extension WHERE extname = %s"


class _Driver:
    """SqlDriver double: answers the extension probe, then routes by substring."""

    def __init__(self, *, installed: bool = True, handlers: list[tuple[str, Any]] | None = None) -> None:
        self.installed = installed
        self.handlers = handlers or []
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
        if _EXT_CHECK in query:
            return [SqlDriver.RowResult(cells={"present": 1})] if self.installed else []
        for substring, rows in self.handlers:
            if substring in query:
                if isinstance(rows, Exception):
                    raise rows
                return [SqlDriver.RowResult(cells=dict(r)) for r in rows]
        return []

    def non_probe_calls(self) -> list[tuple[str, list[Any] | None, bool]]:
        return [c for c in self.calls if _EXT_CHECK not in c[0]]

    def call_containing(self, text: str) -> tuple[str, list[Any] | None, bool]:
        return next(c for c in self.calls if text in c[0])


_INDEX_ROW = {
    "schema": "public",
    "index": "docs_bm25",
    "table": "docs",
    "columns": ["body"],
    "reloptions": ["text_config=english", "k1=1.2", "b=0.75", "future_option=x"],
    "definition": "CREATE INDEX docs_bm25 ON public.docs USING bm25 (body)",
    "size_bytes": 8192,
    "is_partial": False,
}
_META = ("AND n.nspname = %s", [_INDEX_ROW])


# --------------------------------------------------------------------------
# Introspection
# --------------------------------------------------------------------------


async def test_list_is_empty_and_does_no_catalog_work_when_the_extension_is_absent() -> None:
    driver = _Driver(installed=False)

    assert await list_textsearch_indexes(driver) == []  # type: ignore[arg-type]
    assert driver.non_probe_calls() == []


async def test_list_maps_rows_and_parses_reloptions() -> None:
    driver = _Driver(handlers=[("ORDER BY n.nspname", [_INDEX_ROW])])

    [info] = await list_textsearch_indexes(driver)  # type: ignore[arg-type]

    assert (info.schema, info.index, info.table, info.columns) == ("public", "docs_bm25", "docs", ["body"])
    assert (info.text_config, info.k1, info.b) == ("english", 1.2, 0.75)
    assert info.size_bytes == 8192
    assert info.is_partial is False
    assert info.definition is not None and "USING bm25" in info.definition
    # Options the module does not know about stay reachable.
    assert info.index_options["future_option"] == "x"
    assert all(readonly for _q, _p, readonly in driver.calls)


async def test_list_tolerates_malformed_reloptions() -> None:
    row = {**_INDEX_ROW, "reloptions": ["k1=not-a-number", "no-equals", "=novalue", None, "b=nan"]}
    driver = _Driver(handlers=[("ORDER BY n.nspname", [row])])

    [info] = await list_textsearch_indexes(driver)  # type: ignore[arg-type]

    assert info.k1 is None
    assert info.b is None


async def test_metadata_binds_schema_and_index_as_parameters() -> None:
    driver = _Driver(handlers=[_META])

    info = await get_textsearch_index_metadata(driver, "public", "docs_bm25")  # type: ignore[arg-type]

    assert info.index == "docs_bm25"
    assert driver.non_probe_calls()[-1][1] == ["public", "docs_bm25"]


async def test_metadata_errors_when_the_index_is_missing_or_the_extension_absent() -> None:
    with pytest.raises(TextSearchError, match="no pg_textsearch"):
        await get_textsearch_index_metadata(_Driver(), "public", "nope")  # type: ignore[arg-type]
    with pytest.raises(TextSearchError, match="not installed"):
        await get_textsearch_index_metadata(_Driver(installed=False), "public", "x")  # type: ignore[arg-type]


async def test_metadata_rejects_invalid_identifiers() -> None:
    with pytest.raises(TextSearchError):
        await get_textsearch_index_metadata(_Driver(), "", "x")  # type: ignore[arg-type]


# --------------------------------------------------------------------------
# Status
# --------------------------------------------------------------------------


def _status_driver(
    *,
    installed: bool = True,
    available: bool = True,
    libs: str | None = "pg_textsearch",
    lib_version: str | None = "1.6.0",
    version: str = "1.6.0",
) -> _Driver:
    handlers: list[tuple[str, Any]] = [
        ("SELECT extversion", [{"extversion": version}] if installed else []),
        ("pg_available_extensions", [{"default_version": "1.6.0"}] if available else []),
        ("shared_preload_libraries", [{"libs": libs, "lib_version": lib_version, "cfg": "pg_catalog.english"}]),
        ("count(*) AS n", [{"n": 3}]),
    ]
    return _Driver(handlers=handlers)


async def test_status_when_the_extension_files_are_not_installed_on_the_server() -> None:
    driver = _status_driver(installed=False, available=False, libs="")

    status = await get_textsearch_status(driver)  # type: ignore[arg-type]

    assert (status.installed, status.available) == (False, False)
    assert "not available on this server" in status.notes[0]


async def test_status_explains_that_create_extension_fails_without_preload() -> None:
    driver = _status_driver(installed=False, libs="pg_stat_statements", lib_version=None)

    status = await get_textsearch_status(driver)  # type: ignore[arg-type]

    assert (status.installed, status.available, status.preloaded) == (False, True, False)
    assert "shared_preload_libraries" in status.notes[0]
    assert "library not loaded" in status.notes[0]


async def test_status_when_available_and_preloaded_but_not_created() -> None:
    status = await get_textsearch_status(_status_driver(installed=False))  # type: ignore[arg-type]

    assert status.preloaded is True
    assert "enable_extension" in status.notes[0]


async def test_status_reports_versions_config_and_index_count() -> None:
    driver = _status_driver(libs="pg_stat_statements, pg_textsearch")

    status = await get_textsearch_status(driver)  # type: ignore[arg-type]

    assert (status.installed, status.available) == (True, True)
    assert (status.version, status.library_version) == ("1.6.0", "1.6.0")
    assert status.preloaded is True
    assert status.default_text_search_config == "pg_catalog.english"
    assert status.index_count == 3
    assert not any("restart" in n or "not loaded" in n for n in status.notes)
    assert any("row-level security" in n for n in status.notes)


async def test_status_warns_when_the_library_is_not_loaded() -> None:
    status = await get_textsearch_status(_status_driver(libs="", lib_version=None))  # type: ignore[arg-type]

    assert status.installed is True
    assert status.preloaded is False
    assert "library is not loaded" in status.notes[0]


async def test_status_warns_about_a_library_extension_version_mismatch() -> None:
    status = await get_textsearch_status(_status_driver(version="1.7.0", lib_version="1.6.0"))  # type: ignore[arg-type]

    assert "differs from extension version 1.7.0" in status.notes[0]
    assert "restart" in status.notes[0]


@pytest.mark.parametrize("libs", [None, "", "pg_stat_statements", "pg_textsearch_other"])
async def test_status_preload_detection_matches_whole_names_only(libs: str | None) -> None:
    status = await get_textsearch_status(_status_driver(libs=libs))  # type: ignore[arg-type]

    assert status.preloaded is False


# --------------------------------------------------------------------------
# textsearch_run
# --------------------------------------------------------------------------


def _hit_row(distance: float, body: str) -> dict[str, Any]:
    return {"c_0": body, "distance": distance}


_RUN = {"schema": "public", "table": "docs", "column": "body", "index": "docs_bm25", "query": "jaundice"}


async def test_run_without_a_tsquery_ranks_only() -> None:
    driver = _Driver(handlers=[_META, ("to_bm25query", [_hit_row(-2.5, "a"), _hit_row(-1.0, "b")])])

    result = await textsearch_run(driver, **_RUN)  # type: ignore[arg-type]

    sql, params, readonly = driver.non_probe_calls()[-1]
    assert readonly is True
    assert "WHERE" not in sql
    assert 't."body" <@> to_bm25query(%s, %s)' in sql
    assert sql.count("to_bm25query(%s, %s)") == 2  # projection + ORDER BY
    assert "ORDER BY" in sql and sql.rstrip().endswith("LIMIT %s")
    assert params == ["jaundice", "public.docs_bm25", "jaundice", "public.docs_bm25", 10]
    # Larger is better: the score is the negated <@> distance.
    assert [h.score for h in result.hits] == [2.5, 1.0]
    assert result.hits[0].row == {"body": "a"}
    assert result.effective_tsquery is None
    assert result.index == "public.docs_bm25"


async def test_run_drops_zero_score_rows() -> None:
    # A seq-scan plan on a small table also yields non-matching rows with distance 0.
    rows = [_hit_row(-2.0, "a"), _hit_row(0, "b"), _hit_row(0.0, "c")]
    driver = _Driver(handlers=[_META, ("to_bm25query", rows)])

    result = await textsearch_run(driver, **_RUN)  # type: ignore[arg-type]

    assert [h.row["body"] for h in result.hits] == ["a"]


async def test_run_filters_with_the_indexs_own_text_config_by_default() -> None:
    driver = _Driver(
        handlers=[
            _META,
            ("::text AS q", [{"q": "'jaundic' & 'neonat'"}]),
            ("to_bm25query", [_hit_row(-1.0, "a")]),
        ]
    )

    result = await textsearch_run(
        driver,  # type: ignore[arg-type]
        **_RUN,
        tsquery="jaundice & neonatal",
        tsquery_mode="websearch_to_tsquery",
        limit=5,
    )

    # The index was built WITH (text_config=english), so the filter uses it: the
    # planner only pushes the tsquery into the BM25 index when the configs match.
    preview_sql, preview_params, _ = driver.non_probe_calls()[1]
    assert preview_sql == "SELECT websearch_to_tsquery(%s::regconfig, %s)::text AS q"
    assert preview_params == ["english", "jaundice & neonatal"]
    sql, params, _ = driver.non_probe_calls()[-1]
    assert 'WHERE t."body" @@ websearch_to_tsquery(%s::regconfig, %s)' in sql
    assert params == [
        "jaundice",
        "public.docs_bm25",
        "english",
        "jaundice & neonatal",
        "jaundice",
        "public.docs_bm25",
        5,
    ]
    assert result.effective_tsquery == "'jaundic' & 'neonat'"
    assert result.text_config == "english"


async def test_run_lets_the_caller_override_the_config() -> None:
    driver = _Driver(handlers=[_META, ("::text AS q", [{"q": "'x'"}]), ("to_bm25query", [])])

    result = await textsearch_run(driver, **_RUN, tsquery="x", text_config="simple")  # type: ignore[arg-type]

    assert driver.non_probe_calls()[1][1] == ["simple", "x"]
    assert result.text_config == "simple"


async def test_run_falls_back_to_the_single_argument_form_when_the_index_has_no_config() -> None:
    row = {**_INDEX_ROW, "reloptions": ["k1=1.2"]}
    driver = _Driver(handlers=[("AND n.nspname = %s", [row]), ("::text AS q", [{"q": "'x'"}]), ("to_bm25query", [])])

    result = await textsearch_run(driver, **_RUN, tsquery="x")  # type: ignore[arg-type]

    assert driver.non_probe_calls()[1][0] == "SELECT to_tsquery(%s)::text AS q"
    assert "::regconfig" not in driver.non_probe_calls()[-1][0]
    assert result.text_config is None


async def test_run_selects_the_requested_columns() -> None:
    row = {"c_0": 7, "c_1": "title", "distance": -3.0}
    driver = _Driver(handlers=[_META, ("to_bm25query", [row])])

    result = await textsearch_run(driver, **_RUN, columns=["id", "title"])  # type: ignore[arg-type]

    assert result.hits[0].row == {"id": 7, "title": "title"}
    assert 't."id" AS "c_0", t."title" AS "c_1"' in driver.non_probe_calls()[-1][0]


async def test_run_quotes_identifiers_instead_of_trusting_them() -> None:
    driver = _Driver(handlers=[_META, ("to_bm25query", [])])

    await textsearch_run(
        driver,  # type: ignore[arg-type]
        schema='s"x',
        table="t;drop table users",
        column="b ody",
        index="i",
        query="q",
    )

    sql = driver.non_probe_calls()[-1][0]
    assert '"s""x"."t;drop table users"' in sql
    assert 't."b ody"' in sql
    assert "drop table users AS" not in sql  # stayed inside the quoted identifier


async def test_run_surfaces_a_tsquery_that_does_not_parse() -> None:
    driver = _Driver(handlers=[_META, ("::text AS q", RuntimeError("syntax error in tsquery"))])

    with pytest.raises(TextSearchError, match="tsquery did not parse"):
        await textsearch_run(driver, **_RUN, tsquery="((")  # type: ignore[arg-type]


async def test_run_wraps_a_failing_search_in_a_typed_error() -> None:
    driver = _Driver(handlers=[_META, ("to_bm25query", RuntimeError('index "t.nope" does not exist'))])

    with pytest.raises(TextSearchError, match=r"search failed: index .* does not exist"):
        await textsearch_run(driver, **_RUN)  # type: ignore[arg-type]


async def test_run_errors_clearly_when_the_index_does_not_exist() -> None:
    with pytest.raises(TextSearchError, match="no pg_textsearch"):
        await textsearch_run(_Driver(), **_RUN)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"limit": 0}, "limit"),
        ({"limit": 1001}, "limit"),
        ({"limit": True}, "limit"),
        ({"query": "   "}, "query"),
        ({"tsquery": ""}, "tsquery"),
        ({"tsquery": "x", "tsquery_mode": "to_tsvector"}, "tsquery_mode"),
        ({"tsquery": "x", "text_config": "english'); DROP"}, "text_config"),
        ({"columns": ["ok", ""]}, "column"),
    ],
)
async def test_run_validates_its_arguments(kwargs: dict[str, Any], message: str) -> None:
    driver = _Driver()

    with pytest.raises(TextSearchError, match=message):
        await textsearch_run(driver, **{**_RUN, **kwargs})  # type: ignore[arg-type]
    assert driver.calls == []  # rejected before any SQL ran


async def test_run_errors_when_the_extension_is_absent() -> None:
    with pytest.raises(TextSearchError, match="not installed"):
        await textsearch_run(_Driver(installed=False), **_RUN)  # type: ignore[arg-type]


# --------------------------------------------------------------------------
# Stats + maintenance
# --------------------------------------------------------------------------

_SUMMARY = """Index: public.docs_bm25

Corpus Statistics:
  total_docs: 6
  total_len: 29
  avg_doc_len: 4.83

BM25 Parameters:
  k1: 1.20
  b: 0.75
"""


def _stats_driver() -> _Driver:
    return _Driver(
        handlers=[
            _META,
            ("bm25_summarize_index", [{"s": _SUMMARY}]),
            ("bm25_needs_compaction", [{"n": False}]),
            ("bm25_level_counts", [{"lc": [1, 0, 0, 0, 0, 0, 0, 0]}]),
        ]
    )


async def test_stats_parse_the_summary_and_keep_the_raw_text() -> None:
    stats = await get_textsearch_index_stats(_stats_driver(), "public", "docs_bm25")  # type: ignore[arg-type]

    assert (stats.total_docs, stats.avg_doc_len, stats.k1, stats.b) == (6, 4.83, 1.2, 0.75)
    assert stats.size_bytes == 8192
    assert stats.level_counts == [1, 0, 0, 0, 0, 0, 0, 0]
    assert stats.needs_compaction is False
    assert "Corpus Statistics" in stats.summary


async def test_stats_tolerate_an_unparseable_summary() -> None:
    driver = _Driver(
        handlers=[_META, ("bm25_summarize_index", [{"s": "surprise"}]), ("bm25_needs_compaction", [{"n": True}])]
    )

    stats = await get_textsearch_index_stats(driver, "public", "docs_bm25")  # type: ignore[arg-type]

    assert (stats.total_docs, stats.avg_doc_len) == (None, None)
    assert stats.needs_compaction is True
    assert stats.summary == "surprise"


async def test_stats_pass_the_index_as_a_bound_qualified_name() -> None:
    driver = _stats_driver()

    await get_textsearch_index_stats(driver, "public", "docs_bm25")  # type: ignore[arg-type]

    assert driver.call_containing("bm25_summarize_index")[1] == ["public.docs_bm25"]
    assert driver.call_containing("bm25_level_counts")[1] == ['"public"."docs_bm25"']


_IS_BM25 = "am.amname = 'bm25' AND n.nspname = %s AND c.relname = %s"


def _maintain_driver(*, is_bm25: bool = True) -> _Driver:
    return _Driver(
        handlers=[
            (_IS_BM25, [{"ok": 1}] if is_bm25 else []),
            ("bm25_level_counts", [{"lc": [0, 1, 0, 0, 0, 0, 0, 0]}]),
            ("bm25_compact", [{"r": None}]),
            ("bm25_force_merge", [{"r": None}]),
            ("bm25_spill_index", [{"r": 4}]),
        ]
    )


@pytest.mark.parametrize(
    ("action", "function", "argument"),
    [
        ("compact", "bm25_compact", '"public"."docs_bm25"'),
        ("merge", "bm25_force_merge", "public.docs_bm25"),
        ("spill", "bm25_spill_index", "public.docs_bm25"),
    ],
)
async def test_maintain_runs_the_matching_function(action: str, function: str, argument: str) -> None:
    driver = _maintain_driver()

    result = await maintain_textsearch_index(driver, schema="public", index="docs_bm25", action=action)  # type: ignore[arg-type]

    sql, params, readonly = driver.call_containing(f"SELECT {function}(")
    assert params == [argument]
    assert readonly is False
    assert (result.action, result.function) == (action, function)
    assert result.level_counts_before == [0, 1, 0, 0, 0, 0, 0, 0]
    assert result.level_counts_after == [0, 1, 0, 0, 0, 0, 0, 0]
    assert sql.startswith(f"SELECT {function}(")


async def test_maintain_returns_the_spill_page_count() -> None:
    result = await maintain_textsearch_index(
        _maintain_driver(),  # type: ignore[arg-type]
        schema="public",
        index="docs_bm25",
        action="spill",
    )

    assert result.result == 4


async def test_maintain_refuses_anything_that_is_not_a_bm25_index() -> None:
    driver = _maintain_driver(is_bm25=False)

    with pytest.raises(TextSearchError, match="not a pg_textsearch"):
        await maintain_textsearch_index(driver, schema="public", index="some_table", action="compact")  # type: ignore[arg-type]
    assert not any("SELECT bm25_compact(" in c[0] for c in driver.calls)


async def test_maintain_validates_the_action_and_identifiers_before_any_sql() -> None:
    driver = _maintain_driver()

    with pytest.raises(TextSearchError, match="action must be one of"):
        await maintain_textsearch_index(driver, schema="public", index="i", action="drop")  # type: ignore[arg-type]
    with pytest.raises(TextSearchError):
        await maintain_textsearch_index(driver, schema="", index="i", action="compact")  # type: ignore[arg-type]
    assert driver.calls == []


async def test_maintain_requires_the_extension() -> None:
    with pytest.raises(TextSearchError, match="not installed"):
        await maintain_textsearch_index(
            _Driver(installed=False),  # type: ignore[arg-type]
            schema="public",
            index="i",
            action="compact",
        )


async def test_maintain_wraps_failures() -> None:
    driver = _Driver(
        handlers=[
            (_IS_BM25, [{"ok": 1}]),
            ("bm25_level_counts", [{"lc": []}]),
            ("SELECT bm25_force_merge(", RuntimeError("could not merge")),
        ]
    )

    with pytest.raises(TextSearchError, match="bm25_force_merge failed: could not merge"):
        await maintain_textsearch_index(driver, schema="public", index="i", action="merge")  # type: ignore[arg-type]


# --------------------------------------------------------------------------
# create_textsearch_index
# --------------------------------------------------------------------------


class _Database:
    """Database double: hands out the fake driver and records autocommit DDL."""

    def __init__(self, *, installed: bool = True, fail_with: Exception | None = None) -> None:
        self._driver = _Driver(installed=installed)
        self.ddl: list[str] = []
        self._fail_with = fail_with

    def driver(self) -> _Driver:
        return self._driver

    async def run_unmanaged(self, sql: str) -> None:
        if self._fail_with is not None:
            raise self._fail_with
        self.ddl.append(sql)


_CREATE = {"schema": "public", "table": "docs", "column": "body", "index": "docs_bm25", "text_config": "english"}


async def test_create_builds_a_concurrent_index_on_autocommit() -> None:
    db = _Database()

    result = await create_textsearch_index(db, **_CREATE)  # type: ignore[arg-type]

    expected = (
        'CREATE INDEX CONCURRENTLY "docs_bm25" ON "public"."docs" USING bm25 ("body") WITH (text_config = \'english\')'
    )
    assert db.ddl == [expected]
    assert result.create_sql == expected
    assert result.concurrently is True
    assert result.options == {"text_config": "english"}


async def test_create_can_skip_concurrently() -> None:
    db = _Database()

    result = await create_textsearch_index(db, **_CREATE, concurrently=False)  # type: ignore[arg-type]

    assert db.ddl[0].startswith('CREATE INDEX "docs_bm25" ON')
    assert result.concurrently is False


async def test_create_renders_the_options() -> None:
    db = _Database()

    result = await create_textsearch_index(db, **_CREATE, k1=1.5, b=0.5)  # type: ignore[arg-type]

    assert db.ddl[0].endswith("WITH (text_config = 'english', k1 = 1.5, b = 0.5)")
    assert result.options == {"text_config": "english", "k1": 1.5, "b": 0.5}


async def test_create_quotes_identifiers() -> None:
    db = _Database()

    await create_textsearch_index(
        db,  # type: ignore[arg-type]
        schema='s"x',
        table="t;drop",
        column="b ody",
        index="i",
        text_config="english",
    )

    assert db.ddl[0].startswith('CREATE INDEX CONCURRENTLY "i" ON "s""x"."t;drop" USING bm25 ("b ody")')


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"k1": 0}, "k1"),
        ({"k1": 0.05}, "k1"),
        ({"k1": 10.5}, "k1"),
        ({"k1": float("nan")}, "k1"),
        ({"k1": float("inf")}, "k1"),
        ({"k1": True}, "k1"),
        ({"b": 1.5}, "b must"),
        ({"b": -0.1}, "b must"),
        ({"b": True}, "b must"),
        ({"text_config": "english'); DROP TABLE docs; --"}, "text_config"),
        ({"text_config": "a.b.c"}, "text_config"),
        ({"text_config": ""}, "text_config"),
        ({"concurrently": "yes"}, "concurrently"),
    ],
)
async def test_create_validates_its_arguments_before_running_anything(kwargs: dict[str, Any], message: str) -> None:
    db = _Database()

    with pytest.raises(TextSearchError, match=message):
        await create_textsearch_index(db, **{**_CREATE, **kwargs})  # type: ignore[arg-type]
    assert db.ddl == []
    assert db.driver().calls == []


async def test_create_accepts_the_documented_boundary_values() -> None:
    db = _Database()

    await create_textsearch_index(db, **_CREATE, k1=0.1, b=0.0)  # type: ignore[arg-type]
    await create_textsearch_index(db, **_CREATE, k1=10, b=1)  # type: ignore[arg-type]

    assert "k1 = 0.1, b = 0.0" in db.ddl[0]
    assert "k1 = 10.0, b = 1.0" in db.ddl[1]


async def test_create_requires_the_extension_and_runs_no_ddl_without_it() -> None:
    db = _Database(installed=False)

    with pytest.raises(TextSearchError, match="enable_extension"):
        await create_textsearch_index(db, **_CREATE)  # type: ignore[arg-type]
    assert db.ddl == []


async def test_create_wraps_ddl_failures_in_a_typed_error() -> None:
    db = _Database(fail_with=RuntimeError('relation "docs_bm25" already exists'))

    with pytest.raises(TextSearchError, match=r"CREATE INDEX failed: relation .* already exists"):
        await create_textsearch_index(db, **_CREATE)  # type: ignore[arg-type]


# --------------------------------------------------------------------------
# Tool registration (through a real MCP session)
# --------------------------------------------------------------------------

_DB = "postgresql://u:p@localhost/db"
_READ = load_settings({"MCPG_DATABASE_URL": _DB})
_WRITE = load_settings({"MCPG_DATABASE_URL": _DB, "MCPG_ACCESS_MODE": "restricted"})
_NO_DDL = load_settings({"MCPG_DATABASE_URL": _DB, "MCPG_ACCESS_MODE": "unrestricted", "MCPG_ALLOW_DDL": "false"})
_DDL = load_settings({"MCPG_DATABASE_URL": _DB, "MCPG_ACCESS_MODE": "unrestricted", "MCPG_ALLOW_DDL": "true"})
_READ_TOOLS = {
    "get_textsearch_status",
    "list_textsearch_indexes",
    "get_textsearch_index_metadata",
    "get_textsearch_index_stats",
    "textsearch_run",
}


async def _listed(settings: Any, driver: Any) -> set[str]:
    server = create_server(settings, database=FakeDatabase(driver))  # type: ignore[arg-type]
    async with create_connected_server_and_client_session(server) as client:
        return {tool.name for tool in (await client.list_tools()).tools}


async def test_read_tools_register_for_read_access_and_write_and_ddl_tools_do_not() -> None:
    listed = await _listed(_READ, FakeRoutingDriver({}))

    assert listed >= _READ_TOOLS
    assert "maintain_textsearch_index" not in listed
    assert "create_textsearch_index" not in listed


async def test_maintenance_tool_needs_write_access() -> None:
    assert "maintain_textsearch_index" in await _listed(_WRITE, FakeRoutingDriver({}))


async def test_ddl_tool_needs_unrestricted_mode_and_the_ddl_opt_in() -> None:
    assert "create_textsearch_index" not in await _listed(_NO_DDL, FakeRoutingDriver({}))
    assert "create_textsearch_index" in await _listed(_DDL, FakeRoutingDriver({}))


async def test_list_tool_returns_an_empty_list_without_the_extension() -> None:
    server = create_server(_READ, database=FakeDatabase(FakeRoutingDriver({"pg_extension": []})))  # type: ignore[arg-type]
    async with create_connected_server_and_client_session(server) as client:
        result = await client.call_tool("list_textsearch_indexes", {})

    assert not result.is_error
    assert result.structured_content in ({"result": []}, [])


async def test_status_tool_reports_not_available() -> None:
    server = create_server(_READ, database=FakeDatabase(FakeRoutingDriver({"pg_extension": []})))  # type: ignore[arg-type]
    async with create_connected_server_and_client_session(server) as client:
        result = await client.call_tool("get_textsearch_status", {})

    assert not result.is_error
    assert result.structured_content is not None
    assert result.structured_content["installed"] is False
    assert result.structured_content["available"] is False


async def test_run_tool_surfaces_a_validation_error_as_a_tool_error() -> None:
    driver = FakeRoutingDriver({"pg_extension": [{"present": 1}]})
    server = create_server(_READ, database=FakeDatabase(driver))  # type: ignore[arg-type]
    async with create_connected_server_and_client_session(server) as client:
        result = await client.call_tool(
            "textsearch_run",
            {"schema": "public", "table": "docs", "column": "body", "index": "i", "query": "q", "limit": 0},
        )

    assert result.is_error
    assert "limit" in str(result.content)
