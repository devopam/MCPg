"""pg_turbovec integration: vector-index introspection, health, search, and DDL.

`pg_turbovec <https://codeberg.org/gregburd/pg_turbovec>`_ (Apache-2.0) is a
PostgreSQL extension, written in Rust with pgrx, that adds a quantized vector
index access method (``USING turbovec``) and its own types (``turbovec.vector``,
``halfvec``, ``sparsevec``, ``bitvec``). It is a different extension from
``pg_turboquant`` (:mod:`mcpg.turboquant`) and from pgvector, with a different
API, so none of those tools work with it.

* :func:`get_turbovec_status` — available? installed? loaded? and the tuning
  settings in effect.
* :func:`list_turbovec_indexes`, :func:`get_turbovec_index_metadata` —
  catalog-level introspection (``pg_index`` / ``pg_class`` / ``pg_am`` /
  ``pg_opclass``); no upstream SQL function is called.
* :func:`get_turbovec_index_health` — the extension's own
  ``index_degradation`` and ``turbovec_check`` functions.
* :func:`turbovec_search` — nearest neighbours by one of the four metrics.
* :func:`create_turbovec_index` — ``CREATE INDEX ... USING turbovec`` over a
  native ``turbovec.vector`` column, or over a pgvector ``vector`` /
  ``halfvec`` column through the ``(col::real[]::turbovec.vector)`` expression.

Behaviour verified against pg_turbovec 2.16.4 on PostgreSQL 19.0 (see
``docs/pg_turbovec.md`` for the experiments):

* No ``shared_preload_libraries`` entry is needed; the ``turbovec.*`` settings
  only appear after ``LOAD 'pg_turbovec'``. The extension lives in the fixed,
  non-relocatable schema ``turbovec``.
* ``turbovec.vector`` takes no type modifier (``vector(64)`` is an error); that
  is what the index's ``dim`` option is for.
* An index is used only for the operator that matches its operator class
  (``vec_ip_ops`` with ``<#>``, ``vec_cosine_ops`` with ``<=>``, ``vec_l2_ops``
  with ``<->``, ``vec_l1_ops`` with ``<+>``); ordering by another operator is a
  sequential scan. ``<#>`` is the *negative* inner product.
* Options: ``bit_width`` 1 to 4, ``lists`` 0 to 1,000,000 (0 = flat), ``dim``
  (0 = auto, else a multiple of 8). **The vector dimensionality itself must be a
  multiple of 8** to build an index: 5 and 12 dimensions fail with ``dim must be a
  multiple of 8``, 16 works. Multi-column indexes are unsupported. ``WITH (graph = true)`` is deprecated by
  the extension itself, so it is not exposed here.
* A NULL vector yields a NULL distance; those rows are dropped.
* The first query on each new connection materialises the index into a
  backend-local cache (about 0.2 s on 100k x 64d); later queries take about 1 ms.
* Recall depends on ``turbovec.oversample`` far more than on ``turbovec.probes``.

**Security posture.**

* Every schema / table / column / index name is validated by
  :func:`mcpg.identifiers.ensure_identifier` and quoted with doubled quotes (a ``%``
  inside a quoted name is doubled when the statement carries bound parameters). The
  query vector and limit are bound parameters (the vector is sent as text and cast);
  when per-search tuning is applied the statement is multi-statement and cannot take
  parameters, so the validated finite numbers are written in instead.
  Options are validated integers; the operator and operator class come from a
  fixed table, never from the caller.
* Extension objects (the type, the operators, the operator classes and the
  health functions) are called **schema-qualified**, with the schema read from
  ``pg_extension``, so a same-named object earlier on ``search_path`` cannot hijack
  a call. (Unqualified ``<#>`` does not even resolve when ``turbovec`` is not on the
  ``search_path`` and pgvector is installed.)
* Reads run in a read-only transaction. :func:`create_turbovec_index` needs
  ``unrestricted`` mode plus ``MCPG_ALLOW_DDL``, is refused when tenant roles are
  configured (it runs on an autocommit connection as the pool login; see
  :func:`require_untenanted`), and probes the primary. It builds only plain
  columns and the one fixed pgvector cast expression, never caller-supplied SQL.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

from mcpg.config import TURBOVEC_TUNING_BOUNDS
from mcpg.database import Database
from mcpg.errors import MCPgError
from mcpg.identifiers import IdentifierError, ensure_identifier, quote_identifier
from mcpg.sql import SqlDriver

_EXTENSION = "pg_turbovec"
_ACCESS_METHOD = "turbovec"
_MAX_LIMIT = 1000
_DEFAULT_LIMIT = 10
_MAX_DIMENSIONS = 16384
_BIT_WIDTH_MIN, _BIT_WIDTH_MAX = 1, 4
_LISTS_MIN, _LISTS_MAX = 0, 1_000_000
_DIM_MAX = 65535
_DIM_MULTIPLE = 8  # the extension indexes only multiples of 8 dimensions
_TABLE_ALIAS = "t"


# Added to every search so the setting is read on the same connection, in the same statement, as the query.
def _pct(fragment: str) -> str:
    """Escape ``%`` so an identifier containing it survives psycopg's placeholder parsing (params present only)."""
    return fragment.replace("%", "%%")


_SESSION_OVERSAMPLE = "current_setting('turbovec.oversample', true) AS session_oversample"
_PLAN_WARNING = (
    "The planner did not use an index scan for the sampled search, so the ANN and exact results came from the same "
    "kind of scan and a recall near 1.0 proves nothing. Check that a valid turbovec index with the matching "
    "operator class exists and that the table is large enough for the planner to prefer it."
)
_OVERSAMPLE_WARNING = (
    "turbovec.oversample is at its default of 1. On clustered 100k x 64-d data that recalled only about 27% of "
    "the true top 10, and oversample=20 (with rerank_multiplier=256 on a flat index) recalled about 97%. Pass "
    "oversample, set MCPG_TURBOVEC_OVERSAMPLE, or set it per role or database; and measure recall on your own data."
)

