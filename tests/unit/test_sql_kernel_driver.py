"""Driver / pool tests for the first-party SQL kernel.

Ported from the vendored ``tests/vendor/sql/test_sql_driver.py``, now
exercising :class:`mcpg.sql.SqlDriver` / :class:`mcpg.sql.DbConnPool`.
"""

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import ClassVar
from unittest.mock import AsyncMock, MagicMock, call, patch

import psycopg
import pytest
from psycopg import errors as pg_errors
from psycopg_pool import PoolClosed, PoolTimeout

from mcpg.sql import DbConnPool, SqlDriver


class AsyncContextManagerMock(AsyncMock):
    """A better mock for async context managers."""

    async def __aenter__(self):
        return self.aenter

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        pass


@pytest.fixture
def mock_connection():
    """Create a mock for the database connection."""
    connection = MagicMock()
    cursor = AsyncContextManagerMock()
    cursor.aenter = cursor

    cursor_cm = AsyncContextManagerMock()
    cursor_cm.aenter = cursor
    connection.cursor.return_value = cursor_cm

    cursor.description = ["column1", "column2"]
    cursor.fetchall.return_value = [
        {"id": 1, "name": "test1"},
        {"id": 2, "name": "test2"},
    ]
    return connection, cursor


@pytest.fixture
def mock_db_pool():
    """Create a mock for DbConnPool with a mock connection."""
    pool = MagicMock()

    connection = AsyncContextManagerMock()
    connection.aenter = connection

    cursor = AsyncContextManagerMock()
    cursor.aenter = cursor

    cursor_cm = AsyncContextManagerMock()
    cursor_cm.aenter = cursor
    connection.cursor.return_value = cursor_cm

    cursor.description = ["column1", "column2"]
    cursor.fetchall.return_value = [
        {"id": 1, "name": "test1"},
        {"id": 2, "name": "test2"},
    ]

    conn_cm = AsyncContextManagerMock()
    conn_cm.aenter = connection
    pool.connection.return_value = conn_cm

    db_pool = MagicMock(spec=DbConnPool)
    db_pool.pool_connect.return_value = pool
    db_pool._is_valid = True
    return db_pool, connection, cursor


async def _txn_mock_impl(cursor):
    async def mock_impl(connection, query, params, force_readonly):
        await cursor.execute("BEGIN TRANSACTION READ ONLY" if force_readonly else "BEGIN TRANSACTION")
        if params:
            await cursor.execute(query, params)
        else:
            await cursor.execute(query)
        rows = await cursor.fetchall()
        if force_readonly:
            await cursor.execute("ROLLBACK")
        else:
            await cursor.execute("COMMIT")
        return [SqlDriver.RowResult(cells=dict(row)) for row in rows]

    return mock_impl


@pytest.mark.asyncio
async def test_execute_query_readonly_transaction(mock_connection):
    connection, cursor = mock_connection
    driver = SqlDriver(conn=connection)
    driver._execute_with_connection = await _txn_mock_impl(cursor)  # type: ignore[method-assign]

    result = await driver._execute_with_connection(connection, "SELECT * FROM test", None, force_readonly=True)

    assert cursor.execute.call_count >= 3
    assert call("BEGIN TRANSACTION READ ONLY") in cursor.execute.call_args_list
    assert call("ROLLBACK") in cursor.execute.call_args_list
    assert result is not None
    assert len(result) == 2
    assert result[0].cells["id"] == 1
    assert result[1].cells["name"] == "test2"


@pytest.mark.asyncio
async def test_execute_query_writeable_transaction(mock_connection):
    connection, cursor = mock_connection
    driver = SqlDriver(conn=connection)
    driver._execute_with_connection = await _txn_mock_impl(cursor)  # type: ignore[method-assign]

    result = await driver._execute_with_connection(
        connection, "UPDATE test SET name = 'updated'", None, force_readonly=False
    )

    assert call("COMMIT") in cursor.execute.call_args_list
    assert result is not None


@pytest.mark.asyncio
async def test_execute_query_error_handling(mock_connection):
    connection, cursor = mock_connection
    cursor.execute.side_effect = [None, Exception("Query execution failed")]
    driver = SqlDriver(conn=connection)

    async def mock_execute_error(connection, query, params, force_readonly):
        raise Exception("Query execution failed")

    driver._execute_with_connection = mock_execute_error  # type: ignore[method-assign]

    with pytest.raises(Exception) as excinfo:
        await driver._execute_with_connection(connection, "SELECT * FROM nonexistent", None, force_readonly=True)
    assert "Query execution failed" in str(excinfo.value)


