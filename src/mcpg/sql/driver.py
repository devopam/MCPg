"""PostgreSQL connection pool + query driver — first-party SQL kernel.

This is MCPg's own connection/pool/execution layer, re-authored from the
formerly-vendored ``crystaldba/postgres-mcp`` ``sql_driver.py`` (MIT). It
carries **no** SQL-safety policy — the allowlist lives in
:mod:`mcpg.sql.safety`. Three public names:

* :func:`obfuscate_password` — redact credentials from URLs / error text.
* :class:`DbConnPool` — a lazily-opened ``psycopg`` async connection pool.
* :class:`SqlDriver` — the execute-query adapter every ``mcpg`` module
  depends on, returning :class:`SqlDriver.RowResult` rows.

Behaviour is preserved verbatim from the vendored version (the adversarial
``tests/`` suite pins it); this rewrite only modernises typing and
separates concerns.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from typing import Any, LiteralString
from urllib.parse import urlparse, urlunparse

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool, PoolClosed, PoolTimeout

logger = logging.getLogger(__name__)


def obfuscate_password(text: str | None) -> str | None:
    """Obfuscate any password embedded in connection info.

    Works on connection URLs, libpq DSN strings, and free-form error
    messages — anywhere a ``postgres://user:pass@host`` URL or a
    ``password=…`` parameter might leak. Returns the input unchanged when
    there's nothing to redact (and ``None`` passes through).
    """
    if text is None:
        return None
    if not text:
        return text

    # Try first as a proper URL.
    try:
        parsed = urlparse(text)
        if parsed.scheme and parsed.netloc and parsed.password:
            netloc = parsed.netloc.replace(parsed.password, "****")
            return urlunparse(parsed._replace(netloc=netloc))
    except Exception:
        pass

    # Strings that contain a connection URL but aren't a clean URL:
    # postgres://user:password@host:port/dbname
    url_pattern = re.compile(r"(postgres(?:ql)?:\/\/[^:]+:)([^@]+)(@[^\/\s]+)")
    text = re.sub(url_pattern, r"\1****\3", text)

    # DSN parameter without quotes: password=xxx
    param_pattern = re.compile(r'(password=)([^\s&;"\']+)', re.IGNORECASE)
    text = re.sub(param_pattern, r"\1****", text)

    # DSN parameter, single-quoted value.
    dsn_single_quote = re.compile(r"(password\s*=\s*')([^']+)(')", re.IGNORECASE)
    text = re.sub(dsn_single_quote, r"\1****\3", text)

    # DSN parameter, double-quoted value.
    dsn_double_quote = re.compile(r'(password\s*=\s*")([^"]+)(")', re.IGNORECASE)
    text = re.sub(dsn_double_quote, r"\1****\3", text)

    # SQL-literal syntax: a bare keyword + single-quoted literal, no
    # ``=`` sign — e.g. a foreign-data-wrapper ``OPTIONS (password
    # '...')`` clause (see ``mcpg.redis_fdw.create_redis_user_mapping``)
    # or DDL forms like ``ALTER ROLE x WITH PASSWORD '...'`` / MySQL-style
    # ``IDENTIFIED BY '...'``. None of the ``=``-anchored patterns above
    # match this form, so it needs its own pattern (CodeQL
    # py/clear-text-logging-sensitive-data, alert #5).
    #
    # The literal body is ``(?:[^']|'')*``, not a plain ``[^']+`` --
    # ``create_redis_user_mapping`` escapes embedded ``'`` in the secret
    # by doubling it (standard SQL string-literal syntax:
    # ``password.replace("'", "''")``), so a password containing a
    # literal quote (e.g. ``it's-a-secret`` -> ``it''s-a-secret``) is
    # still one SQL string, not two. A plain ``[^']+`` stops at the
    # *first* embedded quote and only redacts the prefix, leaking
    # everything after it (e.g. ``password '****''s-a-secret'``,
    # verified). This pattern consumes doubled-quote pairs as part of
    # the literal so the whole secret is matched; it's not vulnerable to
    # catastrophic backtracking (the two alternatives never overlap at a
    # given position: unquoted chars vs. a quote pair) -- stress-tested
    # at 50k adversarial chars in ~2ms.
    sql_literal_pattern = re.compile(r"((?:password|identified\s+by)\s+')((?:[^']|'')*)(')", re.IGNORECASE)
    text = re.sub(sql_literal_pattern, r"\1****\3", text)

    return text


def _is_connection_level_error(exc: BaseException) -> bool:
    """Whether ``exc`` means the pool itself is broken (so it should be rebuilt).

    An ordinary SQL error (undefined column, syntax error, statement timeout,
    a query refused by the validator) says nothing about the pool and must not
    cause it to be torn down and rebuilt: that races with other in-flight
    calls (GH #377). A ``PoolTimeout`` means the pool is busy, not broken.
    Client-side libpq failures ("server closed the connection unexpectedly")
    carry no SQLSTATE; server-reported connection exceptions are class ``08``.
    """
    if isinstance(exc, PoolTimeout):
        return False
    if isinstance(exc, PoolClosed):
        return True
    if isinstance(exc, psycopg.OperationalError | psycopg.InterfaceError):
        sqlstate = getattr(exc, "sqlstate", None)
        return sqlstate is None or sqlstate.startswith("08")
    return False


class DbConnPool:
    """A lazily-opened ``psycopg`` async connection pool.

    ``min_size`` / ``max_size`` are MCPg-configurable (ADR-0003); the
    defaults (1 / 5) reproduce the original hardcoded behaviour.
    """

    def __init__(
        self,
        connection_url: str | None = None,
        min_size: int = 1,
        max_size: int = 5,
        *,
        check_connections: bool = True,
    ) -> None:
        self.connection_url = connection_url
        self.min_size = min_size
        self.max_size = max_size
        self.check_connections = check_connections
        self.pool: AsyncConnectionPool | None = None
        self._is_valid = False
        self._last_error: str | None = None
        # Serialises (re)building and closing the pool: without it, overlapping
        # callers each see ``_is_valid`` False and close the pool another caller
        # is opening, and ``close()`` could clear a pool mid-open.
        self._connect_lock = asyncio.Lock()
        # Callers queued on the lock share one failed attempt instead of each
        # repeating a slow connect during an outage: the generation bumps on
        # every attempt, and a failed one leaves its error for the waiters.
        self._open_generation = 0
        self._open_error: ValueError | None = None

    async def pool_connect(self, connection_url: str | None = None) -> AsyncConnectionPool:
        """Open (once) and return the pool, testing it with ``SELECT 1``."""
        if self.pool and self._is_valid:
            return self.pool

        generation = self._open_generation
        async with self._connect_lock:
            # Another caller may have rebuilt the pool while we waited.
            if self.pool and self._is_valid:
                return self.pool
            # Or tried and failed while we waited: share that failure.
            if self._open_generation != generation and self._open_error is not None:
                raise ValueError(str(self._open_error)) from self._open_error
            # Each attempt reports its own outcome: a cancelled or non-ValueError
            # attempt must not leave the previous failure for later callers.
            self._open_error = None
            try:
                pool = await self._open_pool(connection_url)
            except ValueError as exc:
                self._open_error = exc
                raise
            else:
                self._open_error = None
                return pool
            finally:
                self._open_generation += 1

    async def _open_pool(self, connection_url: str | None) -> AsyncConnectionPool:
        url = connection_url or self.connection_url
        self.connection_url = url
        if not url:
            self._is_valid = False
            self._last_error = "Database connection URL not provided"
            raise ValueError(self._last_error)

        # Close any existing pool before creating a new one (the caller holds the lock).
        await self._close_pool()

        try:  # pragma: no cover - real psycopg pool open; integration-tested
            new_pool = AsyncConnectionPool(
                conninfo=url,
                min_size=self.min_size,
                max_size=self.max_size,
                check=AsyncConnectionPool.check_connection if self.check_connections else None,
                open=False,  # open explicitly below
            )
            self.pool = new_pool
            await new_pool.open()

            # Prove the pool works before handing it out.
            async with new_pool.connection() as conn, conn.cursor() as cursor:
                await cursor.execute("SELECT 1")

            self._is_valid = True
            self._last_error = None
            return new_pool
        except Exception as e:
            self._is_valid = False
            self._last_error = str(e)
            await self._close_pool()
            raise ValueError(f"Connection attempt failed: {obfuscate_password(str(e))}") from e

    async def close(self) -> None:
        """Close the pool if open; swallow shutdown errors.

        Waits for any in-flight open to finish first, so it never clears a
        pool that another task is still opening.
        """
        async with self._connect_lock:
            await self._close_pool()

    async def _close_pool(self) -> None:
        """Close the pool without taking the lock (callers hold it)."""
        if self.pool:
            try:
                await self.pool.close()
            except Exception as e:
                logger.warning("Error closing connection pool: %s", e)
            finally:
                self.pool = None
                self._is_valid = False

    @property
    def is_valid(self) -> bool:
        """Whether the last ``pool_connect`` succeeded and the pool is live."""
        return self._is_valid

    @property
    def last_error(self) -> str | None:
        """The most recent connection error, or ``None``."""
        return self._last_error


class SqlDriver:
    """Execute-query adapter over a raw connection or a :class:`DbConnPool`."""

    @dataclass
    class RowResult:
        """One result row as a ``column -> value`` mapping."""

        cells: dict[str, Any]

    def __init__(self, conn: Any = None, engine_url: str | None = None) -> None:
        """Wrap a connection / pool, or defer to an ``engine_url``.

        Exactly one of ``conn`` (a live connection or :class:`DbConnPool`)
        or ``engine_url`` (a DSN, connected lazily) must be given.
        """
        if conn:
            self.conn = conn
            self.is_pool = isinstance(conn, DbConnPool)
        elif engine_url:
            # Defer connecting — the pool opens on first query (async).
            self.engine_url = engine_url
            self.conn = None
            self.is_pool = False
        else:
            raise ValueError("Either conn or engine_url must be provided")

    def connect(self) -> Any:
        """Return the connection/pool, creating a pool from ``engine_url`` if needed."""
        if self.conn is not None:
            return self.conn
        if getattr(self, "engine_url", None):
            self.conn = DbConnPool(self.engine_url)
            self.is_pool = True
            return self.conn
        raise ValueError("Connection not established. Either conn or engine_url must be provided")

    async def execute_query(
        self,
        query: LiteralString,
        params: list[Any] | None = None,
        *,
        force_readonly: bool = False,
        row_limit: int | None = None,
    ) -> list[RowResult] | None:
        """Run ``query`` and return its rows (or ``None`` for no result set).

        ``force_readonly`` wraps execution in ``BEGIN TRANSACTION READ ONLY``
        so the server rejects any write the statement attempts. On a pool a
        connection is checked out per call. On a connection-level error (see
        :func:`_is_connection_level_error`) the pool is marked invalid so the
        next call rebuilds it, or a direct connection is dropped; SQL,
        validation and pool-timeout errors leave it alone. The exception is
        always re-raised.

        ``row_limit``, when given, bounds the fetch itself: at most
        ``row_limit`` rows are pulled from the cursor via ``fetchmany``
        instead of materializing the entire result set with ``fetchall``.
        ``None`` (the default) preserves the historical full-fetch
        behaviour for callers that rely on it.
        """
        used_pool: Any = None
        try:
            if self.conn is None:
                self.connect()
                if self.conn is None:
                    raise ValueError("Connection not established")

            if self.is_pool:  # pragma: no cover - real pool checkout; integration-tested
                pool = used_pool = await self.conn.pool_connect()
                async with pool.connection() as connection:
                    return await self._execute_with_connection(
                        connection, query, params, force_readonly=force_readonly, row_limit=row_limit
                    )
            return await self._execute_with_connection(  # pragma: no cover - real connection; integration-tested
                self.conn, query, params, force_readonly=force_readonly, row_limit=row_limit
            )
        except Exception as e:
            # A connection-level failure invalidates the pool / drops the conn.
            if self.conn and self.is_pool:
                # Only invalidate the pool that actually failed: if it has been
                # replaced meanwhile, the healthy replacement must be left alone.
                still_current = used_pool is None or self.conn.pool is used_pool
                if still_current and _is_connection_level_error(e):
                    self.conn._is_valid = False
                    self.conn._last_error = str(e)
            elif self.conn and not self.is_pool:
                self.conn = None
            raise

    # C901 rationale: part of the first-party SQL-safety kernel (CLAUDE.md:
    # "sql/driver.py -- pool + execution + credential redaction"). The
    # branching here is the transaction start/commit/rollback state machine
    # plus the obfuscate_password-sanitised error-logging path (see the
    # inline CodeQL note below, verified against
    # tests/unit/test_sql_kernel_driver.py) -- restructuring it risks a
    # dropped rollback or a credential-leak regression for no benefit.
    async def _execute_with_connection(  # pragma: no cover - real psycopg execution; integration-tested  # noqa: C901
        self, connection: Any, query: Any, params: Any, *, force_readonly: bool, row_limit: int | None = None
    ) -> list[RowResult] | None:
        """Execute on a specific connection with read-only + txn handling."""
        transaction_started = False
        try:
            async with connection.cursor(row_factory=dict_row) as cursor:
                if force_readonly:
                    await cursor.execute("BEGIN TRANSACTION READ ONLY")
                    transaction_started = True

                if params:
                    await cursor.execute(query, params)
                else:
                    await cursor.execute(query)

                # For multi-statement input, advance to the last result set.
                while cursor.nextset():
                    pass

                if cursor.description is None:  # no result set (e.g. DDL)
                    if not force_readonly:
                        await cursor.execute("COMMIT")
                    elif transaction_started:
                        await cursor.execute("ROLLBACK")
                        transaction_started = False
                    return None

                rows = await cursor.fetchmany(row_limit) if row_limit is not None else await cursor.fetchall()

                if not force_readonly:
                    await cursor.execute("COMMIT")
                elif transaction_started:
                    await cursor.execute("ROLLBACK")
                    transaction_started = False

                return [SqlDriver.RowResult(cells=dict(row)) for row in rows]
        except Exception as e:
            if transaction_started:
                try:
                    await connection.rollback()
                except Exception as rollback_error:
                    logger.error("Error rolling back transaction: %s", rollback_error)
            # Route both the query text and the exception through
            # obfuscate_password before logging. Some real call sites
            # (e.g. mcpg.redis_fdw.create_redis_user_mapping's ``CREATE
            # USER MAPPING ... OPTIONS (password '...')`` DDL) interpolate
            # a real secret straight into the SQL text; if execution then
            # raises, the query — and potentially the driver's echo of it
            # back in the exception message — must not reach the log in
            # clear text (CodeQL py/clear-text-logging-sensitive-data,
            # alert #5).
            logger.error(
                "Error executing query (%s): %s",
                # codeql[py/clear-text-logging-sensitive-data]: obfuscate_password
                # IS the sanitizer for this taint flow -- CodeQL's default query
                # pack doesn't model first-party functions as sanitizers, so it
                # keeps flagging the pre-sanitization taint even after the fix.
                # Verified redacted (including the SQL-literal-with-embedded-quote
                # edge case) in tests/unit/test_sql_kernel_{obfuscate,driver}.py.
                obfuscate_password(str(query)),
                obfuscate_password(str(e)),
            )
            raise