# metric -> (operator class, ordering operator). Fixed here, never from the caller.
_METRICS: dict[str, tuple[str, str]] = {
    "inner_product": ("vec_ip_ops", "<#>"),
    "cosine": ("vec_cosine_ops", "<=>"),
    "l2": ("vec_l2_ops", "<->"),
    "l1": ("vec_l1_ops", "<+>"),
}
_OPCLASS_TO_METRIC = {opclass: metric for metric, (opclass, _op) in _METRICS.items()}
# The tuning settings worth surfacing; all are ``turbovec.*`` and only visible after LOAD.
_TUNING_SETTINGS = (
    "oversample",
    "rerank_multiplier",
    "search_k",
    "probes",
    "max_probes",
    "scan_parallelism",
    "cache_size_mb",
    "normalize_on_insert",
    "bit_width_default",
)
_EXTENSION_SCHEMA_SQL = (
    "SELECT n.nspname AS schema FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace WHERE e.extname = %s"
)
# The owning extension of the column's type (NULL for a user-defined or built-in type): a type is only
# trusted as turbovec's or pgvector's if the extension actually owns it, not because of its name.
_COLUMN_TYPE_SQL = (
    "SELECT t.typname AS typname, tn.nspname AS type_schema, ext.extname AS type_extension FROM pg_attribute a "
    "JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace "
    "JOIN pg_type t ON t.oid = a.atttypid JOIN pg_namespace tn ON tn.oid = t.typnamespace "
    "LEFT JOIN pg_depend d ON d.classid = 'pg_type'::regclass AND d.objid = t.oid AND d.deptype = 'e' "
    "LEFT JOIN pg_extension ext ON ext.oid = d.refobjid "
    "WHERE n.nspname = %s AND c.relname = %s AND a.attname = %s AND a.attnum > 0 AND NOT a.attisdropped"
)


class TurboVecError(MCPgError):
    """Raised when a pg_turbovec operation cannot complete."""


def require_untenanted(
    default_role: str | None,
    allowed_roles: tuple[str, ...],
    tool: str = "create_turbovec_index",
    reason: str = "it runs as the connection login and would bypass per-role privilege separation",
    oidc_role_claim: str | None = None,
) -> None:
    """Refuse a tool when per-request tenant roles are in force.

    One guard for every pg_turbovec tool that cannot respect the tenant boundary:

    * ``create_turbovec_index`` (DDL) runs on an autocommit pool connection as the connection login, which
      would bypass the per-role privilege separation that ``MCPG_DEFAULT_ROLE`` /
      ``MCPG_ALLOWED_ROLES`` enforce.
    * the whole-index statistics / health tool reports figures that include rows hidden by
      row-level security, and the extension offers no per-role variant.

    Tenancy is active when a default role, an allow-list, or an OIDC role claim (which supplies the
    role per request) is configured. ``tool`` and ``reason`` name the refused tool in the error.
    """
    if default_role is not None or allowed_roles or oidc_role_claim is not None:
        raise TurboVecError(
            f"{tool} is disabled when MCPG_DEFAULT_ROLE / MCPG_ALLOWED_ROLES / MCPG_OIDC_ROLE_CLAIM is set: {reason}"
        )


# ---------------------------------------------------------------------------
# Return shapes
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TurboVecIndexInfo:
    """A pg_turbovec index and the options the catalog reports for it."""

    table_schema: str
    index: str
    table: str
    columns: list[str] = field(default_factory=list)
    opclass: str | None = None
    metric: str | None = None
    bit_width: int | None = None
    lists: int | None = None
    dim: int | None = None
    size_bytes: int | None = None
    is_expression: bool = False
    is_partial: bool = False
    # False for an index PostgreSQL will not use (an INVALID leftover or one still being built).
    is_valid: bool = True
    # ``pg_get_indexdef`` output: the authoritative description, and the only
    # place an expression or partial-index predicate is visible.
    definition: str | None = None
    # Every reloption, parsed, including ones not surfaced as typed fields.
    index_options: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TurboVecStatus:
    """Whether pg_turbovec is usable here, and what to watch for."""

    installed: bool
    available: bool = False
    version: str | None = None
    library_loaded: bool = False
    index_count: int = 0
    settings: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class TurboVecIndexHealth:
    """The extension's own degradation and integrity report for one index."""

    table_schema: str
    index: str
    degraded: bool | None = None
    lists: int | None = None
    n_vectors: int | None = None
    scan_fraction: float | None = None
    est_slowdown: float | None = None
    recovery: str | None = None
    wire_version: int | None = None
    kind: str | None = None
    slot_count: int | None = None
    count_matches: bool | None = None
    duplicate_id: int | None = None
    is_corrupt: bool | None = None
    tombstone_density: float | None = None
    reason: str | None = None


@dataclass(frozen=True)
class TurboVecHit:
    """One neighbour. ``distance`` is the raw operator value: smaller is closer."""

    distance: float
    row: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TurboVecSearchResult:
    """A nearest-neighbour search outcome."""

    table_schema: str
    table: str
    column: str
    metric: str
    operator: str
    limit: int
    hits: list[TurboVecHit] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # The turbovec.* settings applied to this one query with SET LOCAL (empty = the session's own values).
    settings_applied: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class TurboVecTuning:
    """Per-search ``turbovec.*`` settings, applied to one query with ``SET LOCAL``.

    ``oversample`` is the one that matters most: at its default of 1 a search recalled only
    about 27% of the true top 10 on clustered 100k x 64-d data, and 20 raised that to about
    97% (with ``rerank_multiplier = 256`` on a flat index; see ``docs/pg_turbovec.md``).
    ``None`` leaves the session's own value alone.
    Ranges are the extension's own (read from ``pg_settings`` on 2.16.4).
    """

    oversample: float | None = None
    rerank_multiplier: float | None = None
    search_k: int | None = None
    probes: int | None = None

    def __post_init__(self) -> None:
        for name in TURBOVEC_TUNING_BOUNDS:
            self._check(name, getattr(self, name))

    @staticmethod
    def _check(name: str, value: Any) -> None:
        if value is None:
            return
        low, high = TURBOVEC_TUNING_BOUNDS[name]
        integer = name in {"search_k", "probes"}
        valid_type = isinstance(value, int) if integer else isinstance(value, int | float)
        if isinstance(value, bool) or not valid_type:
            raise TurboVecError(f"{name} must be {'an integer' if integer else 'a number'}; got {value!r}")
        if not math.isfinite(float(value)) or not low <= value <= high:
            raise TurboVecError(f"{name} must be between {low:g} and {high:g}; got {value!r}")

    def over(self, defaults: TurboVecTuning | None) -> TurboVecTuning:
        """This tuning, with ``defaults`` filling every setting left unset (per-call wins)."""
        if defaults is None:
            return self
        return TurboVecTuning(
            oversample=self.oversample if self.oversample is not None else defaults.oversample,
            rerank_multiplier=(
                self.rerank_multiplier if self.rerank_multiplier is not None else defaults.rerank_multiplier
            ),
            search_k=self.search_k if self.search_k is not None else defaults.search_k,
            probes=self.probes if self.probes is not None else defaults.probes,
        )

    def assignments(self) -> dict[str, str]:
        """``{setting: literal}`` for the settings that are set; the literals are validated numbers."""
        rendered: dict[str, str] = {}
        if self.oversample is not None:
            rendered["oversample"] = repr(float(self.oversample))
        if self.rerank_multiplier is not None:
            rendered["rerank_multiplier"] = repr(float(self.rerank_multiplier))
        if self.search_k is not None:
            rendered["search_k"] = str(int(self.search_k))
        if self.probes is not None:
            rendered["probes"] = str(int(self.probes))
        return rendered


