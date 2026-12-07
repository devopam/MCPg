"""pg_textsearch integration: BM25 index introspection, search, and DDL.

`pg_textsearch <https://github.com/timescale/pg_textsearch>`_ (Tiger Data,
PostgreSQL licence) is a PostgreSQL extension that adds a BM25 index access
method (``USING bm25``), the ranking operator ``<@>`` and the
``to_bm25query()`` constructor. It is a different extension from
``pg_search`` (ParadeDB), but both register an access method named ``bm25``,
so a database can hold only one of them. Every function here therefore checks
that **pg_textsearch** is installed before it trusts a ``bm25`` index.

* :func:`get_textsearch_status` — installed? version? preloaded? plus the
  documented caveats.
* :func:`list_textsearch_indexes`, :func:`get_textsearch_index_metadata` —
  catalog-level introspection (``pg_index`` / ``pg_class`` / ``pg_am``); no
  upstream SQL function is called, so these cannot drift from the extension.
* :func:`textsearch_run` — ``WHERE col @@ <tsquery>`` filter plus
  ``ORDER BY col <@> to_bm25query(...)`` ranking. Returns scores (the negated
  ``<@>`` distance) and the effective tsquery text, so a caller can record the
  exact query for repeatable, auditable searches.
* :func:`create_textsearch_index` — ``CREATE INDEX ... USING bm25`` over a
  plain column.

**Scope note.** Index definitions over *expressions* or with a ``WHERE``
clause are not built by :func:`create_textsearch_index`: accepting raw SQL
fragments in a DDL helper would widen the injection surface. Use ``run_ddl``
for those. The ``<@>`` score is negative in ascending index scans; this module
reports ``score = -distance`` so that larger is better.

Behaviour verified against pg_textsearch 1.6.0 on PostgreSQL 19.0 (see
``docs/pg_textsearch.md`` for the experiments):

* ``CREATE EXTENSION`` fails unless the library is in
  ``shared_preload_libraries`` (restart required).
* ``text_config`` is **required** when creating an index; ``k1`` must be in
  [0.1, 10] and ``b`` in [0, 1]. Multi-column indexes are not supported.
* A filter's text-search config must equal the index's ``text_config`` for the
  planner to push the tsquery into the index; :func:`textsearch_run` therefore
  defaults it from the index.
* The index name passed to ``to_bm25query`` must resolve (schema-qualify it).
* Scores are negative distances; a seq-scan plan on a small table also returns
  non-matching rows with distance 0, which :func:`textsearch_run` drops.
* BM25 corpus statistics include rows hidden by row-level security.

The module is named ``pg_textsearch`` (not ``textsearch``) because
:mod:`mcpg.textsearch` already holds the built-in fuzzy / full-text / vector /
geo search tools.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

from mcpg.database import Database
from mcpg.errors import MCPgError
from mcpg.extensions import extension_installed
from mcpg.identifiers import IdentifierError, ensure_identifier
from mcpg.sql import SqlDriver

_EXTENSION = "pg_textsearch"
_ACCESS_METHOD = "bm25"
_MAX_LIMIT = 1000
_DEFAULT_LIMIT = 10
_TSQUERY_MODES = frozenset({"to_tsquery", "plainto_tsquery", "phraseto_tsquery", "websearch_to_tsquery"})
# A text-search configuration name, optionally schema-qualified (``english``,
# ``pg_catalog.english``). Bound as a parameter in queries and quoted as a
# literal in DDL, so this is defence in depth, not the only guard.
_CONFIG_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?$")
_TABLE_ALIAS = "t"
# Bounds the extension enforces on the BM25 parameters (verified on 1.6.0).
_K1_MIN = 0.1
_K1_MAX = 10.0


class TextSearchError(MCPgError):
    """Raised when a pg_textsearch operation cannot complete."""


# ---------------------------------------------------------------------------
# Return shapes
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TextSearchIndexInfo:
    """A pg_textsearch BM25 index and the options the catalog reports for it."""

    schema: str
    index: str
    table: str
    columns: list[str] = field(default_factory=list)
    text_config: str | None = None
    k1: float | None = None
    b: float | None = None
    size_bytes: int | None = None
    is_partial: bool = False
    # ``pg_get_indexdef`` output: the authoritative description, and the only
    # place an expression or partial-index predicate is visible.
    definition: str | None = None
    # Every reloption, parsed, including ones not surfaced as typed fields.
    index_options: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TextSearchStatus:
    """Whether pg_textsearch is usable here, and what to watch for."""

    installed: bool
    available: bool = False
    version: str | None = None
    library_version: str | None = None
    preloaded: bool | None = None
    default_text_search_config: str | None = None
    index_count: int = 0
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class TextSearchHit:
    """One ranked row. ``score`` is the negated ``<@>`` distance (larger is better)."""

    score: float
    row: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TextSearchResult:
    """A search outcome, including the exact filter that was applied."""

    index: str
    query: str
    effective_tsquery: str | None
    text_config: str | None
    limit: int
    hits: list[TextSearchHit] = field(default_factory=list)


@dataclass(frozen=True)
class TextSearchIndexStats:
    """Corpus and storage statistics for one BM25 index."""

    schema: str
    index: str
    total_docs: int | None = None
    avg_doc_len: float | None = None
    k1: float | None = None
    b: float | None = None
    size_bytes: int | None = None
    level_counts: list[int] = field(default_factory=list)
    needs_compaction: bool | None = None
    # The raw text of ``bm25_summarize_index`` so nothing upstream reports is lost.
    summary: str = ""


@dataclass(frozen=True)
class MaintainTextSearchIndexResult:
    """What :func:`maintain_textsearch_index` ran."""

    schema: str
    index: str
    action: str
    function: str
    level_counts_before: list[int] = field(default_factory=list)
    level_counts_after: list[int] = field(default_factory=list)
    result: Any = None


@dataclass(frozen=True)
class CreateTextSearchIndexResult:
    """What :func:`create_textsearch_index` built."""

    schema: str
    table: str
    column: str
    index: str
    options: dict[str, Any] = field(default_factory=dict)
    concurrently: bool = True
    create_sql: str = ""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _validate_identifier(name: str, kind: str) -> None:
    try:
        ensure_identifier(name, kind)
    except IdentifierError as exc:
        raise TextSearchError(str(exc)) from exc


def _quote_ident(name: str) -> str:
    """Quote an identifier the way ``format('%I')`` would."""
    return '"' + name.replace('"', '""') + '"'


def _quote_literal(text: str) -> str:
    """Quote a string literal the way ``format('%L')`` would."""
    return "'" + text.replace("'", "''") + "'"


def _validate_limit(value: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= _MAX_LIMIT:
        raise TextSearchError(f"limit must be an integer between 1 and {_MAX_LIMIT}; got {value!r}")


def _validate_config_name(value: str, kind: str) -> None:
    if not isinstance(value, str) or not _CONFIG_NAME.match(value):
        raise TextSearchError(f"{kind} must be a text-search configuration name like 'english'; got {value!r}")


def _maybe_float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _maybe_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _parse_reloptions(raw: Any) -> dict[str, Any]:
    """Parse ``pg_class.reloptions`` (a ``text[]`` of ``key=value``) into a dict.

    ``k1`` / ``b`` are coerced to float; everything else stays a string so
    options added upstream later remain reachable without a code change.
    Malformed entries are skipped.
    """
    if not isinstance(raw, list):
        return {}
    parsed: dict[str, Any] = {}
    for item in raw:
        if not isinstance(item, str) or "=" not in item:
            continue
        key, _, value = item.partition("=")
        if not key:
            continue
        if key in {"k1", "b"}:
            number = _maybe_float(value)
            if number is not None:
                parsed[key] = number
        else:
            parsed[key] = value
    return parsed


def _columns_from_cell(cell: Any) -> list[str]:
    if isinstance(cell, list):
        return [str(c) for c in cell if c is not None]
    return []


_INDEX_SELECT = """
SELECT
    n.nspname AS schema,
    i.relname AS index,
    t.relname AS table,
    (
        SELECT array_agg(a.attname ORDER BY k.ord)
        FROM unnest(ix.indkey::int[]) WITH ORDINALITY AS k(attnum, ord)
        JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = k.attnum
    ) AS columns,
    i.reloptions AS reloptions,
    pg_get_indexdef(i.oid) AS definition,
    pg_relation_size(i.oid) AS size_bytes,
    (ix.indpred IS NOT NULL) AS is_partial