@pytest.mark.asyncio
async def test_execute_query_no_results(mock_connection):
    connection, cursor = mock_connection
    cursor.description = None
    driver = SqlDriver(conn=connection)

    async def mock_impl(connection, query, params, force_readonly):
        await cursor.execute("BEGIN TRANSACTION READ ONLY" if force_readonly else "BEGIN TRANSACTION")
        if params:
            await cursor.execute(query, params)
        else:
            await cursor.execute(query)
        if force_readonly:
            await cursor.execute("ROLLBACK")
        else:
            await cursor.execute("COMMIT")
        return None

    driver._execute_with_connection = mock_impl  # type: ignore[method-assign]

    result = await driver._execute_with_connection(connection, "DELETE FROM test", None, force_readonly=False)
    assert result is None
    assert call("COMMIT") in cursor.execute.call_args_list


@pytest.mark.asyncio
async def test_execute_query_with_params(mock_connection):
    connection, cursor = mock_connection
    driver = SqlDriver(conn=connection)
    driver._execute_with_connection = await _txn_mock_impl(cursor)  # type: ignore[method-assign]

    await driver._execute_with_connection(connection, "SELECT * FROM test WHERE id = %s", [1], force_readonly=True)
    assert call("SELECT * FROM test WHERE id = %s", [1]) in cursor.execute.call_args_list


@pytest.mark.asyncio
async def test_execute_query_from_pool(mock_db_pool):
    db_pool, _connection, _cursor = mock_db_pool

    async def mock_pool_execute(*args, **kwargs):
        return [
            SqlDriver.RowResult(cells={"id": 1, "name": "test1"}),
            SqlDriver.RowResult(cells={"id": 2, "name": "test2"}),
        ]

    driver = SqlDriver(conn=db_pool)
    driver.execute_query = mock_pool_execute  # type: ignore[method-assign]

    result = await driver.execute_query("SELECT * FROM test")
    assert result is not None
    assert len(result) == 2
    assert result[0].cells["id"] == 1
    assert result[1].cells["name"] == "test2"


@pytest.mark.asyncio
async def test_connection_error_marks_pool_invalid(mock_db_pool):
    db_pool, _connection, _cursor = mock_db_pool
    db_pool.pool_connect.side_effect = psycopg.OperationalError("Connection failed")
    driver = SqlDriver(conn=db_pool)

    with pytest.raises(psycopg.OperationalError):
        await driver.execute_query("SELECT * FROM test")

    assert db_pool._is_valid is False
    assert isinstance(db_pool._last_error, str)


@pytest.mark.asyncio
async def test_execute_query_error_log_redacts_sql_literal_secret(caplog):
    """Regression test for CodeQL alert #5 (py/clear-text-logging-sensitive-data).

    ``_execute_with_connection``'s error-path ``logger.error`` call must
    never leak a literal secret embedded in SQL-syntax password clauses.
    The real traced call chain: ``mcpg.redis_fdw.create_redis_user_mapping``
    resolves a real value from the configured secrets backend
    (``mcpg.secrets.build_secrets_provider`` / ``SecretsProvider.get``) and
    interpolates it into a ``CREATE USER MAPPING ... OPTIONS (password
    '...')`` statement (no ``=`` sign — the DSN-style
    ``obfuscate_password`` patterns wouldn't have caught this before the
    fix). If that ``execute_query`` call ever raises, the query text must
    reach the log redacted, not verbatim.

    This test exercises the real ``_execute_with_connection`` (not a
    monkey-patched stand-in like the other tests in this file), so it
    needs its own async-context-manager mock for ``connection.cursor()``:
    the shared ``mock_connection`` fixture's ``AsyncContextManagerMock``
    subclass overrides ``__aenter__``/``__aexit__`` as plain methods, but
    on current Python/``unittest.mock`` that override is not honored by
    the ``async with`` protocol on an ``AsyncMock`` instance -- it silently
    falls back to an auto-generated ``__aenter__`` whose return value is
    an unrelated mock, disconnected from any ``side_effect`` configured on
    the fixture's cursor. That previously sent this test into a genuine
    infinite loop (``while cursor.nextset(): pass`` looping forever on an
    always-truthy, never-awaited coroutine returned by the auto mock's
    ``nextset()``) instead of raising. Configuring ``__aenter__`` /
    ``__aexit__`` as explicit ``AsyncMock`` attributes (the currently
    correct idiom) avoids that trap.

    Also attaches ``caplog.handler`` directly to the ``mcpg.sql.driver``
    logger rather than relying on ``caplog.at_level`` + root-logger
    propagation: at least one other test in this suite (observed:
    ``tests/unit/test_obs_logging.py``'s ``setup_logging``/
    ``configure_log_format`` coverage) mutates the ancestor ``mcpg``
    logger's ``propagate``/handlers as global ``logging`` module state
    and doesn't always restore it, which silently breaks
    ``caplog``-via-propagation for any ``mcpg.*`` logger in tests that
    happen to run afterward in the same session (this test passed in
    isolation but failed — ``caplog.text`` empty despite the redacted
    line genuinely being emitted, visible in "Captured stderr call" —
    when run as part of the full suite). Attaching the handler directly
    makes this test's assertions independent of that ordering.
    """
    secret = "sup3r-sekret-token-xyz"
    query = f"CREATE USER MAPPING IF NOT EXISTS FOR PUBLIC SERVER \"redis_primary\" OPTIONS (password '{secret}')"

    cursor = AsyncMock()
    cursor.execute.side_effect = Exception("boom")

    cursor_cm = MagicMock()
    cursor_cm.__aenter__ = AsyncMock(return_value=cursor)
    cursor_cm.__aexit__ = AsyncMock(return_value=False)

    connection = MagicMock()
    connection.cursor = MagicMock(return_value=cursor_cm)

    driver = SqlDriver(conn=connection)

    driver_logger = logging.getLogger("mcpg.sql.driver")
    driver_logger.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.ERROR, logger="mcpg.sql.driver"), pytest.raises(Exception, match="boom"):
            await driver._execute_with_connection(connection, query, None, force_readonly=False)
    finally:
        driver_logger.removeHandler(caplog.handler)

    assert secret not in caplog.text
    assert "****" in caplog.text


