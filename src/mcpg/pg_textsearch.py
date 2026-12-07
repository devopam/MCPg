"""pg_textsearch integration: BM25 index introspection, search, DDL, and maintenance.

`pg_textsearch <https://github.com/timescale/pg_textsearch>`_ (Tiger Data,
PostgreSQL licence) is a PostgreSQL extension that adds a BM25 index access
method (``USING bm25``), the ranking operator ``<@>`` and the
``to_bm25query()`` constructor. It is a different extension from
``pg_search`` (ParadeDB), but both register an access method named ``bm25``,
so a database can hold only one of them. Every function here therefore checks
that **pg_textsearch** is installed before it trusts a ``bm25`` index.

* :func:`get_textsearch_status` — available? installed? loaded? plus the
  documented caveats.
* :func:`list_textsearch_indexes`, :func:`get_textsearch_index_metadata` —
  catalog-level introspection (``pg_index`` / ``pg_class`` / ``pg_am``); no
  upstream SQL function is called, so these cannot drift from the extension.
* :func:`get_textsearch_index_stats`, :func:`maintain_textsearch_index` — the
  ``bm25_*`` observability and maintenance functions.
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
* The index name passed to ``to_bm25query`` and the ``bm25_*`` functions is
  parsed as a possibly-quoted qualified name, so each part is quoted (a
  mixed-case index name fails unquoted).
* Scores are negative distances; a seq-scan plan on a small table also returns
  non-matching rows with distance 0, and a NULL document yields a NULL
  distance. :func:`textsearch_run` drops both.
* BM25 corpus statistics include rows hidden by row-level security.

**Security posture.**

* Every schema / table / column / index name is validated by
  :func:`mcpg.identifiers.ensure_identifier` and quoted with doubled quotes; the
  query text, tsquery, text-search config and limit are bound parameters.
  ``text_config`` is additionally restricted to a configuration-name pattern
  because DDL cannot bind it.
* Extension objects are called **schema-qualified** (the schema is read from
  ``pg_extension``), so a same-named function or operator in an earlier
  ``search_path`` schema cannot hijack a call.
* Reads run in a read-only transaction. :func:`maintain_textsearch_index`
  needs the WRITE tier and first confirms the relation is a ``bm25`` index.
  :func:`create_textsearch_index` needs ``unrestricted`` mode plus
  ``MCPG_ALLOW_DDL`` and is refused when tenant roles are configured, because
  it runs on an autocommit connection as the pool login (see
  :func:`require_untenanted`). DDL and maintenance probes run on the primary.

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
_EXTENSION_SCHEMA_SQL = (
    "SELECT n.nspname AS schema FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace WHERE e.extname = %s"
)


class TextSearchError(MCPgError):
    """Raised when a pg_textsearch operation cannot complete."""


def require_untenanted(
    default_role: str | None,
    allowed_roles: tuple[str, ...],
    tool: str = "create_textsearch_index",
    reason: str = "it runs as the connection login and would bypass per-role privilege separation",
    oidc_role_claim: str | None = None,
) -> None:
    """Refuse a tool when per-request tenant roles are in force.

    One guard for every pg_textsearch tool that cannot respect the tenant boundary:

    * ``create_textsearch_index`` (DDL) runs on an autocommit pool connection as the connection login, which
      would bypass the per-role privilege separation that ``MCPG_DEFAULT_ROLE`` /
      ``MCPG_ALLOWED_ROLES`` enforce.
    * the whole-index statistics / health tool reports figures that include rows hidden by
      row-level security, and the extension offers no per-role variant.

    Tenancy is active when a default role, an allow-list, or an OIDC role claim (which supplies the
    role per request) is configured. ``tool`` and ``reason`` name the refused tool in the error.
    """
    if default_role is not None or allowed_roles or oidc_role_claim is not None:
        raise TextSearchError(
            f"{tool} is disabled when MCPG_DEFAULT_ROLE / MCPG_ALLOWED_ROLES / MCPG_OIDC_ROLE_CLAIM is set: {reason}"
        )


# ---------------------------------------------------------------------------
# Return shapes
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TextSearchIndexInfo:
    """A pg_textsearch BM25 index and the options the catalog reports for it."""

    table_schema: str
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
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class TextSearchIndexStats:
    """Corpus and storage statistics for one BM25 index."""

    table_schema: str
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

    table_schema: str
    index: str
    action: str
    function: str
    level_counts_before: list[int] = field(default_factory=list)
    level_counts_after: list[int] = field(default_factory=list)
    result: Any = None


@dataclass(frozen=True)
class CreateTextSearchIndexResult:
    """What :func:`create_textsearch_index` built."""

    table_schema: str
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


def _sql_ident(name: str) -> str:
    """Quote an identifier for a statement that also carries bound parameters.

    psycopg scans such SQL for placeholders, so a literal ``%`` inside a quoted name must be doubled
    (verified on pg_turbovec 2.16.4 to fail otherwise). Statements sent without parameters do not need it.
    """
    return _quote_ident(name).replace("%", "%%")


def _quote_literal(text: str) -> str:
    """Quote a string literal the way ``format('%L')`` would."""
    return "'" + text.replace("'", "''") + "'"


def _index_ref(schema: str, index: str) -> str:
    """The qualified, quoted index name the extension's functions parse as text.

    The extension folds an unquoted name to lower case, so ``public.Docs_BM25``
    fails while ``"public"."Docs_BM25"`` resolves (verified on 1.6.0).
    """
    return f"{_quote_ident(schema)}.{_quote_ident(index)}"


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
        table_schema=cells["schema"],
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


async def _extension_schema(driver: SqlDriver, *, on_primary: bool = False) -> str | None:
    """The schema pg_textsearch is installed in, or ``None`` if it is not installed.

    With ``on_primary`` the probe is not flagged read-only, so a replica-routing
    driver sends it to the primary; DDL and maintenance must not trust a
    replica that may lag behind.
    """
    rows = await driver.execute_query(_EXTENSION_SCHEMA_SQL, params=[_EXTENSION], force_readonly=not on_primary)
    return str(rows[0].cells["schema"]) if rows else None


async def _require_extension_schema(driver: SqlDriver, *, on_primary: bool = False) -> str:
    schema = await _extension_schema(driver, on_primary=on_primary)
    if schema is None:
        raise TextSearchError("pg_textsearch extension is not installed in this database")
    return schema


# ---------------------------------------------------------------------------
# Read helpers
# ---------------------------------------------------------------------------


async def list_textsearch_indexes(driver: SqlDriver) -> list[TextSearchIndexInfo]:
    """List every pg_textsearch BM25 index; empty when the extension is absent."""
    if await _extension_schema(driver) is None:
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
    await _require_extension_schema(driver)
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
    if not available:
        notes.insert(0, "The extension is installed but its files are missing from the server; reinstall the package.")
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
        available=available,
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


def _check_index_matches(info: TextSearchIndexInfo, *, table: str, column: str) -> None:
    """Refuse to rank ``table.column`` with an index that does not cover it."""
    if info.table != table:
        raise TextSearchError(f"index {info.table_schema}.{info.index} is on table {info.table!r}, not {table!r}")
    # An expression index has no plain columns to compare, so only check when there are some.
    if info.columns and column not in info.columns:
        raise TextSearchError(f"index {info.table_schema}.{info.index} covers column(s) {info.columns}, not {column!r}")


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

        SELECT t."<c>"..., t."<column>" OPERATOR(<ext>.<@>) <ext>.to_bm25query(%s, %s) AS distance
        FROM "<schema>"."<table>" AS t
        [WHERE t."<column>" @@ <tsquery_mode>(<config>, %s)]
        ORDER BY t."<column>" OPERATOR(<ext>.<@>) <ext>.to_bm25query(%s, %s)
        LIMIT %s

    where ``<ext>`` is the schema pg_textsearch is installed in (so a
    same-named object earlier on ``search_path`` cannot be called instead).
    ``query`` is the BM25 ranking input; ``tsquery`` (when given) is the
    boolean filter. Passing the same text for both states one query that is
    both filter and ranking. The filter's text-search config defaults to the
    **index's own** ``text_config``: the planner only pushes the tsquery into
    the BM25 index when the two match (verified on 1.6.0). The effective
    tsquery text and config are returned so the search is repeatable. Every
    value is a bound parameter and every identifier is validated and quoted;
    the transaction is read-only.

    Hits with a zero or NULL score are dropped: the index scan returns only
    matching documents, but a seq-scan plan (small tables) also yields
    non-matching rows with distance 0, and a NULL document yields NULL.

    ``warnings`` is non-empty when the session's ``default_text_search_config``
    differs from the filter's config: ``text @@ tsquery`` tokenizes the document
    with the session config, so a sequential-scan plan could then miss matches
    that the index scan finds.

    Raises:
        TextSearchError: extension missing, no such index, the index does not
            cover the table and column, invalid arguments, the tsquery does
            not parse, or the search fails.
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
    ext_schema = await _require_extension_schema(driver)

    # Resolving the index up front gives a clear error for a wrong name and
    # supplies the config the filter must use.
    info = await get_textsearch_index_metadata(driver, schema, index)
    _check_index_matches(info, table=table, column=column)
    config = text_config or info.text_config

    ext = _sql_ident(ext_schema)
    alias = _TABLE_ALIAS
    target = f"{alias}.{_sql_ident(column)}"
    qualified_table = f"{_sql_ident(schema)}.{_sql_ident(table)}"
    index_ref = _index_ref(schema, index)  # a bound parameter, not SQL text
    rank = f"{target} OPERATOR({ext}.<@>) {ext}.to_bm25query(%s, %s)"

    effective: str | None = None
    where_sql = ""
    where_params: list[Any] = []
    warnings: list[str] = []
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
        warnings = await _config_warnings(driver, config)

    projection = ", ".join(
        f"{alias}.{_sql_ident(name)} AS {_quote_ident('c_' + str(i))}" for i, name in enumerate(select_columns)
    )
    sql = (
        f"SELECT {projection}, {rank} AS distance FROM {qualified_table} AS {alias} {where_sql}ORDER BY {rank} LIMIT %s"
    )
    params: list[Any] = [query, index_ref, *where_params, query, index_ref, limit]
    try:
        rows = await driver.execute_query(sql, params=params, force_readonly=True)
    except Exception as exc:
        raise TextSearchError(f"search failed: {exc}") from exc
    hits: list[TextSearchHit] = []
    for row in rows or []:
        distance = row.cells["distance"]
        if distance is None or float(distance) >= 0:
            continue
        hits.append(
            TextSearchHit(
                score=-float(distance),
                row={name: row.cells[f"c_{i}"] for i, name in enumerate(select_columns)},
            )
        )
    return TextSearchResult(
        index=f"{schema}.{index}",
        query=query,
        effective_tsquery=effective,
        text_config=config,
        limit=limit,
        hits=hits,
        warnings=warnings,
    )


async def _config_warnings(driver: SqlDriver, config: str | None) -> list[str]:
    """Warn when the session's default text-search config differs from the filter's."""
    if config is None:
        return []
    rows = await driver.execute_query(
        "SELECT current_setting('default_text_search_config') AS cfg", force_readonly=True
    )
    session = str(rows[0].cells["cfg"]) if rows and rows[0].cells.get("cfg") is not None else None
    if session is None or session.split(".")[-1] == config.split(".")[-1]:
        return []
    return [
        f"The session's default_text_search_config is {session!r} but the filter uses {config!r}. A sequential-scan "
        "plan tokenizes documents with the session config and can miss matches the index scan would find."
    ]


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


async def _level_counts(driver: SqlDriver, ext: str, ref: str, *, on_primary: bool = False) -> list[int]:
    rows = await driver.execute_query(
        f"SELECT {ext}.bm25_level_counts(%s::regclass) AS lc", params=[ref], force_readonly=not on_primary
    )
    raw = rows[0].cells["lc"] if rows else None
    return [int(v) for v in raw] if isinstance(raw, list) else []


async def get_textsearch_index_stats(driver: SqlDriver, schema: str, index: str) -> TextSearchIndexStats:
    """Corpus and storage statistics for one BM25 index (read-only).

    Wraps ``bm25_summarize_index``, ``bm25_level_counts`` and
    ``bm25_needs_compaction``; the raw summary text is kept in ``summary``.
    Like the scores, these statistics cover the whole index, including rows a
    row-level-security policy hides from the calling role.
    """
    info = await get_textsearch_index_metadata(driver, schema, index)
    ext = _sql_ident(await _require_extension_schema(driver))
    ref = _index_ref(schema, index)
    summary_rows = await driver.execute_query(
        f"SELECT {ext}.bm25_summarize_index(%s) AS s", params=[ref], force_readonly=True
    )
    summary = str(summary_rows[0].cells["s"]) if summary_rows else ""
    compaction_rows = await driver.execute_query(
        f"SELECT {ext}.bm25_needs_compaction(%s::regclass) AS n", params=[ref], force_readonly=True
    )
    needs = compaction_rows[0].cells["n"] if compaction_rows else None
    total_docs = _summary_number(summary, "total_docs")
    return TextSearchIndexStats(
        table_schema=schema,
        index=index,
        total_docs=int(total_docs) if total_docs is not None else None,
        avg_doc_len=_summary_number(summary, "avg_doc_len"),
        k1=_summary_number(summary, "k1"),
        b=_summary_number(summary, "b"),
        size_bytes=info.size_bytes,
        level_counts=await _level_counts(driver, ext, ref),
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
    relations. The extension probe, the pre-flight and the level counts are not
    flagged read-only, so a replica-routing driver runs them on the primary
    together with the maintenance call itself. The level counts are best-effort:
    if reading them fails after the action succeeded, the action's result is
    still returned.

    Raises:
        TextSearchError: unknown action, extension missing, the relation is
            not a pg_textsearch index, or the maintenance function fails.
    """
    _validate_identifier(schema, "schema")
    _validate_identifier(index, "index")
    if action not in _MAINTENANCE_FUNCTIONS:
        raise TextSearchError(f"action must be one of {sorted(_MAINTENANCE_FUNCTIONS)}; got {action!r}")
    ext = _sql_ident(await _require_extension_schema(driver, on_primary=True))
    preflight = await driver.execute_query(_ASSERT_BM25_SQL, params=[schema, index], force_readonly=False)
    if not preflight:
        raise TextSearchError(f"{schema}.{index} is not a pg_textsearch (bm25) index")

    function = _MAINTENANCE_FUNCTIONS[action]
    ref = _index_ref(schema, index)
    before = await _best_effort_level_counts(driver, ext, ref)
    argument = "%s::regclass" if action == "compact" else "%s"
    try:
        rows = await driver.execute_query(
            f"SELECT {ext}.{function}({argument}) AS r", params=[ref], force_readonly=False
        )
    except Exception as exc:
        raise TextSearchError(f"{function} failed: {exc}") from exc
    result = rows[0].cells["r"] if rows else None
    after = await _best_effort_level_counts(driver, ext, ref)
    return MaintainTextSearchIndexResult(
        table_schema=schema,
        index=index,
        action=action,
        function=function,
        level_counts_before=before,
        level_counts_after=after,
        result=result,
    )


