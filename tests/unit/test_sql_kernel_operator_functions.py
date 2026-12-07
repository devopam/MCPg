"""Operator-granted functions (``MCPG_ALLOWED_FUNCTIONS``, GH #380).

Security-sensitive: these tests pin that the policy only ever *adds*
schema-qualified user functions, never lets one shadow a built-in or reach
a system schema, and that the default stays deny.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from mcpg.config import ConfigError, load_settings
from mcpg.sql import SafeSqlDriver
from mcpg.sql.allowlist import OperatorFunctionPolicy, operator_functions, set_operator_functions

_DB_URL = "postgresql://user:secret@localhost:5432/app"


@pytest.fixture(autouse=True)
def _reset_policy() -> Iterator[None]:
    set_operator_functions([])
    yield
    set_operator_functions([])


def _validate(sql: str) -> None:
    SafeSqlDriver(sql_driver=MagicMock())._validate(sql)


# --------------------------------------------------------------------------
# Default is deny; the refusal tells the operator how to permit it
# --------------------------------------------------------------------------


def test_user_function_is_refused_by_default_and_error_names_the_setting() -> None:
    with pytest.raises(ValueError, match=re.escape("MCPG_ALLOWED_FUNCTIONS=s.f")):
        _validate("SELECT s.f('A')")


def test_error_for_an_unqualified_function_suggests_a_qualified_entry() -> None:
    with pytest.raises(ValueError, match=r"MCPG_ALLOWED_FUNCTIONS=schema\.my_func"):
        _validate("SELECT my_func('A')")


# --------------------------------------------------------------------------
# Granting
# --------------------------------------------------------------------------


def test_exact_entry_permits_only_that_function() -> None:
    set_operator_functions(["s.f"])
    _validate("SELECT s.f('A')")
    with pytest.raises(ValueError, match=re.escape("s.g is not allowed")):
        _validate("SELECT s.g('A')")


def test_schema_wildcard_permits_every_function_in_that_schema() -> None:
    set_operator_functions(["s.*"])
    _validate("SELECT s.f('A'), s.g(1)")
    with pytest.raises(ValueError, match=re.escape("t.f is not allowed")):
        _validate("SELECT t.f('A')")


def test_granted_function_works_inside_a_where_clause() -> None:
    set_operator_functions(["episteme_api_internal.term_norm"])
    _validate("select count(*) from episteme.mesh_term where term_norm <> episteme_api_internal.term_norm(term)")


def test_calls_are_matched_case_insensitively() -> None:
    set_operator_functions(["s.f"])
    _validate("SELECT S.F('A')")


# --------------------------------------------------------------------------
# What a grant must NOT do
# --------------------------------------------------------------------------


def test_qualified_grant_does_not_permit_the_unqualified_name() -> None:
    set_operator_functions(["s.f"])
    with pytest.raises(ValueError, match="f is not allowed"):
        _validate("SELECT f('A')")


def test_a_grant_cannot_reach_a_builtin_dangerous_function() -> None:
    set_operator_functions(["s.*"])
    for sql in ("SELECT pg_read_file('/etc/passwd')", "SELECT pg_catalog.pg_read_file('/etc/passwd')"):
        with pytest.raises(ValueError, match="pg_read_file is not allowed"):
            _validate(sql)


def test_three_part_names_are_never_granted() -> None:
    set_operator_functions(["s.f", "s.*"])
    with pytest.raises(ValueError, match="is not allowed"):
        _validate("SELECT otherdb.s.f('A')")


@pytest.mark.parametrize("schema", ["pg_catalog", "pg_temp", "pg_toast", "information_schema"])
def test_policy_refuses_system_schemas_even_if_handed_one_directly(schema: str) -> None:
    # Config validation rejects these, but the policy must be safe on its own.
    policy = OperatorFunctionPolicy(exact=frozenset({f"{schema}.f"}), schemas=frozenset({schema}))
    assert policy.permits([schema, "f"]) is False


def test_set_replaces_the_previous_policy() -> None:
    set_operator_functions(["s.f"])
    set_operator_functions(["t.g"])
    assert operator_functions().exact == frozenset({"t.g"})
    with pytest.raises(ValueError, match=re.escape("s.f is not allowed")):
        _validate("SELECT s.f('A')")


def test_quoted_look_alikes_do_not_match_a_grant() -> None:
    # Review finding: the validator used to lower-case and join the parsed name,
    # so case-sensitive "S"."F" and the single dotted name "s.f" matched s.f.
    set_operator_functions(["s.f"])
    _validate("SELECT s.f('A')")  # the real routine still works
    for sql in ("""SELECT "S"."F"('A')""", """SELECT "s.f"('A')""", """SELECT s."F"('A')"""):
        with pytest.raises(ValueError, match="is not allowed"):
            _validate(sql)


@pytest.mark.parametrize(
    "call",
    [
        "public.dblink('host=x', 'select 1')",
        "public.dblink_exec('host=x', 'delete from t')",
        "public.pg_read_file('/etc/passwd')",
        "public.lo_import('/etc/passwd')",
        "public.set_config('log_statement', 'all', false)",
        "public.nextval('seq')",
    ],
)
def test_a_wildcard_grant_cannot_reach_never_grantable_functions(call: str) -> None:
    # Review finding: public.* must not reopen dblink & co. when an extension
    # installs them in that schema.
    set_operator_functions(["public.*"])
    with pytest.raises(ValueError, match="cannot be granted"):
        _validate(f"SELECT {call}")


def test_a_wildcard_grant_still_allows_ordinary_user_functions() -> None:
    set_operator_functions(["public.*"])
    _validate("SELECT public.term_norm('A')")


def test_error_advice_only_suggests_grants_that_can_work() -> None:
    with pytest.raises(ValueError, match=re.escape("MCPG_ALLOWED_FUNCTIONS=s.f")):
        _validate("SELECT s.f(1)")
    with pytest.raises(ValueError, match=re.escape("MCPG_ALLOWED_FUNCTIONS=schema.my_func")):
        _validate("SELECT my_func(1)")
    for sql in (
        "SELECT pg_catalog.pg_read_file('/x')",  # system function
        "SELECT otherdb.s.f(1)",  # three parts
        "SELECT public.dblink('a', 'b')",  # never grantable
        'SELECT "S"."F"(1)',  # case-sensitive name
    ):
        with pytest.raises(ValueError, match="cannot be granted") as excinfo:
            _validate(sql)
        assert "MCPG_ALLOWED_FUNCTIONS=" not in str(excinfo.value)


def test_a_granted_function_still_cannot_smuggle_a_write() -> None:
    set_operator_functions(["s.*"])
    with pytest.raises(ValueError, match="read-only statements are allowed"):
        _validate("INSERT INTO t VALUES (s.f(1))")


# --------------------------------------------------------------------------
# Config parsing
# --------------------------------------------------------------------------


def test_setting_defaults_to_empty() -> None:
    assert load_settings({"MCPG_DATABASE_URL": _DB_URL}).allowed_functions == ()


def test_setting_is_parsed_lowercased_and_deduplicated() -> None:
    settings = load_settings({"MCPG_DATABASE_URL": _DB_URL, "MCPG_ALLOWED_FUNCTIONS": " S.F , s.*,s.f, ,Other.G"})
    assert settings.allowed_functions == ("s.f", "s.*", "other.g")


@pytest.mark.parametrize(
    "raw",
    [
        "term_norm",  # unqualified
        "a.b.c",  # three parts
        "s.f()",  # not an identifier
        "pg_catalog.pg_read_file",
        "pg_temp.f",
        "pg_catalog.*",
        "information_schema.*",
        " , ",  # blank
        "*",
        "s.",
        ".f",
        "s.dblink_exec",  # never grantable in any schema
        "s.pg_read_file",
        "s.lo_import",
        "s.set_config",
        "s.nextval",
    ],
)
def test_setting_rejects_unsafe_or_malformed_entries(raw: str) -> None:
    with pytest.raises(ConfigError, match="MCPG_ALLOWED_FUNCTIONS"):
        load_settings({"MCPG_DATABASE_URL": _DB_URL, "MCPG_ALLOWED_FUNCTIONS": raw})


def test_settings_repr_shows_the_granted_functions() -> None:
    settings = load_settings({"MCPG_DATABASE_URL": _DB_URL, "MCPG_ALLOWED_FUNCTIONS": "s.f"})
    assert "allowed_functions=('s.f',)" in repr(settings)


def test_create_server_applies_the_configured_functions() -> None:
    from mcpg.server import create_server

    settings = load_settings({"MCPG_DATABASE_URL": _DB_URL, "MCPG_ALLOWED_FUNCTIONS": "s.f"})
    create_server(settings)
    assert operator_functions().exact == frozenset({"s.f"})

    # A later server built without the setting resets the policy to deny.
    create_server(load_settings({"MCPG_DATABASE_URL": _DB_URL}))
    assert operator_functions() == OperatorFunctionPolicy()