@pytest.mark.asyncio
async def test_engine_url_connection():
    db_pool = MagicMock(spec=DbConnPool)
    with patch("mcpg.sql.driver.DbConnPool", return_value=db_pool):
        driver = SqlDriver(engine_url="postgresql://user:pass@localhost/db")
        driver.connect()
        assert driver.is_pool is True
        assert driver.conn is not None


# --------------------------------------------------------------------------
# GH #377: ordinary SQL errors must not invalidate (and so rebuild) the pool,
# and concurrent pool_connect() calls must not close each other's pools.
# --------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        pg_errors.UndefinedColumn('column "source" does not exist'),
        pg_errors.QueryCanceled("canceling statement due to statement timeout"),
        pg_errors.SyntaxError("syntax error"),
        PoolTimeout("couldn't get a connection after 30.00 sec"),
        ValueError("Error validating query: Function f is not allowed"),
    ],
    ids=lambda e: type(e).__name__,
)
async def test_non_connection_errors_keep_the_pool_valid(mock_db_pool, error):
    db_pool, _connection, _cursor = mock_db_pool
    db_pool.pool_connect.side_effect = error
    driver = SqlDriver(conn=db_pool)

    with pytest.raises(type(error)):
        await driver.execute_query("SELECT 1")

    assert db_pool._is_valid is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        psycopg.OperationalError("consuming input failed: server closed the connection unexpectedly"),
        psycopg.InterfaceError("the connection is closed"),
        PoolClosed("the pool 'pool-4' is closed"),
    ],
    ids=lambda e: type(e).__name__,
)
async def test_connection_level_errors_still_invalidate_the_pool(mock_db_pool, error):
    db_pool, _connection, _cursor = mock_db_pool
    db_pool.pool_connect.side_effect = error
    driver = SqlDriver(conn=db_pool)

    with pytest.raises(type(error)):
        await driver.execute_query("SELECT 1")

    assert db_pool._is_valid is False


class _FakeCursor:
    description = None  # no result set: execute_query returns None

    def __init__(self, execute_error: BaseException | None) -> None:
        self._execute_error = execute_error

    async def execute(self, query, *_args, **_kwargs):
        if self._execute_error is not None and str(query).upper().startswith("SELECT 1 /*BOOM*/"):
            raise self._execute_error
        return None

    def nextset(self):
        return False


class _FakeConn:
    def __init__(self, execute_error: BaseException | None) -> None:
        self._execute_error = execute_error

    @asynccontextmanager
    async def cursor(self, **_kwargs):
        yield _FakeCursor(self._execute_error)


class _FakePool:
    """Stands in for AsyncConnectionPool: refuses connections once closed."""

    instances: ClassVar[list["_FakePool"]] = []
    open_error: ClassVar[BaseException | None] = None
    execute_error: ClassVar[BaseException | None] = None
    check_connection = staticmethod(lambda _conn: None)

    def __init__(self, **_kwargs):
        self.closed = False
        type(self).instances.append(self)

    async def open(self):
        await asyncio.sleep(0.01)  # let other callers interleave
        if type(self).open_error is not None:
            raise type(self).open_error

    async def close(self):
        self.closed = True

    @asynccontextmanager
    async def connection(self):
        if self.closed:
            raise PoolClosed("the pool is closed")
        yield _FakeConn(type(self).execute_error)