async def _best_effort_level_counts(driver: SqlDriver, ext: str, ref: str) -> list[int]:
    try:
        return await _level_counts(driver, ext, ref, on_primary=True)
    except Exception:
        return []


# ---------------------------------------------------------------------------
# DDL
# ---------------------------------------------------------------------------


async def _invalid_index_hint(database: Database, schema: str, table: str, index: str) -> str:
    """Describe what a failed CREATE INDEX CONCURRENTLY left behind (best-effort, advisory only).

    The lookup is scoped to this table and to the bm25 access method, so an unrelated index that merely shares
    the name is reported as a name conflict and never as something to drop. An index that is not yet valid is
    also what another session's *running* build looks like; ``pg_stat_progress_create_index`` shows builds in
    this database, but PostgreSQL hides rows from other roles, so a leftover is only *probably* a leftover and
    the advice says to confirm no build is running first.
    """
    try:
        rows = await database.driver().execute_query(
            "SELECT (t.relname = %s AND am.amname = 'bm25') AS ours, "
            "EXISTS (SELECT 1 FROM pg_stat_progress_create_index p "
            "WHERE p.index_relid = c.oid AND p.datname = current_database()) AS building "
            "FROM pg_index ix JOIN pg_class c ON c.oid = ix.indexrelid JOIN pg_class t ON t.oid = ix.indrelid "
            "JOIN pg_am am ON am.oid = c.relam JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = %s AND c.relname = %s AND NOT ix.indisvalid",
            params=[table, schema, index],
            force_readonly=False,
        )
    except Exception:
        return ""
    if not rows:
        return ""
    if not rows[0].cells.get("ours"):
        return (
            f" An INVALID index named {schema}.{index} already exists on another table or with another access "
            "method; choose a different index name (it was not created by this request)."
        )
    if rows[0].cells.get("building"):
        return (
            f" An index named {schema}.{index} exists and a build of it is still in progress (another session may "
            "be creating it); wait for it to finish instead of dropping it."
        )
    return (
        f" An INVALID index named {schema}.{index} was left behind. Confirm no CREATE INDEX is still running "
        "(pg_stat_activity; pg_stat_progress_create_index hides builds run by other roles), then drop it "
        f"(DROP INDEX CONCURRENTLY {_index_ref(schema, index)}) before retrying."
    )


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
    ``create_sql`` for auditability. If a concurrent build fails it can leave an
    INVALID index behind; the error says so and how to drop it (nothing is
    dropped automatically).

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
    if await _extension_schema(database.driver(), on_primary=True) is None:
        raise TextSearchError("pg_textsearch extension is not installed; call enable_extension('pg_textsearch') first")

    rendered = ", ".join(
        f"{key} = {_quote_literal(value) if isinstance(value, str) else repr(value)}" for key, value in options.items()
    )
    sql = (
        f"CREATE INDEX{' CONCURRENTLY' if concurrently else ''} {_quote_ident(index)} "
        f"ON {_quote_ident(schema)}.{_quote_ident(table)} "
        f"USING {_ACCESS_METHOD} ({_quote_ident(column)}) WITH ({rendered})"
    )
    try:
        await database.run_unmanaged(sql)
    except Exception as exc:
        hint = await _invalid_index_hint(database, schema, table, index) if concurrently else ""
        raise TextSearchError(f"CREATE INDEX failed: {exc}.{hint}") from exc
    return CreateTextSearchIndexResult(
        table_schema=schema,
        table=table,
        column=column,
        index=index,
        options=options,
        concurrently=concurrently,
        create_sql=sql,
    )