@dataclass(frozen=True)
class CreateTurboVecIndexResult:
    """What :func:`create_turbovec_index` built."""

    table_schema: str
    table: str
    column: str
    index: str
    metric: str
    opclass: str
    options: dict[str, Any] = field(default_factory=dict)
    expression: bool = False
    concurrently: bool = True
    create_sql: str = ""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _validate_identifier(name: str, kind: str) -> None:
    try:
        ensure_identifier(name, kind)
    except IdentifierError as exc:
        raise TurboVecError(str(exc)) from exc


def _quote_ident(name: str) -> str:
    """Quote an identifier with the project's shared helper (validated, embedded quotes doubled)."""
    try:
        return quote_identifier(name)
    except IdentifierError as exc:
        raise TurboVecError(str(exc)) from exc


def _maybe_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return int(number) if math.isfinite(number) and number == int(number) else None


def _maybe_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _validate_metric(metric: str) -> tuple[str, str]:
    if metric not in _METRICS:
        raise TurboVecError(f"metric must be one of {sorted(_METRICS)}; got {metric!r}")
    return _METRICS[metric]


def _validate_dim(value: int | None) -> None:
    """``dim`` is 0 (auto) or a positive multiple of 8 (the extension's own rule, verified on 2.16.4)."""
    if value is None:
        return
    ok = isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= _DIM_MAX
    if not ok or value % _DIM_MULTIPLE != 0:
        raise TurboVecError(f"dim must be 0 (auto) or a multiple of {_DIM_MULTIPLE} up to {_DIM_MAX}; got {value!r}")