@pytest.fixture
def fake_pool_class():
    _FakePool.instances = []
    _FakePool.open_error = None
    _FakePool.execute_error = None
    with patch("mcpg.sql.driver.AsyncConnectionPool", _FakePool):
        yield _FakePool
    _FakePool.open_error = None
    _FakePool.execute_error = None


@pytest.mark.asyncio
async def test_concurrent_pool_connect_builds_one_pool_and_closes_none(fake_pool_class):
    pool = DbConnPool("postgresql://u:p@localhost/db")

    results = await asyncio.gather(*(pool.pool_connect() for _ in range(5)), return_exceptions=True)

    assert [r for r in results if isinstance(r, BaseException)] == []
    assert len(_FakePool.instances) == 1
    assert _FakePool.instances[0].closed is False
    assert all(r is _FakePool.instances[0] for r in results)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "stays_valid"),
    [
        (pg_errors.UndefinedColumn('column "source" does not exist'), True),
        (pg_errors.QueryCanceled("canceling statement due to statement timeout"), True),
        (psycopg.OperationalError("consuming input failed: server closed the connection unexpectedly"), False),
    ],
    ids=["undefined_column", "query_canceled", "server_closed"],
)
async def test_errors_raised_while_executing_follow_the_same_rule(fake_pool_class, error, stays_valid):
    fake_pool_class.execute_error = error
    pool = DbConnPool("postgresql://u:p@localhost/db")
    driver = SqlDriver(conn=pool)

    with pytest.raises(type(error)):
        await driver.execute_query("SELECT 1 /*BOOM*/")

    assert pool.is_valid is stays_valid


@pytest.mark.asyncio
async def test_a_failure_on_a_replaced_pool_does_not_invalidate_its_replacement(fake_pool_class):
    fake_pool_class.execute_error = psycopg.OperationalError("server closed the connection unexpectedly")
    pool = DbConnPool("postgresql://u:p@localhost/db")
    old = await pool.pool_connect()
    driver = SqlDriver(conn=pool)

    async def replace_pool_then_fail(*_args, **_kwargs):
        # While the query runs on the old pool, another call rebuilds the pool.
        pool._is_valid = False
        await pool.pool_connect()
        raise psycopg.OperationalError("server closed the connection unexpectedly")

    with (
        patch.object(driver, "_execute_with_connection", side_effect=replace_pool_then_fail),
        pytest.raises(psycopg.OperationalError),
    ):
        await driver.execute_query("SELECT 1")

    assert pool.pool is not old
    assert pool.is_valid is True


@pytest.mark.asyncio
async def test_waiters_share_one_failed_open_instead_of_each_retrying(fake_pool_class):
    fake_pool_class.open_error = OSError("connection refused")
    pool = DbConnPool("postgresql://u:p@localhost/db")

    results = await asyncio.gather(*(pool.pool_connect() for _ in range(5)), return_exceptions=True)

    assert all(isinstance(r, ValueError) and "Connection attempt failed" in str(r) for r in results)
    assert len(fake_pool_class.instances) == 1


@pytest.mark.asyncio
async def test_a_later_call_retries_after_a_failed_open(fake_pool_class):
    fake_pool_class.open_error = OSError("connection refused")
    pool = DbConnPool("postgresql://u:p@localhost/db")
    with pytest.raises(ValueError, match="Connection attempt failed"):
        await pool.pool_connect()

    fake_pool_class.open_error = None  # the database came back
    assert await pool.pool_connect() is fake_pool_class.instances[-1]
    assert pool.is_valid is True


@pytest.mark.asyncio
async def test_close_waits_for_an_in_flight_open(fake_pool_class):
    pool = DbConnPool("postgresql://u:p@localhost/db")

    opening = asyncio.create_task(pool.pool_connect())
    await asyncio.sleep(0)  # let the open start and take the lock
    await pool.close()
    opened = await opening

    assert opened is fake_pool_class.instances[0]
    assert fake_pool_class.instances[0].closed is True
    assert pool.pool is None


@pytest.mark.asyncio
async def test_a_cancelled_open_does_not_leave_the_previous_failure_for_later_callers(fake_pool_class):
    fake_pool_class.open_error = OSError("connection refused")
    pool = DbConnPool("postgresql://u:p@localhost/db")
    with pytest.raises(ValueError, match="Connection attempt failed"):
        await pool.pool_connect()

    # The database is back, but the next attempt is cancelled mid-open.
    fake_pool_class.open_error = None
    cancelled = asyncio.create_task(pool.pool_connect())
    await asyncio.sleep(0)
    queued = asyncio.create_task(pool.pool_connect())  # queued behind the cancelled attempt
    await asyncio.sleep(0)
    cancelled.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cancelled

    # The queued caller retries on its own instead of inheriting the old error.
    assert await queued is fake_pool_class.instances[-1]
    assert pool.is_valid is True