# ---------------------------------------------------------------------------
# Hybrid BM25 + vector search (Reciprocal Rank Fusion)
# ---------------------------------------------------------------------------

_HYBRID_DISTANCE_OPS = frozenset({"<=>", "<->", "<#>", "<+>"})
RRF_DEFAULT_K = 60
HYBRID_DEFAULT_PER_LEG_LIMIT = 20


@dataclass(frozen=True)
class TextSearchHybridHit:
    """One fused row: the ``key_field`` value, its RRF score, and its rank in each leg (``None`` if absent)."""

    id: Any
    score: float
    bm25_rank: int | None = None
    vector_rank: int | None = None


def _validate_hybrid_numbers(k: int, bm25_weight: float, vector_weight: float) -> None:
    if isinstance(k, bool) or not isinstance(k, int) or k < 1:
        raise TextSearchError(f"k must be a positive integer; got {k!r}")
    for name, value in (("bm25_weight", bm25_weight), ("vector_weight", vector_weight)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise TextSearchError(f"{name} must be a non-negative finite number; got {value!r}")


def _vector_literal(vector: list[float]) -> str:
    if not isinstance(vector, list) or not vector:
        raise TextSearchError("query_vector must be a non-empty list of numbers")
    values: list[float] = []
    for item in vector:
        if isinstance(item, bool) or not isinstance(item, (int, float)) or not math.isfinite(item):
            raise TextSearchError("query_vector must contain only finite numbers")
        values.append(float(item))
    return "[" + ",".join(repr(v) for v in values) + "]"


async def hybrid_textsearch_vector_search(
    driver: SqlDriver,
    *,
    schema: str,
    table: str,
    column: str,
    index: str,
    key_field: str,
    vector_column: str,
    query_text: str,
    query_vector: list[float],
    distance_op: str = "<=>",
    k: int = RRF_DEFAULT_K,
    bm25_weight: float = 1.0,
    vector_weight: float = 1.0,
    per_leg_limit: int = HYBRID_DEFAULT_PER_LEG_LIMIT,
    final_limit: int = _DEFAULT_LIMIT,
) -> list[TextSearchHybridHit]:
    """Fuse a pg_textsearch BM25 ranking and a pgvector ranking with Reciprocal Rank Fusion.

    The BM25 leg ranks ``column`` with ``<@>`` and ``to_bm25query`` exactly as
    :func:`textsearch_run` does, keeping only matching rows (negative distance).
    The vector leg orders ``vector_column`` (a pgvector ``vector``) by
    ``distance_op`` and skips NULL vectors. Each leg keeps its best
    ``per_leg_limit`` rows; a row's score is ``sum(weight / (k + rank))`` over
    the legs it appears in. ``key_field`` identifies rows across the legs and
    should be unique. The extension and pgvector are called schema-qualified,
    every value is a bound parameter, every identifier is validated and quoted,
    and the transaction is read-only.

    Raises:
        TextSearchError: either extension is missing, no such index, the index
            does not cover the table and column, or an argument is invalid.
    """
    for value, kind in ((schema, "schema"), (table, "table"), (column, "column"), (key_field, "key_field")):
        _validate_identifier(value, kind)
    _validate_identifier(vector_column, "vector_column")
    _validate_identifier(index, "index")
    if distance_op not in _HYBRID_DISTANCE_OPS:
        raise TextSearchError(f"distance_op must be one of {sorted(_HYBRID_DISTANCE_OPS)}; got {distance_op!r}")
    if not isinstance(query_text, str) or not query_text.strip():
        raise TextSearchError("query_text must be a non-empty string")
    _validate_hybrid_numbers(k, bm25_weight, vector_weight)
    _validate_limit(per_leg_limit)
    _validate_limit(final_limit)
    vector_text = _vector_literal(query_vector)

    ext = _sql_ident(await _require_extension_schema(driver))
    vector_rows = await driver.execute_query(
        "SELECT n.nspname AS schema FROM pg_extension e JOIN pg_namespace n ON e.extnamespace = n.oid "
        "WHERE e.extname = 'vector'",
        force_readonly=True,
    )
    if not vector_rows:
        raise TextSearchError(
            "pgvector is not installed in this database: hybrid_textsearch_vector_search needs both "
            "pg_textsearch and pgvector"
        )
    vec = _sql_ident(str(vector_rows[0].cells["schema"]))

    info = await get_textsearch_index_metadata(driver, schema, index)
    _check_index_matches(info, table=table, column=column)

    alias = _TABLE_ALIAS
    qualified_table = f"{_sql_ident(schema)}.{_sql_ident(table)}"
    key = f"{alias}.{_sql_ident(key_field)}"
    text_col = f"{alias}.{_sql_ident(column)}"
    vec_col = f"{alias}.{_sql_ident(vector_column)}"
    index_ref = _index_ref(schema, index)
    bm25_rank = f"{text_col} OPERATOR({ext}.<@>) {ext}.to_bm25query(%s, %s)"
    vector_rank = f"{vec_col} OPERATOR({vec}.{distance_op}) %s::{vec}.vector"
    sql = (
        f"WITH bm25_scored AS (SELECT {key} AS id, {bm25_rank} AS d FROM {qualified_table} AS {alias} "
        f"ORDER BY {bm25_rank} LIMIT %s), "
        f"bm25_leg AS (SELECT id, ROW_NUMBER() OVER (ORDER BY d) AS rank FROM bm25_scored WHERE d < 0), "
        f"vector_leg AS (SELECT {key} AS id, ROW_NUMBER() OVER (ORDER BY {vector_rank}) AS rank "
        f"FROM {qualified_table} AS {alias} WHERE {vec_col} IS NOT NULL ORDER BY {vector_rank} LIMIT %s), "
        f"fused AS ("
        f"SELECT id, %s::float8 / ({int(k)} + rank) AS score, rank AS bm25_rank, "
        f"NULL::int AS vector_rank FROM bm25_leg "
        f"UNION ALL "
        f"SELECT id, %s::float8 / ({int(k)} + rank) AS score, NULL::int AS bm25_rank, rank AS vector_rank "
        f"FROM vector_leg) "
        f"SELECT id, SUM(score) AS score, MAX(bm25_rank) AS bm25_rank, MAX(vector_rank) AS vector_rank "
        f"FROM fused GROUP BY id ORDER BY score DESC, id LIMIT %s"
    )
    params: list[Any] = [
        query_text,
        index_ref,
        query_text,
        index_ref,
        per_leg_limit,
        vector_text,
        vector_text,
        per_leg_limit,
        float(bm25_weight),
        float(vector_weight),
        final_limit,
    ]
    try:
        rows = await driver.execute_query(sql, params=params, force_readonly=True)
    except Exception as exc:
        raise TextSearchError(f"hybrid search failed: {exc}") from exc
    return [
        TextSearchHybridHit(
            id=row.cells["id"],
            score=float(row.cells["score"]),
            bm25_rank=_maybe_int(row.cells.get("bm25_rank")),
            vector_rank=_maybe_int(row.cells.get("vector_rank")),
        )
        for row in rows or []
    ]


# ---------------------------------------------------------------------------
# Scorecard adapter (audit_database)
# ---------------------------------------------------------------------------

_INVALID_BM25_SQL = """
SELECT n.nspname AS schema, c.relname AS index
FROM pg_index ix
JOIN pg_class c ON c.oid = ix.indexrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
JOIN pg_am am ON am.oid = c.relam
WHERE am.amname = 'bm25' AND NOT ix.indisvalid
ORDER BY 1, 2
"""

_AUDIT_STATS_LIMIT = 20


def _metric(name: str, value: Any, target: str, status: str, evidence: str, suggestion: str = "") -> Any:
    from mcpg.audit import MetricResult

    severity = {"GOOD": 0, "WARNING": 2, "CRITICAL": 3}[status]
    return MetricResult(name, value, "index", target, status, severity, evidence, suggestion)


async def _audit_preload(driver: SqlDriver) -> Any:
    rows = await driver.execute_query(
        "SELECT current_setting('shared_preload_libraries', true) ~ 'pg_textsearch' AS preloaded",
        force_readonly=True,
    )
    if not rows or rows[0].cells.get("preloaded") is not False:
        return None
    return _metric(
        "pg_textsearch:preload",
        "missing",
        "pg_textsearch in shared_preload_libraries",
        "WARNING",
        "The extension is installed but the library is not in shared_preload_libraries.",
        "Add pg_textsearch to shared_preload_libraries and restart; index builds and searches may fail.",
    )


async def _audit_invalid(driver: SqlDriver) -> Any:
    rows = await driver.execute_query(_INVALID_BM25_SQL, force_readonly=True)
    names = [f"{r.cells['schema']}.{r.cells['index']}" for r in rows or []]
    if not names:
        return None
    return _metric(
        "pg_textsearch:invalid_indexes",
        len(names),
        "0 invalid",
        "CRITICAL",
        "INVALID BM25 indexes (a failed or interrupted build): " + ", ".join(names[:5]),
        "DROP INDEX CONCURRENTLY each one (after confirming no build is running), then recreate it.",
    )


async def _audit_compaction(driver: SqlDriver) -> Any:
    needing: list[str] = []
    for info in (await list_textsearch_indexes(driver))[:_AUDIT_STATS_LIMIT]:
        stats = await get_textsearch_index_stats(driver, info.table_schema, info.index)
        if stats.needs_compaction:
            needing.append(f"{info.table_schema}.{info.index}")
    if not needing:
        return None
    return _metric(
        "pg_textsearch:needs_compaction",
        len(needing),
        "0 needing compaction",
        "WARNING",
        "BM25 indexes reporting that they need compaction: " + ", ".join(needing[:5]),
        "Run maintain_textsearch_index with action='compact' on each.",
    )


async def audit_textsearch_indexes(driver: SqlDriver) -> Any:
    """Scorecard adapter: a ``CategoryResult``, or ``None`` when pg_textsearch is not installed.

    Checks that the library is in ``shared_preload_libraries``, that no BM25
    index is left INVALID by a failed build, and that no index (among the first
    twenty) reports that it needs compaction. Every probe is read-only and a
    failing probe is skipped rather than failing the scan.
    """
    from mcpg.audit import CategoryResult

    try:
        if await _extension_schema(driver) is None:
            return None
    except Exception:
        return None

    metrics: list[Any] = []
    skipped: list[str] = []
    for probe in (_audit_preload, _audit_invalid, _audit_compaction):
        try:
            found = await probe(driver)
        except Exception:
            skipped.append(probe.__name__.removeprefix("_audit_"))
            continue
        if found is not None:
            metrics.append(found)
    if skipped:
        metrics.append(
            _metric(
                "pg_textsearch:checks_skipped",
                len(skipped),
                "0 skipped",
                "WARNING",
                "These checks could not run: " + ", ".join(skipped) + ". The result is incomplete.",
                "Check that the audit role can read the catalogs and call the pg_textsearch functions.",
            )
        )
    if not metrics:
        metrics.append(
            _metric("pg_textsearch:no_findings", "ok", "no findings", "GOOD", "All pg_textsearch checks passed.")
        )

    score = max(0, 100 - sum({2: 15, 3: 30}.get(m.severity, 0) for m in metrics))
    label = "GOOD" if score >= 90 else ("WARNING" if score >= 70 else "CRITICAL")
    return CategoryResult(category="pg_textsearch BM25 Indexes", status=label, score=score, metrics=metrics)


__all__ = [
    "CreateTextSearchIndexResult",
    "MaintainTextSearchIndexResult",
    "TextSearchError",
    "TextSearchHit",
    "TextSearchHybridHit",
    "TextSearchIndexInfo",
    "TextSearchIndexStats",
    "TextSearchResult",
    "TextSearchStatus",
    "audit_textsearch_indexes",
    "create_textsearch_index",
    "get_textsearch_index_metadata",
    "get_textsearch_index_stats",
    "get_textsearch_status",
    "hybrid_textsearch_vector_search",
    "list_textsearch_indexes",
    "maintain_textsearch_index",
    "require_untenanted",
    "textsearch_run",
]