def _validate_limit(value: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= _MAX_LIMIT:
        raise TurboVecError(f"limit must be an integer between 1 and {_MAX_LIMIT}; got {value!r}")


def _validate_int_option(name: str, value: int | None, low: int, high: int) -> None:
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise TurboVecError(f"{name} must be an integer between {low} and {high}; got {value!r}")


def _validate_query_vector(vector: list[float]) -> str:
    """Validate the query vector and render it as the extension's text form ``[a,b,c]``."""
    if not isinstance(vector, list) or not 1 <= len(vector) <= _MAX_DIMENSIONS:
        raise TurboVecError(f"query_vector must be a list of 1 to {_MAX_DIMENSIONS} numbers")
    rendered: list[str] = []
    for value in vector:
        # Numbers only: float("1") would accept a numeric string, which is not a vector element.
        number = _maybe_float(value) if isinstance(value, int | float) else None
        if number is None:
            raise TurboVecError("query_vector must contain only finite numbers")
        rendered.append(repr(number))
    return "[" + ",".join(rendered) + "]"


def _parse_reloptions(raw: Any) -> dict[str, Any]:
    """Parse ``pg_class.reloptions`` (``text[]`` of ``key=value``) into a dict.

    ``bit_width`` / ``lists`` / ``dim`` / ``assign_dups`` are coerced to int when
    they are whole numbers; ``graph`` to bool; everything else stays a string so
    options added upstream later remain reachable. Malformed entries are skipped.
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
        if key in {"bit_width", "lists", "dim", "assign_dups"}:
            number = _maybe_int(value)
            parsed[key] = number if number is not None else value
        elif key == "graph":
            parsed[key] = value.lower() in {"true", "on", "1", "yes"}
        else:
            parsed[key] = value
    return parsed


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
    (SELECT oc.opcname FROM pg_opclass oc WHERE oc.oid = ix.indclass[0]) AS opclass,
    i.reloptions AS reloptions,
    pg_get_indexdef(i.oid) AS definition,
    pg_relation_size(i.oid) AS size_bytes,
    (ix.indexprs IS NOT NULL) AS is_expression,
    (ix.indpred IS NOT NULL) AS is_partial,
    (ix.indisvalid AND ix.indisready) AS is_valid
FROM pg_index ix
JOIN pg_class i      ON i.oid = ix.indexrelid
JOIN pg_class t      ON t.oid = ix.indrelid
JOIN pg_namespace n  ON n.oid = i.relnamespace
JOIN pg_am am        ON am.oid = i.relam
WHERE am.amname = 'turbovec'
"""

_LIST_INDEXES_SQL = _INDEX_SELECT + "ORDER BY n.nspname, i.relname"
_FETCH_ONE_INDEX_SQL = _INDEX_SELECT + "AND n.nspname = %s AND i.relname = %s"
_INDEXES_ON_TABLE_SQL = _INDEX_SELECT + "AND n.nspname = %s AND t.relname = %s"


def _info_from_row(cells: dict[str, Any]) -> TurboVecIndexInfo:
    options = _parse_reloptions(cells.get("reloptions"))
    opclass = cells.get("opclass") if isinstance(cells.get("opclass"), str) else None
    columns = cells.get("columns")
    return TurboVecIndexInfo(
        table_schema=cells["schema"],
        index=cells["index"],
        table=cells["table"],
        columns=[str(c) for c in columns if c is not None] if isinstance(columns, list) else [],
        opclass=opclass,
        metric=_OPCLASS_TO_METRIC.get(opclass) if opclass else None,
        bit_width=options.get("bit_width") if isinstance(options.get("bit_width"), int) else None,
        lists=options.get("lists") if isinstance(options.get("lists"), int) else None,
        dim=options.get("dim") if isinstance(options.get("dim"), int) else None,
        size_bytes=_maybe_int(cells.get("size_bytes")),
        is_expression=bool(cells.get("is_expression")),
        is_partial=bool(cells.get("is_partial")),
        is_valid=cells.get("is_valid") is not False,
        definition=cells.get("definition") if isinstance(cells.get("definition"), str) else None,
        index_options=options,
    )


async def _extension_schema(driver: SqlDriver, *, on_primary: bool = False) -> str | None:
    """The schema pg_turbovec is installed in, or ``None`` if it is not installed.

    With ``on_primary`` the probe is not flagged read-only, so a replica-routing
    driver sends it to the primary; DDL must not trust a replica that may lag.
    """
    rows = await driver.execute_query(_EXTENSION_SCHEMA_SQL, params=[_EXTENSION], force_readonly=not on_primary)
    return str(rows[0].cells["schema"]) if rows else None


async def _require_extension_schema(driver: SqlDriver, *, on_primary: bool = False) -> str:
    schema = await _extension_schema(driver, on_primary=on_primary)
    if schema is None:
        raise TurboVecError("pg_turbovec extension is not installed in this database")
    return schema


@dataclass(frozen=True)
class _ColumnKind:
    """How a column is turned into a ``turbovec.vector`` expression."""

    native: bool  # already a turbovec.vector
    type_name: str


async def _column_kind(
    driver: SqlDriver, schema: str, table: str, column: str, *, on_primary: bool = False
) -> _ColumnKind:
    """Classify the column by the extension that owns its type.

    Only ``pg_turbovec``'s ``vector`` is indexed directly and only pgvector's ``vector`` / ``halfvec`` are cast.
    A user-defined type that merely shares those names is refused: casting it to ``real[]`` would run its
    cast function with the pool's privileges.
    """
    rows = await driver.execute_query(_COLUMN_TYPE_SQL, params=[schema, table, column], force_readonly=not on_primary)
    if not rows:
        raise TurboVecError(f"column {schema}.{table}.{column} does not exist")
    type_name = str(rows[0].cells["typname"])
    type_schema = str(rows[0].cells["type_schema"])
    owner = rows[0].cells.get("type_extension")
    if owner == _EXTENSION and type_name == "vector":
        return _ColumnKind(native=True, type_name=type_name)
    if owner == "vector" and type_name in {"vector", "halfvec"}:
        return _ColumnKind(native=False, type_name=type_name)  # pgvector
    raise TurboVecError(
        f"column {schema}.{table}.{column} has type {type_schema}.{type_name}; pg_turbovec indexes "
        "turbovec.vector, or a pgvector vector / halfvec column through a cast"
    )


def _vector_expression(ext: str, column: str, kind: _ColumnKind, *, alias: str | None = None) -> str:
    """The expression that yields a ``turbovec.vector`` for ``column`` (optionally qualified by a table alias)."""
    quoted = _quote_ident(column) if alias is None else f"{alias}.{_quote_ident(column)}"
    return quoted if kind.native else f"(({quoted}::real[])::{ext}.vector)"


# ---------------------------------------------------------------------------
# Read helpers
# ---------------------------------------------------------------------------


async def list_turbovec_indexes(driver: SqlDriver) -> list[TurboVecIndexInfo]:
    """List every pg_turbovec index; empty when the extension is absent."""
    if await _extension_schema(driver) is None:
        return []
    rows = await driver.execute_query(_LIST_INDEXES_SQL, force_readonly=True)
    return [_info_from_row(row.cells) for row in rows or []]


async def get_turbovec_index_metadata(driver: SqlDriver, schema: str, index: str) -> TurboVecIndexInfo:
    """Return one turbovec index's metadata.

    Raises:
        TurboVecError: the extension is not installed, an identifier is invalid,
            or no pg_turbovec index has that name.
    """
    _validate_identifier(schema, "schema")
    _validate_identifier(index, "index")
    await _require_extension_schema(driver)
    rows = await driver.execute_query(_FETCH_ONE_INDEX_SQL, params=[schema, index], force_readonly=True)
    if not rows:
        raise TurboVecError(f"no pg_turbovec index named {schema}.{index}")
    return _info_from_row(rows[0].cells)


async def get_turbovec_status(driver: SqlDriver) -> TurboVecStatus:
    """Report whether pg_turbovec is available / installed / loaded, and its tuning settings.

    The extension needs no ``shared_preload_libraries`` entry (verified on
    2.16.4), but its ``turbovec.*`` settings only exist once the library is
    loaded in the session, so ``settings`` can be empty on a fresh connection.
    """
    ext_rows = await driver.execute_query(
        "SELECT extversion FROM pg_extension WHERE extname = %s", params=[_EXTENSION], force_readonly=True
    )
    avail_rows = await driver.execute_query(
        "SELECT default_version FROM pg_available_extensions WHERE name = %s", params=[_EXTENSION], force_readonly=True
    )
    available = bool(avail_rows)
    if not ext_rows:
        note = (
            "pg_turbovec is not available on this server: its extension files are not installed."
            if not available
            else "pg_turbovec is available; run enable_extension('pg_turbovec')."
        )
        return TurboVecStatus(installed=False, available=available, notes=[note])

    version = str(ext_rows[0].cells["extversion"])
    names = ", ".join(f"current_setting('turbovec.{name}', true) AS {name}" for name in _TUNING_SETTINGS)
    setting_rows = await driver.execute_query(f"SELECT {names}", force_readonly=True)
    cells = setting_rows[0].cells if setting_rows else {}
    settings = {name: str(cells[name]) for name in _TUNING_SETTINGS if cells.get(name) is not None}
    # A value set with ALTER DATABASE / ALTER ROLE is visible to current_setting() as a placeholder before the
    # library loads, but pg_settings lists no turbovec.* rows until it does (verified on 2.16.4), so that is the
    # reliable "is the library loaded in this backend" signal.
    loaded_rows = await driver.execute_query(
        "SELECT count(*) AS n FROM pg_settings WHERE name LIKE 'turbovec.%'", force_readonly=True
    )
    library_loaded = (_maybe_int(loaded_rows[0].cells["n"]) or 0) > 0 if loaded_rows else False
    count_rows = await driver.execute_query(
        "SELECT count(*) AS n FROM pg_index ix JOIN pg_class i ON i.oid = ix.indexrelid "
        "JOIN pg_am am ON am.oid = i.relam WHERE am.amname = 'turbovec'",
        force_readonly=True,
    )
    notes = [
        "No shared_preload_libraries entry is needed.",
        "The first query on each new connection materialises the index into a backend-local cache "
        "(about 0.2 s on 100k x 64d); later queries are fast. Recall is governed mostly by turbovec.oversample.",
    ]
    if not available:
        notes.insert(0, "The extension is installed but its files are missing from the server; reinstall the package.")
    if not library_loaded:
        notes.append(
            "The turbovec library is not loaded in this session yet (LOAD 'pg_turbovec' loads it); settings "
            "listed here come from ALTER DATABASE / ALTER ROLE or are absent."
        )
    return TurboVecStatus(
        installed=True,
        available=available,
        version=version,
        library_loaded=library_loaded,
        index_count=(_maybe_int(count_rows[0].cells["n"]) or 0) if count_rows else 0,
        settings=settings,
        notes=notes,
    )


async def get_turbovec_index_health(driver: SqlDriver, schema: str, index: str) -> TurboVecIndexHealth:
    """The extension's degradation and integrity report for one index (read-only).

    Wraps ``index_degradation`` and ``turbovec_check``. Note that deleting rows
    did not mark an index degraded in testing; ``REINDEX`` is what reclaims the
    space and refreshes ``n_vectors``.
    """
    await get_turbovec_index_metadata(driver, schema, index)
    ext = _quote_ident(await _require_extension_schema(driver))
    ref = f"{_quote_ident(schema)}.{_quote_ident(index)}"
    # Resolve the name once: both reports must describe the same index even if it is dropped and recreated.
    oid_rows = await driver.execute_query("SELECT %s::regclass::oid AS oid", params=[ref], force_readonly=True)
    oid = int(oid_rows[0].cells["oid"]) if oid_rows else 0
    degradation = await driver.execute_query(
        f"SELECT * FROM {ext}.index_degradation(%s::oid)", params=[oid], force_readonly=True
    )
    check = await driver.execute_query(
        f"SELECT * FROM {ext}.turbovec_check(%s::oid)", params=[oid], force_readonly=True
    )
    d = degradation[0].cells if degradation else {}
    c = check[0].cells if check else {}
    return TurboVecIndexHealth(
        table_schema=schema,
        index=index,
        degraded=d.get("degraded") if isinstance(d.get("degraded"), bool) else None,
        lists=_maybe_int(d.get("lists")),
        n_vectors=_maybe_int(d.get("n_vectors")),
        scan_fraction=_maybe_float(d.get("scan_fraction")),
        est_slowdown=_maybe_float(d.get("est_slowdown")),
        recovery=str(d["recovery"]) if d.get("recovery") else None,
        wire_version=_maybe_int(c.get("wire_version")),
        kind=str(c["kind"]) if c.get("kind") is not None else None,
        slot_count=_maybe_int(c.get("slot_count")),
        count_matches=c.get("count_matches") if isinstance(c.get("count_matches"), bool) else None,
        duplicate_id=_maybe_int(c.get("duplicate_id")),
        is_corrupt=c.get("is_corrupt") if isinstance(c.get("is_corrupt"), bool) else None,
        tombstone_density=_maybe_float(c.get("tombstone_density")),
        reason=str(c["reason"]) if c.get("reason") else None,
    )


def _validate_search_arguments(
    *,
    schema: str,
    table: str,
    column: str,
    metric: str,
    limit: int,
    columns: list[str] | None,
) -> list[str]:
    """Validate :func:`turbovec_search` arguments; return the columns to select."""
    _validate_identifier(schema, "schema")
    _validate_identifier(table, "table")
    _validate_identifier(column, "column")
    _validate_metric(metric)
    _validate_limit(limit)
    if not columns or not isinstance(columns, list):
        raise TurboVecError("columns must list at least one column to return (for example the primary key)")
    for name in columns:
        _validate_identifier(name, "column")
    return list(columns)


async def turbovec_search(
    driver: SqlDriver,
    *,
    schema: str,
    table: str,
    column: str,
    query_vector: list[float],
    columns: list[str],
    metric: str = "inner_product",
    limit: int = _DEFAULT_LIMIT,
    tuning: TurboVecTuning | None = None,
    defaults: TurboVecTuning | None = None,
) -> TurboVecSearchResult:
    """Nearest neighbours of ``query_vector``, ordered by the metric's operator.

    Builds::

        SELECT t."<c>"..., <expr> OPERATOR(<ext>.<op>) %s::<ext>.vector AS distance
        FROM "<schema>"."<table>" AS t
        ORDER BY <expr> OPERATOR(<ext>.<op>) %s::<ext>.vector
        LIMIT %s

    where ``<expr>`` is the column itself (a native ``turbovec.vector``) or
    ``("col"::real[])::<ext>.vector`` for a pgvector column, and ``<op>`` is
    ``<#>`` / ``<=>`` / ``<->`` / ``<+>`` for ``inner_product`` / ``cosine`` /
    ``l2`` / ``l1``. The index is used only if one exists whose operator class
    matches the metric (and, for a pgvector column, whose expression is the
    same cast); otherwise this is an exact sequential scan, and ``warnings`` says
    so. ``distance`` is the raw operator value, smaller is closer (``<#>`` is the
    *negative* inner product). Rows with a NULL distance are dropped. The
    transaction is read-only.

    **Tuning.** ``tuning`` (per call) and ``defaults`` (server-wide, from
    ``MCPG_TURBOVEC_*``) set ``turbovec.oversample`` / ``rerank_multiplier`` /
    ``search_k`` / ``probes`` for this one query: the statement is sent as
    ``SET LOCAL turbovec.x = <n>; SELECT ...``, which applies inside the query's
    own read-only transaction and does not leak to later calls on the pooled
    connection (verified on 2.16.4). Per-call values win over the defaults. In
    that form the query vector and limit are validated numbers written into the
    statement (a multi-statement call cannot take bound parameters); without
    tuning they stay bound parameters. ``warnings`` says when ``oversample`` is
    left at its default of 1, because that recalled only about 27% of the true
    top 10 on clustered 100k x 64-d data (20, with ``rerank_multiplier = 256`` on a flat index, recalled about 97%).

    Raises:
        TurboVecError: extension missing, invalid arguments or tuning, an
            unsupported column type, or the search fails (for example a
            dimension mismatch).
    """
    select_columns = _validate_search_arguments(
        schema=schema, table=table, column=column, metric=metric, limit=limit, columns=columns
    )
    vector_text = _validate_query_vector(query_vector)
    effective = (tuning or TurboVecTuning()).over(defaults)
    assignments = effective.assignments()
    opclass, operator = _METRICS[metric]
    ext_schema = await _require_extension_schema(driver)
    kind = await _column_kind(driver, schema, table, column)
    warnings = await _index_warnings(driver, schema, table, column, kind, opclass, metric)

    ext = _quote_ident(ext_schema)
    alias = _TABLE_ALIAS
    expression = _vector_expression(ext, column, kind, alias=alias)
    projection = "".join(
        f"{alias}.{_quote_ident(name)} AS {_quote_ident('c_' + str(i))}, " for i, name in enumerate(select_columns)
    )
    from_clause = f"FROM {_quote_ident(schema)}.{_quote_ident(table)} AS {alias} "
    params: list[Any] | None
    if assignments:
        # A multi-statement call cannot use bound parameters, so the vector (validated finite numbers) and
        # the limit (a validated int) are written in; every SET LOCAL value is a validated number as well.
        distance = f"{expression} OPERATOR({ext}.{operator}) '{vector_text}'::{ext}.vector"
        set_local = "".join(f"SET LOCAL turbovec.{name} = {value}; " for name, value in assignments.items())
        sql = (
            f"{set_local}SELECT {projection}{distance} AS distance, {_SESSION_OVERSAMPLE} "
            f"{from_clause}ORDER BY {distance} LIMIT {limit}"
        )
        params = None
    else:
        # With bound parameters psycopg parses the SQL text for placeholders, so a literal % inside a quoted
        # identifier must be doubled. (The tuned form above sends no parameters, so it needs no escaping.)
        distance = f"{_pct(expression)} OPERATOR({_pct(ext)}.{operator}) %s::{_pct(ext)}.vector"
        sql = (
            f"SELECT {_pct(projection)}{distance} AS distance, {_SESSION_OVERSAMPLE} "
            f"{_pct(from_clause)}ORDER BY {distance} LIMIT %s"
        )
        params = [vector_text, vector_text, limit]
    try:
        rows = await driver.execute_query(sql, params=params, force_readonly=True)
    except Exception as exc:
        raise TurboVecError(f"search failed: {exc}") from exc
    hits = [
        TurboVecHit(
            distance=float(row.cells["distance"]),
            row={name: row.cells[f"c_{i}"] for i, name in enumerate(select_columns)},
        )
        for row in rows or []
        if row.cells["distance"] is not None
    ]
    # The value the query actually ran with: read in the same statement, so it is the same connection and
    # reflects any SET LOCAL just applied. With no rows it is unknown, so fall back to what was requested.
    ran_with = _maybe_float(rows[0].cells.get("session_oversample")) if rows else effective.oversample
    if ran_with is None or ran_with <= 1.0:
        warnings.append(_OVERSAMPLE_WARNING)
    return TurboVecSearchResult(
        table_schema=schema,
        table=table,
        column=column,
        metric=metric,
        operator=operator,
        limit=limit,
        hits=hits,
        warnings=warnings,
        settings_applied=assignments,
    )


async def _index_warnings(
    driver: SqlDriver, schema: str, table: str, column: str, kind: _ColumnKind, opclass: str, metric: str
) -> list[str]:
    """Say so when no usable turbovec index can serve this search (so it is an exact scan).

    An INVALID or not-yet-ready index, and a partial index (whose predicate this search does not imply),
    are not counted: PostgreSQL will not use them for it. A pgvector expression index is matched on the
    column name as PostgreSQL itself would render it (``quote_ident``), so quoted names are found.
    """
    rows = await driver.execute_query(_INDEXES_ON_TABLE_SQL, params=[schema, table], force_readonly=True)
    quoted: str | None = None
    if not kind.native:
        quote_rows = await driver.execute_query("SELECT quote_ident(%s) AS q", params=[column], force_readonly=True)
        quoted = str(quote_rows[0].cells["q"]) if quote_rows else _quote_ident(column)
    unusable = 0
    for row in rows or []:
        info = _info_from_row(row.cells)
        if info.opclass != opclass:
            continue
        # A native column index lists the column; a pgvector index is an expression over it.
        covers = (kind.native and column in info.columns) or (
            not kind.native
            and info.is_expression
            and info.definition is not None
            and f"({quoted})::real[]" in info.definition
        )
        if not covers:
            continue
        if not info.is_valid or info.is_partial:
            unusable += 1
            continue
        return []
    note = " (an invalid or partial index covering it was not counted)" if unusable else ""
    return [
        f"No usable pg_turbovec index with operator class {opclass} covers {schema}.{table}.{column}{note}, so the "
        f"{metric} search is an exact sequential scan (the planner only uses an index for the operator that "
        "matches its operator class)."
    ]


# ---------------------------------------------------------------------------
# DDL
# ---------------------------------------------------------------------------


async def create_turbovec_index(
    database: Database,
    *,
    schema: str,
    table: str,
    column: str,
    index: str,
    metric: str = "inner_product",
    bit_width: int | None = None,
    lists: int | None = None,
    dim: int | None = None,
    concurrently: bool = True,
) -> CreateTurboVecIndexResult:
    """Create a turbovec index over a vector column.

    ``metric`` selects the operator class (``inner_product`` is the extension's
    default). A native ``turbovec.vector`` column is indexed directly; a pgvector
    ``vector`` / ``halfvec`` column is indexed through the fixed expression
    ``(("col"::real[])::turbovec.vector)``. Options that are not supplied are
    left out so the extension's defaults apply (``bit_width`` 4, flat). ``graph``
    is not offered: the extension marks it deprecated. The statement runs on an
    autocommit connection (``CREATE INDEX CONCURRENTLY`` cannot run in a
    transaction block); if a concurrent build fails it can leave an INVALID
    index, and the error says how to drop it.

    Raises:
        TurboVecError: extension missing, an argument is invalid, the column type
            is unsupported, or the DDL fails.
    """
    if not isinstance(concurrently, bool):
        raise TurboVecError(f"concurrently must be a bool; got {concurrently!r}")
    _validate_identifier(schema, "schema")
    _validate_identifier(table, "table")
    _validate_identifier(column, "column")
    _validate_identifier(index, "index")
    opclass, _operator = _validate_metric(metric)
    _validate_int_option("bit_width", bit_width, _BIT_WIDTH_MIN, _BIT_WIDTH_MAX)
    _validate_int_option("lists", lists, _LISTS_MIN, _LISTS_MAX)
    _validate_dim(dim)
    driver = database.driver()
    ext_schema = await _extension_schema(driver, on_primary=True)
    if ext_schema is None:
        raise TurboVecError("pg_turbovec extension is not installed; call enable_extension('pg_turbovec') first")
    ext = _quote_ident(ext_schema)
    kind = await _column_kind(driver, schema, table, column, on_primary=True)

    options = {
        name: value for name, value in (("bit_width", bit_width), ("lists", lists), ("dim", dim)) if value is not None
    }
    with_clause = f" WITH ({', '.join(f'{k} = {v}' for k, v in options.items())})" if options else ""
    target = _vector_expression(ext, column, kind)
    sql = (
        f"CREATE INDEX{' CONCURRENTLY' if concurrently else ''} {_quote_ident(index)} "
        f"ON {_quote_ident(schema)}.{_quote_ident(table)} "
        f"USING {_ACCESS_METHOD} ({target} {ext}.{opclass}){with_clause}"
    )
    try:
        await database.run_unmanaged(sql)
    except Exception as exc:
        hint = await _invalid_index_hint(database, schema, table, index) if concurrently else ""
        raise TurboVecError(f"CREATE INDEX failed: {exc}.{hint}") from exc
    return CreateTurboVecIndexResult(
        table_schema=schema,
        table=table,
        column=column,
        index=index,
        metric=metric,
        opclass=opclass,
        options=options,
        expression=not kind.native,
        concurrently=concurrently,
        create_sql=sql,
    )


async def _invalid_index_hint(database: Database, schema: str, table: str, index: str) -> str:
    """Describe what a failed CREATE INDEX CONCURRENTLY left behind (best-effort, advisory only).

    The lookup is scoped to this table and to the turbovec access method, so an unrelated index that merely
    shares the name is reported as a name conflict and never as something to drop. An index that is not yet valid
    is also what another session's *running* build looks like; ``pg_stat_progress_create_index`` shows builds in
    this database, but PostgreSQL hides rows from other roles, so a leftover is only *probably* a leftover and
    the advice says to confirm no build is running first.
    """
    try:
        rows = await database.driver().execute_query(
            "SELECT (t.relname = %s AND am.amname = 'turbovec') AS ours, "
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
        f"(DROP INDEX CONCURRENTLY {_quote_ident(schema)}.{_quote_ident(index)}) before retrying."
    )


# ---------------------------------------------------------------------------
# Recall measurement
# ---------------------------------------------------------------------------

_MAX_RECALL_SAMPLE = 100
_SET_EXACT = "SET LOCAL enable_indexscan = off; SET LOCAL enable_bitmapscan = off; "
_VECTOR_TEXT = re.compile(r"^\[[0-9eE+\-., ]+\]$")


@dataclass(frozen=True)
class TurboVecRecallReport:
    """Mean recall@k of the index against an exact sequential scan, over sampled rows."""

    table_schema: str
    table: str
    column: str
    metric: str
    k: int
    sample_size: int
    mean_recall: float
    settings_applied: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def _validate_recall_arguments(
    schema: str, table: str, column: str, id_column: str, metric: str, k: int, sample_size: int
) -> None:
    for value, kind in ((schema, "schema"), (table, "table"), (column, "column"), (id_column, "id_column")):
        _validate_identifier(value, kind)
    _validate_metric(metric)
    _validate_limit(k)
    if isinstance(sample_size, bool) or not isinstance(sample_size, int) or not 1 <= sample_size <= _MAX_RECALL_SAMPLE:
        raise TurboVecError(f"sample_size must be an integer between 1 and {_MAX_RECALL_SAMPLE}; got {sample_size!r}")


async def _plan_uses_index(driver: SqlDriver, explain_sql: str) -> bool:
    """Whether the EXPLAIN output for the (tuned) index query mentions an index scan."""
    plan = await driver.execute_query(explain_sql, force_readonly=True)
    return "Index" in " ".join(str(next(iter(r.cells.values()), "")) for r in plan or [])


async def turbovec_recall_at_k(
    driver: SqlDriver,
    *,
    schema: str,
    table: str,
    column: str,
    id_column: str,
    metric: str = "inner_product",
    k: int = _DEFAULT_LIMIT,
    sample_size: int = 20,
    tuning: TurboVecTuning | None = None,
    defaults: TurboVecTuning | None = None,
) -> TurboVecRecallReport:
    """Measure recall@k of the turbovec index against an exact scan, with the given tuning.

    Takes ``sample_size`` rows in ``id_column`` order and uses each row's own vector as a query. For
    each it runs the top-``k`` search through the index (with the ``tuning`` / ``defaults`` applied as
    ``SET LOCAL`` for that statement only) and again with index and bitmap scans disabled, which makes
    PostgreSQL compute the same operator over every row. The report is the mean overlap. Use it to see
    what ``oversample`` / ``rerank_multiplier`` / ``search_k`` / ``probes`` buy you on your own data: on
    clustered 100k x 64-d test data the defaults recalled about 27% and a tuned call about 97%.

    A query vector comes from the database as text and is checked to be a bracketed list of numbers before
    it is written into the statement (a multi-statement call cannot take bound parameters). If no usable
    index covers the column, both queries are exact scans, the recall is trivially 1.0, and ``warnings``
    says so. The transaction is read-only. Cost is ``2 * sample_size`` queries, one of them a full scan.

    Raises:
        TurboVecError: extension missing, invalid arguments or tuning, an unsupported column type, or a
            query fails.
    """
    _validate_recall_arguments(schema, table, column, id_column, metric, k, sample_size)
    effective = (tuning or TurboVecTuning()).over(defaults)
    assignments = effective.assignments()
    opclass, operator = _METRICS[metric]
    ext_schema = await _require_extension_schema(driver)
    kind = await _column_kind(driver, schema, table, column)
    warnings = await _index_warnings(driver, schema, table, column, kind, opclass, metric)

    ext = _quote_ident(ext_schema)
    expression = _vector_expression(ext, column, kind, alias=_TABLE_ALIAS)
    relation = f"{_quote_ident(schema)}.{_quote_ident(table)} AS {_TABLE_ALIAS}"
    id_expr = f"{_TABLE_ALIAS}.{_quote_ident(id_column)}"
    col_expr = f"{_TABLE_ALIAS}.{_quote_ident(column)}"
    try:
        samples = await driver.execute_query(
            f"SELECT {_pct(id_expr)} AS id, {_pct(col_expr)}::text AS vec FROM {_pct(relation)} "
            f"WHERE {_pct(col_expr)} IS NOT NULL ORDER BY {_pct(id_expr)} LIMIT %s",
            params=[sample_size],
            force_readonly=True,
        )
    except Exception as exc:
        raise TurboVecError(f"could not sample rows: {exc}") from exc

    set_ann = "".join(f"SET LOCAL turbovec.{name} = {value}; " for name, value in assignments.items())
    recalls: list[float] = []
    ran_with: float | None = None
    for position, sample in enumerate(samples or []):
        vec = str(sample.cells["vec"])
        if not _VECTOR_TEXT.match(vec):
            raise TurboVecError("a sampled vector did not look like a bracketed list of numbers; recall not measured")
        order = f"{expression} OPERATOR({ext}.{operator}) '{vec}'::{ext}.vector"
        # Rows with no vector have a NULL distance and sort last; leaving them out keeps a small table from
        # counting them as "neighbours" in the exact result.
        body = f"FROM {relation} WHERE {col_expr} IS NOT NULL ORDER BY {order} LIMIT {k}"
        try:
            ann = await driver.execute_query(
                set_ann + f"SELECT {id_expr} AS id, {_SESSION_OVERSAMPLE} {body}", force_readonly=True
            )
            truth = await driver.execute_query(_SET_EXACT + f"SELECT {id_expr} AS id {body}", force_readonly=True)
            if position == 0 and not await _plan_uses_index(
                driver, set_ann + f"EXPLAIN (COSTS OFF) SELECT {id_expr} AS id {body}"
            ):
                warnings.append(_PLAN_WARNING)
        except Exception as exc:
            raise TurboVecError(f"recall query failed: {exc}") from exc
        if ran_with is None and ann:
            ran_with = _maybe_float(ann[0].cells.get("session_oversample"))
        truth_ids = {row.cells["id"] for row in truth or []}
        if truth_ids:
            recalls.append(len({row.cells["id"] for row in ann or []} & truth_ids) / len(truth_ids))
    # The value the index queries actually ran with (read in the same statement), so a session or database
    # level setting counts; with no sampled rows it is unknown, so fall back to what was requested.
    if ran_with is None:
        ran_with = effective.oversample
    if ran_with is None or ran_with <= 1.0:
        warnings.append(_OVERSAMPLE_WARNING)
    return TurboVecRecallReport(
        table_schema=schema,
        table=table,
        column=column,
        metric=metric,
        k=k,
        sample_size=len(samples or []),
        mean_recall=sum(recalls) / len(recalls) if recalls else 0.0,
        settings_applied=assignments,
        warnings=warnings,
    )


# ---------------------------------------------------------------------------
# Scorecard adapter (audit_database)
# ---------------------------------------------------------------------------


async def audit_turbovec_indexes(driver: SqlDriver) -> Any:
    """Scorecard adapter: a ``CategoryResult``, or ``None`` when pg_turbovec is not installed.

    Flags indexes left INVALID by a failed build. Search quality depends on
    per-query settings, not on a database-wide state, so it is reported by
    ``turbovec_search`` warnings rather than here.
    """
    from mcpg.audit import CategoryResult, MetricResult

    try:
        if await _extension_schema(driver) is None:
            return None
    except Exception:
        return None

    metrics: list[MetricResult] = []
    try:
        invalid = [i for i in await list_turbovec_indexes(driver) if not i.is_valid]
    except Exception:
        return None  # the probe could not run, so claiming "no invalid indexes" would be wrong; omit the category
    if invalid:
        names = [f"{i.table_schema}.{i.index}" for i in invalid]
        metrics.append(
            MetricResult(
                "pg_turbovec:invalid_indexes",
                len(names),
                "index",
                "0 invalid",
                "CRITICAL",
                3,
                "INVALID turbovec indexes (a failed or interrupted build): " + ", ".join(names[:5]),
                "DROP INDEX CONCURRENTLY each one (after confirming no build is running), then recreate it.",
            )
        )
        score = 70
    else:
        metrics.append(
            MetricResult(
                "pg_turbovec:no_findings", "ok", "finding", "no findings", "GOOD", 0, "No invalid turbovec indexes.", ""
            )
        )
        score = 100
    label = "GOOD" if score >= 90 else ("WARNING" if score >= 70 else "CRITICAL")
    return CategoryResult(category="pg_turbovec Indexes", status=label, score=score, metrics=metrics)


__all__ = [
    "CreateTurboVecIndexResult",
    "TurboVecError",
    "TurboVecHit",
    "TurboVecIndexHealth",
    "TurboVecIndexInfo",
    "TurboVecRecallReport",
    "TurboVecSearchResult",
    "TurboVecStatus",
    "TurboVecTuning",
    "audit_turbovec_indexes",
    "create_turbovec_index",
    "get_turbovec_index_health",
    "get_turbovec_index_metadata",
    "get_turbovec_status",
    "list_turbovec_indexes",
    "require_untenanted",
    "turbovec_recall_at_k",
    "turbovec_search",
]