FROM pg_index ix
JOIN pg_class i      ON i.oid = ix.indexrelid
JOIN pg_class t      ON t.oid = ix.indrelid
JOIN pg_namespace n  ON n.oid = i.relnamespace
JOIN pg_am am        ON am.oid = i.relam
WHERE am.amname = 'bm25'
"""

_LIST_INDEXES_SQL = _INDEX_SELECT + "ORDER BY n.nspname, i.relname"
_FETCH_ONE_INDEX_SQL = _INDEX_SELECT + "AND n.nspname = %s AND i.relname = %s"


def _info_from_row(cells: dict[str, Any]) -> TextSearchIndexInfo:
    options = _parse_reloptions(cells.get("reloptions"))
    text_config = options.get("text_config")
    return TextSearchIndexInfo(
        schema=cells["schema"],
        index=cells["index"],
        table=cells["table"],
        columns=_columns_from_cell(cells.get("columns")),
        text_config=text_config if isinstance(text_config, str) else None,
        k1=options.get("k1") if isinstance(options.get("k1"), float) else None,
        b=options.get("b") if isinstance(options.get("b"), float) else None,
        size_bytes=_maybe_int(cells.get("size_bytes")),
        is_partial=bool(cells.get("is_partial")),
        definition=cells.get("definition") if isinstance(cells.get("definition"), str) else None,
        index_options=options,
    )


# ---------------------------------------------------------------------------
# Read helpers
# ---------------------------------------------------------------------------


async def list_textsearch_indexes(driver: SqlDriver) -> list[TextSearchIndexInfo]:
    """List every pg_textsearch BM25 index; empty when the extension is absent."""
    if not await extension_installed(driver, _EXTENSION):
        return []
    rows = await driver.execute_query(_LIST_INDEXES_SQL, force_readonly=True)
    return [_info_from_row(row.cells) for row in rows or []]


async def get_textsearch_index_metadata(driver: SqlDriver, schema: str, index: str) -> TextSearchIndexInfo:
    """Return one BM25 index's metadata.

    Raises:
        TextSearchError: the extension is not installed, an identifier is
            invalid, or no pg_textsearch index has that name.
    """
    _validate_identifier(schema, "schema")
    _validate_identifier(index, "index")
    if not await extension_installed(driver, _EXTENSION):
        raise TextSearchError("pg_textsearch extension is not installed in this database")
    rows = await driver.execute_query(_FETCH_ONE_INDEX_SQL, params=[schema, index], force_readonly=True)
    if not rows:
        raise TextSearchError(f"no pg_textsearch (bm25) index named {schema}.{index}")
    return _info_from_row(rows[0].cells)


async def get_textsearch_status(driver: SqlDriver) -> TextSearchStatus:
    """Report whether pg_textsearch is available / installed / loaded, and how it is configured.

    ``CREATE EXTENSION pg_textsearch`` fails unless the library is already in
    ``shared_preload_libraries`` (verified on 1.6.0), so the notes say which
    step is missing rather than only whether the extension exists.
    """
    ext_rows = await driver.execute_query(
        "SELECT extversion FROM pg_extension WHERE extname = %s", params=[_EXTENSION], force_readonly=True
    )
    avail_rows = await driver.execute_query(
        "SELECT default_version FROM pg_available_extensions WHERE name = %s", params=[_EXTENSION], force_readonly=True
    )
    settings = await driver.execute_query(
        "SELECT current_setting('shared_preload_libraries', true) AS libs, "
        "current_setting('pg_textsearch.library_version', true) AS lib_version, "
        "current_setting('default_text_search_config') AS cfg",
        force_readonly=True,
    )
    cells = settings[0].cells if settings else {}
    libs = str(cells.get("libs") or "")
    preloaded = _EXTENSION in {part.strip().strip('"') for part in libs.split(",")}
    lib_version = str(cells["lib_version"]) if cells.get("lib_version") else None
    config = str(cells["cfg"]) if cells.get("cfg") is not None else None
    available = bool(avail_rows)

    if not ext_rows:
        if not available:
            note = "pg_textsearch is not available on this server: its extension files are not installed."
        elif not preloaded:
            note = (
                "pg_textsearch is available but not in shared_preload_libraries. CREATE EXTENSION fails with "
                "'library not loaded' until it is added and the server is restarted."
            )
        else:
            note = "pg_textsearch is available and preloaded; run enable_extension('pg_textsearch')."
        return TextSearchStatus(
            installed=False,
            available=available,
            library_version=lib_version,
            preloaded=preloaded,
            default_text_search_config=config,
            notes=[note],
        )

    version = str(ext_rows[0].cells["extversion"])
    count_rows = await driver.execute_query(
        "SELECT count(*) AS n FROM pg_index ix JOIN pg_class i ON i.oid = ix.indexrelid "
        "JOIN pg_am am ON am.oid = i.relam WHERE am.amname = 'bm25'",
        force_readonly=True,
    )
    notes = [
        "BM25 corpus statistics include rows hidden by row-level security.",
        "A filter's text-search config must equal the index's text_config for the tsquery to use the index.",
    ]
    if lib_version is None:
        notes.insert(0, "The extension is installed but its library is not loaded; add it to shared_preload_libraries.")
    elif lib_version != version:
        notes.insert(
            0,
            f"Library version {lib_version} differs from extension version {version}: "
            "restart the server after an upgrade.",
        )
    index_count = (_maybe_int(count_rows[0].cells["n"]) or 0) if count_rows else 0
    return TextSearchStatus(
        installed=True,
        available=True,
        version=version,
        library_version=lib_version,
        preloaded=preloaded,
        default_text_search_config=config,
        index_count=index_count,
        notes=notes,
    )


def _validate_run_arguments(
    *,
    schema: str,
    table: str,
    column: str,
    index: str,
    query: str,
    tsquery: str | None,
    tsquery_mode: str,
    text_config: str | None,
    columns: list[str] | None,
    limit: int,
) -> list[str]:
    """Validate :func:`textsearch_run` arguments; return the columns to select."""
    _validate_identifier(schema, "schema")
    _validate_identifier(table, "table")
    _validate_identifier(column, "column")
    _validate_identifier(index, "index")
    _validate_limit(limit)
    if not isinstance(query, str) or not query.strip():
        raise TextSearchError("query must be a non-empty string")
    if tsquery is not None and (not isinstance(tsquery, str) or not tsquery.strip()):
        raise TextSearchError("tsquery must be a non-empty string when given")
    if tsquery_mode not in _TSQUERY_MODES:
        raise TextSearchError(f"tsquery_mode must be one of {sorted(_TSQUERY_MODES)}; got {tsquery_mode!r}")
    if text_config is not None:
        _validate_config_name(text_config, "text_config")
    select_columns = list(columns) if columns else [column]
    for name in select_columns:
        _validate_identifier(name, "column")
    return select_columns


async def textsearch_run(
    driver: SqlDriver,
    *,
    schema: str,
    table: str,
    column: str,
    index: str,
    query: str,
    tsquery: str | None = None,
    tsquery_mode: str = "to_tsquery",
    text_config: str | None = None,
    columns: list[str] | None = None,
    limit: int = _DEFAULT_LIMIT,
) -> TextSearchResult:
    """Rank rows with BM25, optionally filtered by a tsquery.

    Builds::

        SELECT t."<c>"..., t."<column>" <@> to_bm25query(%s, %s) AS distance
        FROM "<schema>"."<table>" AS t
        [WHERE t."<column>" @@ <tsquery_mode>(<config>, %s)]
        ORDER BY t."<column>" <@> to_bm25query(%s, %s)
        LIMIT %s

    ``query`` is the BM25 ranking input; ``tsquery`` (when given) is the
    boolean filter. Passing the same text for both states one query that is
    both filter and ranking. The filter's text-search config defaults to the
    **index's own** ``text_config``: the planner only pushes the tsquery into
    the BM25 index when the two match (verified on 1.6.0). The effective
    tsquery text and config are returned so the search is repeatable. Every
    value is a bound parameter and every identifier is validated and quoted;
    the transaction is read-only.

    Hits with a zero score are dropped: the index scan returns only matching
    documents, but a seq-scan plan (small tables) also yields non-matching
    rows with distance 0.

    Raises:
        TextSearchError: extension missing, no such index, invalid arguments,
            the tsquery does not parse, or the search fails.
    """
    select_columns = _validate_run_arguments(
        schema=schema,
        table=table,
        column=column,
        index=index,
        query=query,
        tsquery=tsquery,
        tsquery_mode=tsquery_mode,
        text_config=text_config,
        columns=columns,
        limit=limit,
    )
    if not await extension_installed(driver, _EXTENSION):
        raise TextSearchError("pg_textsearch extension is not installed in this database")

    # Resolving the index up front gives a clear error for a wrong name and
    # supplies the config the filter must use.
    info = await get_textsearch_index_metadata(driver, schema, index)
    config = text_config or info.text_config

    alias = _TABLE_ALIAS
    target = f"{alias}.{_quote_ident(column)}"
    qualified_table = f"{_quote_ident(schema)}.{_quote_ident(table)}"
    index_ref = f"{schema}.{index}"

    effective: str | None = None
    where_sql = ""
    where_params: list[Any] = []
    if tsquery is not None:
        if config is not None:
            tsquery_call = f"{tsquery_mode}(%s::regconfig, %s)"
            tsquery_params: list[Any] = [config, tsquery]
        else:
            tsquery_call = f"{tsquery_mode}(%s)"
            tsquery_params = [tsquery]
        try:
            preview = await driver.execute_query(
                f"SELECT {tsquery_call}::text AS q", params=tsquery_params, force_readonly=True
            )
        except Exception as exc:
            raise TextSearchError(f"tsquery did not parse: {exc}") from exc
        effective = str(preview[0].cells["q"]) if preview else None
        where_sql = f"WHERE {target} @@ {tsquery_call} "
        where_params = tsquery_params

    projection = ", ".join(
        f"{alias}.{_quote_ident(name)} AS {_quote_ident('c_' + str(i))}" for i, name in enumerate(select_columns)
    )
    sql = (
        f"SELECT {projection}, {target} <@> to_bm25query(%s, %s) AS distance "
        f"FROM {qualified_table} AS {alias} "
        f"{where_sql}"
        f"ORDER BY {target} <@> to_bm25query(%s, %s) "
        f"LIMIT %s"
    )
    params: list[Any] = [query, index_ref, *where_params, query, index_ref, limit]
    try:
        rows = await driver.execute_query(sql, params=params, force_readonly=True)
    except Exception as exc:
        raise TextSearchError(f"search failed: {exc}") from exc
    hits = [
        TextSearchHit(
            score=-float(row.cells["distance"]),
            row={name: row.cells[f"c_{i}"] for i, name in enumerate(select_columns)},
        )
        for row in rows or []
        if float(row.cells["distance"]) < 0
    ]
    return TextSearchResult(
        index=index_ref, query=query, effective_tsquery=effective, text_config=config, limit=limit, hits=hits
    )


# ---------------------------------------------------------------------------
# Observability + maintenance (bm25_* functions, verified on 1.6.0)
# ---------------------------------------------------------------------------

_MAINTENANCE_FUNCTIONS = {
    "compact": "bm25_compact",  # (regclass) -> void
    "merge": "bm25_force_merge",  # (index_name text) -> void
    "spill": "bm25_spill_index",  # (index_name text) -> integer (pages spilled)
}
_ASSERT_BM25_SQL = (
    "SELECT 1 AS ok FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
    "JOIN pg_am am ON am.oid = c.relam WHERE am.amname = 'bm25' AND n.nspname = %s AND c.relname = %s"
)


def _summary_number(text: str, key: str) -> float | None:
    match = re.search(rf"^\s*{re.escape(key)}:\s*([-+0-9.eE]+)\s*$", text, re.MULTILINE)
    return _maybe_float(match.group(1)) if match else None


async def _level_counts(driver: SqlDriver, qualified: str) -> list[int]:
    rows = await driver.execute_query(
        "SELECT bm25_level_counts(%s::regclass) AS lc", params=[qualified], force_readonly=True
    )
    raw = rows[0].cells["lc"] if rows else None
    return [int(v) for v in raw] if isinstance(raw, list) else []


async def get_textsearch_index_stats(driver: SqlDriver, schema: str, index: str) -> TextSearchIndexStats:
    """Corpus and storage statistics for one BM25 index (read-only).

    Wraps ``bm25_summarize_index``, ``bm25_level_counts`` and
    ``bm25_needs_compaction``; the raw summary text is kept in ``summary``.
    """
    info = await get_textsearch_index_metadata(driver, schema, index)
    qualified = f"{_quote_ident(schema)}.{_quote_ident(index)}"
    summary_rows = await driver.execute_query(
        "SELECT bm25_summarize_index(%s) AS s", params=[f"{schema}.{index}"], force_readonly=True
    )
    summary = str(summary_rows[0].cells["s"]) if summary_rows else ""
    compaction_rows = await driver.execute_query(
        "SELECT bm25_needs_compaction(%s::regclass) AS n", params=[qualified], force_readonly=True
    )
    needs = compaction_rows[0].cells["n"] if compaction_rows else None
    total_docs = _summary_number(summary, "total_docs")
    return TextSearchIndexStats(
        schema=schema,
        index=index,
        total_docs=int(total_docs) if total_docs is not None else None,
        avg_doc_len=_summary_number(summary, "avg_doc_len"),
        k1=_summary_number(summary, "k1"),
        b=_summary_number(summary, "b"),
        size_bytes=info.size_bytes,
        level_counts=await _level_counts(driver, qualified),
        needs_compaction=bool(needs) if needs is not None else None,
        summary=summary,
    )


async def maintain_textsearch_index(
    driver: SqlDriver, *, schema: str, index: str, action: str
) -> MaintainTextSearchIndexResult:
    """Run one of the index maintenance functions.

    ``action`` is ``compact`` (``bm25_compact``), ``merge`` (``bm25_force_merge``)
    or ``spill`` (``bm25_spill_index``: flush the in-memory memtable to a
    segment). A pre-flight confirms the named relation really is a ``bm25``
    index, so the call cannot be used to run these functions on arbitrary
    relations.

    Raises:
        TextSearchError: unknown action, extension missing, or the relation is
            not a pg_textsearch index.
    """
    _validate_identifier(schema, "schema")
    _validate_identifier(index, "index")
    if action not in _MAINTENANCE_FUNCTIONS:
        raise TextSearchError(f"action must be one of {sorted(_MAINTENANCE_FUNCTIONS)}; got {action!r}")
    if not await extension_installed(driver, _EXTENSION):
        raise TextSearchError("pg_textsearch extension is not installed in this database")
    preflight = await driver.execute_query(_ASSERT_BM25_SQL, params=[schema, index], force_readonly=True)
    if not preflight:
        raise TextSearchError(f"{schema}.{index} is not a pg_textsearch (bm25) index")

    function = _MAINTENANCE_FUNCTIONS[action]
    qualified = f"{_quote_ident(schema)}.{_quote_ident(index)}"
    before = await _level_counts(driver, qualified)
    argument = "%s::regclass" if action == "compact" else "%s"
    value = qualified if action == "compact" else f"{schema}.{index}"
    try:
        rows = await driver.execute_query(f"SELECT {function}({argument}) AS r", params=[value], force_readonly=False)
    except Exception as exc:
        raise TextSearchError(f"{function} failed: {exc}") from exc
    result = rows[0].cells["r"] if rows else None
    after = await _level_counts(driver, qualified)
    return MaintainTextSearchIndexResult(
        schema=schema,
        index=index,
        action=action,
        function=function,
        level_counts_before=before,
        level_counts_after=after,
        result=result,
    )


# ---------------------------------------------------------------------------
# DDL
# ---------------------------------------------------------------------------


async def create_textsearch_index(
    database: Database,
    *,
    schema: str,
    table: str,
    column: str,
    index: str,
    text_config: str,
    k1: float | None = None,
    b: float | None = None,
    concurrently: bool = True,
) -> CreateTextSearchIndexResult:
    """Create a BM25 index over one column.

    Builds ``CREATE INDEX [CONCURRENTLY] "<index>" ON "<schema>"."<table>"
    USING bm25 ("<column>") WITH (text_config = '<cfg>' [, k1 = <k1>] [, b = <b>])``
    and runs it on an autocommit connection (``CREATE INDEX CONCURRENTLY``
    cannot run inside a transaction block). The rendered SQL is returned in
    ``create_sql`` for auditability.

    Raises:
        TextSearchError: extension missing, an argument is invalid, or the
            DDL fails.
    """
    if not isinstance(concurrently, bool):
        raise TextSearchError(f"concurrently must be a bool; got {concurrently!r}")
    _validate_identifier(schema, "schema")
    _validate_identifier(table, "table")
    _validate_identifier(column, "column")
    _validate_identifier(index, "index")
    # pg_textsearch refuses to build an index without text_config (verified on 1.6.0).
    _validate_config_name(text_config, "text_config")
    options: dict[str, Any] = {"text_config": text_config}
    if k1 is not None:
        number = _maybe_float(k1)
        if isinstance(k1, bool) or number is None or not _K1_MIN <= number <= _K1_MAX:
            raise TextSearchError(f"k1 must be between {_K1_MIN} and {_K1_MAX}; got {k1!r}")
        options["k1"] = number
    if b is not None:
        number_b = _maybe_float(b)
        if isinstance(b, bool) or number_b is None or not 0.0 <= number_b <= 1.0:
            raise TextSearchError(f"b must be between 0 and 1; got {b!r}")
        options["b"] = number_b
    if not await extension_installed(database.driver(), _EXTENSION):
        raise TextSearchError("pg_textsearch extension is not installed; call enable_extension('pg_textsearch') first")

    rendered = ", ".join(
        f"{key} = {_quote_literal(value) if isinstance(value, str) else repr(value)}" for key, value in options.items()
    )
    with_clause = f" WITH ({rendered})"
    sql = (
        f"CREATE INDEX{' CONCURRENTLY' if concurrently else ''} {_quote_ident(index)} "
        f"ON {_quote_ident(schema)}.{_quote_ident(table)} "
        f"USING {_ACCESS_METHOD} ({_quote_ident(column)}){with_clause}"
    )
    try:
        await database.run_unmanaged(sql)
    except Exception as exc:
        raise TextSearchError(f"CREATE INDEX failed: {exc}") from exc
    return CreateTextSearchIndexResult(
        schema=schema,
        table=table,
        column=column,
        index=index,
        options=options,
        concurrently=concurrently,
        create_sql=sql,
    )


__all__ = [
    "CreateTextSearchIndexResult",
    "MaintainTextSearchIndexResult",
    "TextSearchError",
    "TextSearchHit",
    "TextSearchIndexInfo",
    "TextSearchIndexStats",
    "TextSearchResult",
    "TextSearchStatus",
    "create_textsearch_index",
    "get_textsearch_index_metadata",
    "get_textsearch_index_stats",
    "get_textsearch_status",
    "list_textsearch_indexes",
    "maintain_textsearch_index",
    "textsearch_run",
]
