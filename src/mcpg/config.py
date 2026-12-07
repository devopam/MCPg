"""Env-driven, typed configuration for the MCPg server.

Settings are loaded from environment variables prefixed with ``MCPG_``.
``load_settings`` accepts an explicit mapping so it can be tested without
mutating the process environment.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from os import environ
from pathlib import Path
from urllib.parse import urlparse

from mcpg.errors import MCPgError
from mcpg.identifiers import IdentifierError, ensure_identifier
from mcpg.nl2sql import AUTO_PICK_ORDER, VENDOR_ENV_VAR_HINT, VENDOR_KEY_ENV_VARS
from mcpg.secrets import SecretsError, build_secrets_provider
from mcpg.sql import obfuscate_password

# Secondary-database ids are inlined into tool descriptions and used as dict
# keys; we pin them to a conservative, lowercase, simple-identifier shape so
# they're unambiguous as a ``database`` argument value. ``primary`` is the
# reserved implicit id of ``MCPG_DATABASE_URL``.
_SECONDARY_DB_NAME = re.compile(r"\A[a-z0-9_]+\Z")

_LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})
_TRUE_VALUES = frozenset({"true", "1", "yes", "on"})
_FALSE_VALUES = frozenset({"false", "0", "no", "off"})


class ConfigError(MCPgError):
    """Raised when the environment configuration is missing or invalid."""


class AccessMode(StrEnum):
    """How much the server is allowed to do to the database."""

    READ_ONLY = "read-only"
    RESTRICTED = "restricted"
    UNRESTRICTED = "unrestricted"


class Transport(StrEnum):
    """MCP transport the server listens on."""

    STDIO = "stdio"
    STREAMABLE_HTTP = "streamable-http"
    SSE = "sse"


@dataclass(frozen=True, slots=True)
class Settings:
    """Validated, immutable server configuration."""

    database_url: str
    access_mode: AccessMode = AccessMode.READ_ONLY
    transport: Transport = Transport.STDIO
    http_host: str = "127.0.0.1"
    http_port: int = 8000
    log_level: str = "INFO"
    log_format: str = "text"
    allow_ddl: bool = False
    allow_shell: bool = False
    allow_listen: bool = False
    allow_timescaledb_admin: bool = False
    allow_alter_system: bool = False
    alter_system_allowlist: tuple[str, ...] = ()
    alter_system_denylist: tuple[str, ...] = ()
    elicit_confirm_writes: bool = False
    shell_timeout_sec: int = 60
    shell_max_output_bytes: int = 64 * 1024 * 1024
    # Subprocess hardening for the shell-gated PG binaries. All opt-in.
    # ``subprocess_bin_allowlist`` is a tuple of absolute directories the
    # resolved pg_dump / pg_restore / psql binary must live under (empty
    # = trust PATH). ``subprocess_cpu_seconds`` / ``subprocess_memory_mb``
    # apply RLIMIT_CPU / RLIMIT_AS to each child on POSIX (None = inherit).
    subprocess_bin_allowlist: tuple[str, ...] = ()
    subprocess_cpu_seconds: int | None = None
    subprocess_memory_mb: int | None = None
    listen_queue_max: int = 1000
    audit_persist: bool = False
    # mcpg_audit.events partitioning retrofit knobs (PR-4) — only
    # consumed by :func:`mcpg.audit_trail.migrate_audit_events_to_partitioned`.
    # Retention is intentionally unset by default: the HMAC chain
    # anchors on the oldest event, so dropping old chunks would break
    # verify_audit_chain. Operators who want chunked retention must
    # disable integrity first.
    audit_events_backend: str | None = None
    audit_events_retention_days: int | None = None
    audit_events_chunk_interval: str = "1 day"
    audit_events_compress_after: str = "7 days"
    audit_events_rls: bool = True
    audit_events_reader_role: str | None = None
    # mcpg_rag.* partitioning retrofit knobs (PR-5) — consumed by
    # :func:`mcpg.rag_telemetry.migrate_rag_telemetry_to_partitioned`.
    # Retention defaults to 90 days (no HMAC chain to anchor here,
    # unlike audit_events).
    rag_telemetry_backend: str | None = None
    rag_telemetry_retention_days: int = 90
    rag_telemetry_chunk_interval: str = "1 day"
    rag_telemetry_compress_after: str = "7 days"
    rag_telemetry_rls: bool = True
    rag_telemetry_reader_role: str | None = None
    pool_min_size: int = 1
    pool_max_size: int = 5
    # HTTP-transport bearer token. When set and the active transport is
    # streamable-http or sse, every request must carry
    # ``Authorization: Bearer <token>``; missing/wrong token returns 401.
    # When unset, the HTTP transport runs without auth (current
    # behaviour). stdio is never gated.
    http_auth_token: str | None = None
    # When True, explicitly opts out of the fail-closed startup check in
    # ``build_http_app`` that otherwise raises ``ConfigError`` when the
    # HTTP transport would start with neither ``http_auth_token`` nor
    # ``auth_mode == "oidc"`` configured. Setting this is a deliberate,
    # loudly-logged choice — not the default.
    http_allow_unauthenticated: bool = False
    # HTTP transport authentication mode. ``static`` (the default) does
    # constant-time comparison against ``http_auth_token``. ``oidc``
    # validates the bearer JWT against the configured OIDC provider's
    # JWKS — see ``mcpg.oidc`` for the verification flow.
    auth_mode: str = "static"
    oidc_issuer: str | None = None
    oidc_audience: str | None = None
    oidc_jwks_url: str | None = None
    # When set, the named claim's value becomes the per-request PG role
    # (composes with the Phase-1.4 tenancy driver). Typical claims:
    # ``pg_role``, ``preferred_username``.
    oidc_role_claim: str | None = None
    # Multi-tenancy via PG roles. ``default_role`` is applied to every
    # query when set. HTTP requests can override per-request by sending
    # ``X-MCPG-Role: <role>``; when ``allowed_roles`` is set the header
    # value must appear in it (otherwise a 403 is returned). Role names
    # must be addressable identifiers (non-empty, no NUL, <= 63 bytes);
    # delimited names (hyphens, spaces, mixed case) are quoted safely.
    default_role: str | None = None
    allowed_roles: tuple[str, ...] = ()
    # Read-replica routing. When ``replica_urls`` is non-empty, every
    # ``force_readonly=True`` query is round-robin-routed to a
    # healthy replica; writes always go to the primary. On replica
    # failure the call falls back to the primary once and the
    # replica is degraded for 30s.
    replica_urls: tuple[str, ...] = ()
    # Multi-database selector (roadmap 13.1). Additional named, READ-ONLY
    # secondary databases this one server can serve. Configured via
    # ``MCPG_SECONDARY_DATABASE_URLS`` as ``name=dsn`` entries (comma- or
    # newline-separated). Each name is a simple identifier (``[a-z0-9_]+``),
    # unique, and not the reserved ``primary`` id (which is the implicit id
    # of ``MCPG_DATABASE_URL``). Stored as an ordered tuple of (name, dsn)
    # pairs so ``Settings`` stays frozen/hashable. Read-capable tools accept
    # an optional ``database`` param to target one of these; writes / DDL /
    # shell / listen / migrate always target the primary. Read-only is
    # Postgres-enforced (see :mod:`mcpg.multidb`).
    secondary_database_urls: tuple[tuple[str, str], ...] = ()
    # NL→SQL helper.
    # ``nl2sql_provider`` is the DEFAULT provider used when the
    # ``translate_nl_to_sql`` tool is called without an explicit ``provider``
    # argument. ``nl2sql_api_keys`` is the full set of (provider, key) pairs
    # MCPg discovered at startup — every configured provider is callable
    # via the tool's ``provider=`` argument, not just the default. Operators
    # set ``ANTHROPIC_API_KEY`` / ``OPENAI_API_KEY`` / ``GEMINI_API_KEY`` (or
    # ``GOOGLE_API_KEY``) in the env and MCPg makes each one available; when
    # ``MCPG_NL2SQL_PROVIDER`` is unset, MCPg picks a default in preference
    # order anthropic → openai → gemini. ``MCPG_NL2SQL_API_KEY``, when set,
    # supplies the key for the configured default provider (and requires
    # ``MCPG_NL2SQL_PROVIDER`` to be set so MCPg knows which provider to
    # assign it to). ``nl2sql_model`` / ``nl2sql_base_url`` apply only when
    # the call uses the default provider; an explicit ``provider=`` override
    # falls back to that provider's default model.
    nl2sql_provider: str | None = None
    nl2sql_api_keys: tuple[tuple[str, str], ...] = ()
    nl2sql_model: str | None = None
    nl2sql_base_url: str | None = None
    # Operator-declared OpenAI-compatible providers — the pluggable
    # path: a brand-new vendor (or a local Ollama/vLLM/LM Studio) needs
    # env configuration only, never a code change. Declared via
    # ``MCPG_NL2SQL_CUSTOM_PROVIDERS`` as comma/newline-separated
    # ``name=base_url|model`` entries; the API key is discovered from
    # ``<NAME>_API_KEY`` (uppercased) and may be absent for keyless
    # local endpoints. Stored as (name, base_url, model) triples.
    nl2sql_custom_providers: tuple[tuple[str, str, str], ...] = ()
    nl2sql_max_tokens: int = 2048
    # NL→SQL audit persistence — when on, every translate_nl_to_sql
    # call records one row in ``mcpg_audit.nl2sql_events``. The table
    # is auto-provisioned on first use against the best available
    # partitioning backend (timescaledb > pg_partman > native) with
    # compression, retention, and RLS pre-configured. See
    # :mod:`mcpg.audit_nl2sql` for the full lifecycle.
    nl2sql_audit_persist: bool = False
    nl2sql_audit_backend: str | None = None
    nl2sql_audit_retention_days: int = 90
    nl2sql_audit_chunk_interval: str = "1 day"
    nl2sql_audit_compress_after: str = "7 days"
    nl2sql_audit_rls: bool = True
    nl2sql_audit_reader_role: str | None = None
    rate_limit_enabled: bool = True
    rate_limit_max_requests: int = 60
    rate_limit_window_seconds: int = 60
    rate_limit_heavy_max: int = 5
    rate_limit_heavy_window: int = 60
    # When True, MCPg accepts a database / replica URL whose sslmode is
    # disable / allow / prefer even for non-loopback hosts. Off by default
    # so a misconfigured production deployment fails closed at startup.
    allow_insecure_tls: bool = False
    statement_timeout_ms: int = 30000
    lock_timeout_ms: int = 5000
    slow_call_threshold_ms: int = 1000
    # Analytical-query path (`run_analytical_query`): a read-only SELECT that
    # runs on a DEDICATED connection outside the main pool, so a long query can
    # never starve the fast-path tools. `analytical_timeout_ms` is the default
    # budget when the caller omits one; a per-call `timeout_ms` is clamped to
    # `analytical_max_timeout_ms`. `analytical_max_concurrency` caps how many
    # may run at once (dedicated connections open simultaneously).
    # `enable_analytical_queries` gates the tool (a long read is a DoS lever on
    # an anonymous read-only deployment; set false to withdraw it).
    enable_analytical_queries: bool = True
    analytical_timeout_ms: int = 120000
    analytical_max_timeout_ms: int = 600000
    analytical_max_concurrency: int = 2
    # OpenTelemetry tracing — one span per `call_tool` invocation,
    # behind the ``mcpg[otel]`` extra. Disabled by default so the
    # baseline runtime has no OTel cost. ``otel_service_name`` only
    # takes effect when ``OTEL_RESOURCE_ATTRIBUTES`` doesn't already
    # supply a ``service.name``; every other setting (endpoint,
    # headers, sampler) comes from the standard ``OTEL_*`` env vars.
    otel_enabled: bool = False
    otel_service_name: str = "mcpg"
    # On-disk migration-script roots the `list_pending_migrations`
    # tool is allowed to read. Empty (default) = the tool refuses
    # every path; operators opt in by setting
    # ``MCPG_MIGRATION_SCRIPTS_ROOTS`` to an os-pathsep-separated list
    # of absolute directories (``:`` on POSIX, ``;`` on Windows). A
    # requested ``scripts_dir`` is resolved (symlinks dereferenced)
    # and must live under one of these.
    migration_scripts_roots: tuple[str, ...] = ()
    cache_enabled: bool = True
    cache_ttl_seconds: int = 300
    cache_maxsize: int = 1024
    redis_url: str | None = None
    enable_heavy_diagnostics: bool = True
    # Session-intent handshake (roadmap 8.8). Comma-separated list of
    # intent presets (``lookup`` / ``migration`` / ``vector_rag`` /
    # ``monitor`` / ``admin``) or raw bucket ids from :mod:`mcpg.about`.
    # Empty (default) = no filter (every registered tool stays on the
    # wire). When set, MCPg removes tools whose bucket isn't in the
    # resolved allow-set BEFORE the first ``tools/list`` request so the
    # narrowed surface is structural, not policy-checked at call time.
    # ``session_intent.ALWAYS_KEEP`` (``describe_self``, ``describe_tool``,
    # and, when ``MCPG_DYNAMIC_SESSION_INTENT`` is also on, the two
    # dynamic-session-intent meta-tools) is always kept regardless.
    session_intent: tuple[str, ...] = ()
    # Opt-in runtime extension of session_intent (roadmap 22): lets a
    # session grow its own visible tool surface at runtime via the
    # list_session_intents / enable_session_intent meta-tools, instead
    # of being fixed to whatever MCPG_SESSION_INTENT resolved at
    # startup. Visibility-only -- see mcpg.dynamic_session_intent's
    # module docstring for why this is not an authorization boundary.
    dynamic_session_intent: bool = False
    http_max_body_bytes: int = 1048576
    http_allowed_origins: tuple[str, ...] = ()
    http_hsts_max_age: int = 63072000
    # Host-header validation (Starlette's TrustedHostMiddleware) for the
    # HTTP transports. Empty (default) = no host-header gate (current
    # behaviour) — matches the http_allowed_origins/CORS convention.
    # When set, each entry is an allowed host (wildcards like
    # ``*.example.com`` are supported by TrustedHostMiddleware itself);
    # requests with a Host header that doesn't match get a 400.
    # ``MCPG_HTTP_TRUSTED_HOSTS=`` comma-separated.
    http_trusted_hosts: tuple[str, ...] = ()
    # IP allowlist for the HTTP transports. Empty (default) = no
    # network-level gate (current behaviour). When set, each entry is
    # an IP address or CIDR range that the client's connecting IP
    # must match; everything else gets 403. Entries are
    # ``MCPG_HTTP_IP_ALLOWLIST=`` comma-separated. ``X-Forwarded-For``
    # is NOT honoured — operators behind a reverse proxy should
    # enforce the allowlist at the proxy layer (where the TLS
    # termination already sits).
    http_ip_allowlist: tuple[str, ...] = ()
    # HTTP transport TLS / mTLS. ``http_tls_certfile`` +
    # ``http_tls_keyfile`` enable TLS termination at the uvicorn
    # layer. Add ``http_tls_ca_certs`` + ``http_tls_client_cert_required=true``
    # for full mutual TLS — the server then refuses connections from
    # any client whose certificate isn't signed by a CA in the bundle.
    # When unset (default), the HTTP transports run plain HTTP and
    # rely on a reverse proxy to terminate TLS. Paths are validated
    # at boot so a typo fails ``load_settings`` rather than the first
    # uvicorn startup.
    http_tls_certfile: str | None = None
    http_tls_keyfile: str | None = None
    http_tls_ca_certs: str | None = None
    http_tls_client_cert_required: bool = False
    # Per-request wall-clock cap for the HTTP transports. 0 = disabled
    # (default), because a hard cap also severs long-lived SSE /
    # streamable-http streams. Set a positive value for plain
    # request/response deployments that want a DoS backstop.
    http_request_timeout_seconds: int = 0
    shutdown_drain_seconds: int = 30
    audit_hmac_key: str | None = None
    audit_integrity: bool = False
    # Which secrets backend resolved API keys / bearer token / HMAC key
    # at startup: "env" (default) or "file". Recorded for observability;
    # the actual values never appear here.
    secrets_backend: str = "env"
    # When True (default), the connection pool runs a health check on every
    # checkout (``AsyncConnectionPool.check_connection``). A dead connection
    # (e.g. after a PostgreSQL restart) is discarded and replaced before the
    # tool call proceeds. Set ``MCPG_POOL_CHECK_CONNECTIONS=false`` to skip
    # the extra round-trip when the operator accepts the risk of a one-time
    # failure after a server restart.
    # Appended at the end of the dataclass so existing positional callers
    # of ``Settings(...)`` keep their argument indexes stable.
    pool_check_connections: bool = True
    # Extra functions ``run_select`` may call, beyond the built-in allowlist
    # (``MCPG_ALLOWED_FUNCTIONS``, GH #380). Each entry is ``schema.name`` or
    # ``schema.*``, lower-cased; unqualified names are rejected at load time so a
    # user function can never shadow a built-in. Empty by default.
    allowed_functions: tuple[str, ...] = ()
    # Server-wide defaults for pg_turbovec searches (``MCPG_TURBOVEC_*``), applied with ``SET LOCAL`` to
    # each ``turbovec_search`` call; a per-call argument overrides them. ``None`` = leave the extension's own
    # setting alone. The extension's default ``oversample`` of 1 recalled only ~27% of the true top 10 on
    # clustered data (oversample 20 with rerank_multiplier 256 on a flat index: ~97%), so operators are
    # encouraged to set it (see docs/pg_turbovec.md).
    turbovec_oversample: float | None = None
    turbovec_rerank_multiplier: float | None = None
    turbovec_search_k: int | None = None
    turbovec_probes: int | None = None

    def __repr__(self) -> str:
        # Never let credentials reach logs or tracebacks.
        http_auth_token_repr = "set" if self.http_auth_token else "unset"
        audit_hmac_key_repr = "set" if self.audit_hmac_key else "unset"
        return (
            f"Settings(database_url={obfuscate_password(self.database_url)!r}, "
            f"access_mode={self.access_mode.value!r}, "
            f"transport={self.transport.value!r}, "
            f"http_host={self.http_host!r}, http_port={self.http_port}, "
            f"log_level={self.log_level!r}, log_format={self.log_format!r}, "
            f"allow_ddl={self.allow_ddl}, "
            f"allow_shell={self.allow_shell}, "
            f"allow_listen={self.allow_listen}, "
            f"allow_timescaledb_admin={self.allow_timescaledb_admin}, "
            f"allow_alter_system={self.allow_alter_system}, "
            f"elicit_confirm_writes={self.elicit_confirm_writes}, "
            f"shell_timeout_sec={self.shell_timeout_sec}, "
            f"shell_max_output_bytes={self.shell_max_output_bytes}, "
            f"subprocess_bin_allowlist={self.subprocess_bin_allowlist!r}, "
            f"subprocess_cpu_seconds={self.subprocess_cpu_seconds}, "
            f"subprocess_memory_mb={self.subprocess_memory_mb}, "
            f"listen_queue_max={self.listen_queue_max}, "
            f"audit_persist={self.audit_persist}, "
            f"audit_events_backend={self.audit_events_backend!r}, "
            f"audit_events_retention_days={self.audit_events_retention_days}, "
            f"audit_events_chunk_interval={self.audit_events_chunk_interval!r}, "
            f"audit_events_compress_after={self.audit_events_compress_after!r}, "
            f"audit_events_rls={self.audit_events_rls}, "
            f"audit_events_reader_role={self.audit_events_reader_role!r}, "
            f"rag_telemetry_backend={self.rag_telemetry_backend!r}, "
            f"rag_telemetry_retention_days={self.rag_telemetry_retention_days}, "
            f"rag_telemetry_rls={self.rag_telemetry_rls}, "
            f"pool_min_size={self.pool_min_size}, pool_max_size={self.pool_max_size}, "
            f"pool_check_connections={self.pool_check_connections}, "
            f"allowed_functions={self.allowed_functions!r}, "
            f"turbovec_oversample={self.turbovec_oversample}, "
            f"turbovec_rerank_multiplier={self.turbovec_rerank_multiplier}, "
            f"turbovec_search_k={self.turbovec_search_k}, turbovec_probes={self.turbovec_probes}, "
            f"http_auth_token={http_auth_token_repr!r}, "
            f"auth_mode={self.auth_mode!r}, "
            f"oidc_issuer={self.oidc_issuer!r}, "
            f"oidc_audience={self.oidc_audience!r}, "
            f"oidc_jwks_url={self.oidc_jwks_url!r}, "
            f"oidc_role_claim={self.oidc_role_claim!r}, "
            f"default_role={self.default_role!r}, "
            f"allowed_roles={self.allowed_roles!r}, "
            f"replica_urls={tuple(obfuscate_password(u) for u in self.replica_urls)!r}, "
            f"secondary_database_urls="
            f"{tuple((n, obfuscate_password(d)) for n, d in self.secondary_database_urls)!r}, "
            f"nl2sql_provider={self.nl2sql_provider!r}, "
            f"nl2sql_api_keys={sorted(p for p, _ in self.nl2sql_api_keys)!r}, "
            f"nl2sql_model={self.nl2sql_model!r}, "
            f"nl2sql_base_url={self.nl2sql_base_url!r}, "
            f"nl2sql_custom_providers={tuple((n, u, m) for n, u, m in self.nl2sql_custom_providers)!r}, "
            f"nl2sql_max_tokens={self.nl2sql_max_tokens}, "
            f"nl2sql_audit_persist={self.nl2sql_audit_persist}, "
            f"nl2sql_audit_backend={self.nl2sql_audit_backend!r}, "
            f"nl2sql_audit_retention_days={self.nl2sql_audit_retention_days}, "
            f"nl2sql_audit_chunk_interval={self.nl2sql_audit_chunk_interval!r}, "
            f"nl2sql_audit_compress_after={self.nl2sql_audit_compress_after!r}, "
            f"nl2sql_audit_rls={self.nl2sql_audit_rls}, "
            f"nl2sql_audit_reader_role={self.nl2sql_audit_reader_role!r}, "
            f"rate_limit_enabled={self.rate_limit_enabled}, "
            f"rate_limit_max_requests={self.rate_limit_max_requests}, "
            f"rate_limit_window_seconds={self.rate_limit_window_seconds}, "
            f"rate_limit_heavy_max={self.rate_limit_heavy_max}, "
            f"rate_limit_heavy_window={self.rate_limit_heavy_window}, "
            f"allow_insecure_tls={self.allow_insecure_tls}, "
            f"statement_timeout_ms={self.statement_timeout_ms}, "
            f"lock_timeout_ms={self.lock_timeout_ms}, "
            f"slow_call_threshold_ms={self.slow_call_threshold_ms}, "
            f"otel_enabled={self.otel_enabled}, otel_service_name={self.otel_service_name!r}, "
            f"migration_scripts_roots={self.migration_scripts_roots!r}, "
            f"cache_enabled={self.cache_enabled}, "
            f"cache_ttl_seconds={self.cache_ttl_seconds}, "
            f"cache_maxsize={self.cache_maxsize}, "
            f"redis_url={self.redis_url!r}, "
            f"enable_heavy_diagnostics={self.enable_heavy_diagnostics}, "
            f"http_max_body_bytes={self.http_max_body_bytes}, "
            f"http_allowed_origins={self.http_allowed_origins!r}, "
            f"http_ip_allowlist={self.http_ip_allowlist!r}, "
            f"http_hsts_max_age={self.http_hsts_max_age}, "
            f"http_trusted_hosts={self.http_trusted_hosts!r}, "
            f"http_tls_certfile={self.http_tls_certfile!r}, "
            f"http_tls_keyfile={self.http_tls_keyfile!r}, "
            f"http_tls_ca_certs={self.http_tls_ca_certs!r}, "
            f"http_tls_client_cert_required={self.http_tls_client_cert_required}, "
            f"http_request_timeout_seconds={self.http_request_timeout_seconds}, "
            f"shutdown_drain_seconds={self.shutdown_drain_seconds}, "
            f"audit_hmac_key={audit_hmac_key_repr!r}, "
            f"audit_integrity={self.audit_integrity}, "
            f"secrets_backend={self.secrets_backend!r})"
        )


# sslmode values that don't enforce a TLS-protected connection.
# Per psycopg / libpq docs: `disable` accepts plaintext, `allow` and
# `prefer` try TLS but fall back to plaintext on failure. Only
# `require` / `verify-ca` / `verify-full` actually guarantee TLS.
_INSECURE_SSLMODES = frozenset({"disable", "allow", "prefer"})
# Hosts that don't require TLS — a connection to one of these can't
# leave the box. An *empty* host (i.e. unset in the DSN) is NOT in
# this set: libpq falls back to ``PGHOST`` then to a default that
# may not be loopback, so we refuse to second-guess it and demand
# an explicit ``MCPG_ALLOW_INSECURE_TLS=true`` override instead.
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _require_tls_or_loopback(var: str, dsn: str) -> None:
    """Refuse a non-loopback DSN that doesn't enforce TLS.

    Uses ``psycopg.conninfo.conninfo_to_dict`` (rather than
    ``urllib.parse``) so the check handles every connection-string
    format libpq itself does — key-value strings
    (``host=db sslmode=disable``) and multi-host URIs
    (``postgresql://h1,h2/db``) included.

    Bypassable via ``MCPG_ALLOW_INSECURE_TLS=true``; the caller
    consults that knob before invoking this validator.
    """
    from psycopg.conninfo import conninfo_to_dict

    try:
        params = conninfo_to_dict(dsn)
    except Exception as exc:
        raise ConfigError(f"{var} is not a valid PostgreSQL connection string: {exc}") from None

    # ``host`` may be a comma-separated list of failover candidates;
    # libpq treats each entry independently. We treat the DSN as
    # remote if ANY listed host is non-loopback — partial coverage
    # would be a footgun.
    raw_host = str(params.get("host", "")).strip()
    hosts = [h.strip().lower().strip("[]") for h in raw_host.split(",") if h.strip()]
    if not hosts:
        raise ConfigError(
            f"{var} has no explicit host; libpq will fall back to PGHOST / a default "
            f"that may not be loopback. Set host=localhost / 127.0.0.1 in the DSN, "
            f"or pass MCPG_ALLOW_INSECURE_TLS=true to override."
        )
    remote_hosts = [h for h in hosts if h not in _LOOPBACK_HOSTS]
    if not remote_hosts:
        return
    sslmode = str(params.get("sslmode", "prefer")).strip().lower()
    if sslmode in _INSECURE_SSLMODES:
        raise ConfigError(
            f"{var} points at a remote host ({', '.join(remote_hosts)}) but its sslmode "
            f"is {sslmode!r}; set sslmode=require (or verify-ca / verify-full) in the "
            f"connection string, or pass MCPG_ALLOW_INSECURE_TLS=true to override."
        )


def _validate_role_identifier(var: str, value: str) -> None:
    # A configured role is quoted (with embedded quotes doubled) where it is
    # spliced into ``SET LOCAL ROLE`` (see mcpg.tenancy), so any role name
    # PostgreSQL supports through delimited quoting is accepted here. Only an
    # empty string, an embedded NUL, or an over-63-byte name is rejected.
    try:
        ensure_identifier(value, f"{var} role")
    except IdentifierError as exc:
        raise ConfigError(str(exc)) from exc


def _parse_enum[E: StrEnum](var: str, raw: str, enum: type[E]) -> E:
    try:
        return enum(raw.strip().lower())
    except ValueError:
        valid = ", ".join(member.value for member in enum)
        raise ConfigError(f"{var} must be one of: {valid} (got {raw!r})") from None


def _parse_bool(var: str, raw: str) -> bool:
    value = raw.strip().lower()
    if value in _TRUE_VALUES:
        return True
    if value in _FALSE_VALUES:
        return False
    raise ConfigError(f"{var} must be a boolean (got {raw!r})")


# Bounds the pg_turbovec extension enforces on its tuning settings (read from pg_settings on 2.16.4).
TURBOVEC_TUNING_BOUNDS: dict[str, tuple[float, float]] = {
    "oversample": (1.0, 100.0),
    "rerank_multiplier": (1.0, 1024.0),
    "search_k": (1, 100000),
    "probes": (1, 65536),
}


def _parse_turbovec_number(var: str, raw: str, name: str, *, integer: bool) -> float | int:
    low, high = TURBOVEC_TUNING_BOUNDS[name]
    try:
        value: float = int(raw) if integer else float(raw)
    except ValueError:
        kind = "an integer" if integer else "a number"
        raise ConfigError(f"{var} must be {kind} (got {raw!r})") from None
    if value != value or not low <= value <= high:  # NaN fails both comparisons
        raise ConfigError(f"{var} must be between {low:g} and {high:g} (got {raw!r})")
    return int(value) if integer else float(value)


_FUNCTION_ENTRY = re.compile(r"^([a-z_][a-z0-9_$]*)\.([a-z_][a-z0-9_$]*|\*)$")
# Schemas whose functions are never grantable through MCPG_ALLOWED_FUNCTIONS:
# the system catalogs hold the dangerous built-ins (pg_read_file, lo_import,
# pg_terminate_backend, ...). Anything starting ``pg_`` covers pg_catalog,
# pg_temp and pg_toast.
_FORBIDDEN_FUNCTION_SCHEMAS = frozenset({"information_schema"})


def _parse_allowed_functions(var: str, raw: str) -> tuple[str, ...]:
    """Parse ``MCPG_ALLOWED_FUNCTIONS``: comma-separated ``schema.name`` / ``schema.*``."""
    entries: list[str] = []
    for item in raw.split(","):
        entry = item.strip().lower()
        if not entry:
            continue
        match = _FUNCTION_ENTRY.match(entry)
        if match is None:
            raise ConfigError(
                f"{var} entry {item.strip()!r} must be a schema-qualified function name "
                f"('schema.name') or a whole schema ('schema.*'); unqualified names are not accepted"
            )
        schema = match.group(1)
        if schema.startswith("pg_") or schema in _FORBIDDEN_FUNCTION_SCHEMAS:
            raise ConfigError(f"{var} entry {item.strip()!r} names a system schema, which cannot be allow-listed")
        name = match.group(2)
        # Imported lazily: loading settings must not pull in the SQL parser.
        from mcpg.sql.allowlist import is_grantable_name

        if name != "*" and not is_grantable_name(name):
            raise ConfigError(
                f"{var} entry {item.strip()!r} names a function that can never be allow-listed "
                f"(system, file, large-object, network and sequence functions are refused in every schema)"
            )
        if entry not in entries:
            entries.append(entry)
    if not entries:
        raise ConfigError(f"{var} must not be blank when set")
    return tuple(entries)


def _parse_port(var: str, raw: str) -> int:
    try:
        port = int(raw)
    except ValueError:
        raise ConfigError(f"{var} must be an integer (got {raw!r})") from None
    if not 1 <= port <= 65535:
        raise ConfigError(f"{var} must be between 1 and 65535 (got {port})")
    return port


def _parse_positive_int(var: str, raw: str) -> int:
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{var} must be an integer (got {raw!r})") from None
    if value < 1:
        raise ConfigError(f"{var} must be at least 1 (got {value})")
    return value


# C901 rationale: reads every `MCPG_*` environment variable into `Settings`
# (complexity 178 -- by far the largest in the repo). Every branch is one
# independent `if env.get("MCPG_X")` for one config knob; this is the
# process-wide config-loading entrypoint every module reads (see CLAUDE.md's
# source-of-truth map), so restructuring it is a rewrite of the thing the
# whole app depends on for a lint-only benefit, not a cheap win.
def load_settings(env: Mapping[str, str] | None = None) -> Settings:  # noqa: C901
    """Build :class:`Settings` from environment variables.

    Args:
        env: Mapping to read from; defaults to the process environment.

    Raises:
        ConfigError: If a required variable is missing or any value is invalid.
    """
    env = environ if env is None else env

    # Secret *values* (API keys, bearer token, audit HMAC key) resolve
    # through the configured secrets backend; non-secret config still
    # comes straight from ``env``. A SecretsError is surfaced as a
    # ConfigError so startup fails with one consistent error type. The
    # builder returns the normalised backend name so we don't re-parse
    # MCPG_SECRETS_BACKEND ourselves.
    try:
        secrets, secrets_backend = build_secrets_provider(env)
    except SecretsError as exc:
        raise ConfigError(str(exc)) from exc

    database_url = env.get("MCPG_DATABASE_URL", "").strip()
    if not database_url:
        raise ConfigError("MCPG_DATABASE_URL is required")

    access_mode = AccessMode.READ_ONLY
    if (raw := env.get("MCPG_ACCESS_MODE")) is not None:
        access_mode = _parse_enum("MCPG_ACCESS_MODE", raw, AccessMode)

    transport = Transport.STDIO
    if (raw := env.get("MCPG_TRANSPORT")) is not None:
        transport = _parse_enum("MCPG_TRANSPORT", raw, Transport)

    http_port = 8000
    if (raw := env.get("MCPG_HTTP_PORT")) is not None:
        http_port = _parse_port("MCPG_HTTP_PORT", raw)

    log_level = env.get("MCPG_LOG_LEVEL", "INFO").strip().upper()
    if log_level not in _LOG_LEVELS:
        valid = ", ".join(sorted(_LOG_LEVELS))
        raise ConfigError(f"MCPG_LOG_LEVEL must be one of: {valid} (got {log_level!r})")

    log_format = "text"
    if (raw := env.get("MCPG_LOG_FORMAT")) is not None:
        candidate = raw.strip().lower()
        if candidate not in {"text", "json"}:
            raise ConfigError(f"MCPG_LOG_FORMAT must be one of: text, json (got {raw!r})")
        log_format = candidate

    allow_ddl = False
    if (raw := env.get("MCPG_ALLOW_DDL")) is not None:
        allow_ddl = _parse_bool("MCPG_ALLOW_DDL", raw)

    allow_timescaledb_admin = False
    if (raw := env.get("MCPG_ALLOW_TIMESCALEDB_ADMIN")) is not None:
        allow_timescaledb_admin = _parse_bool("MCPG_ALLOW_TIMESCALEDB_ADMIN", raw)
    allow_alter_system = False
    if (raw := env.get("MCPG_ALLOW_ALTER_SYSTEM")) is not None:
        allow_alter_system = _parse_bool("MCPG_ALLOW_ALTER_SYSTEM", raw)

    alter_system_allowlist: tuple[str, ...] = ()
    if (raw := env.get("MCPG_ALTER_SYSTEM_ALLOWLIST")) is not None:
        alter_system_allowlist = tuple(n.strip().lower() for n in raw.split(",") if n.strip())

    alter_system_denylist: tuple[str, ...] = ()
    if (raw := env.get("MCPG_ALTER_SYSTEM_DENYLIST")) is not None:
        alter_system_denylist = tuple(n.strip().lower() for n in raw.split(",") if n.strip())

    allow_shell = False
    if (raw := env.get("MCPG_ALLOW_SHELL")) is not None:
        allow_shell = _parse_bool("MCPG_ALLOW_SHELL", raw)

    shell_timeout_sec = 60
    if (raw := env.get("MCPG_SHELL_TIMEOUT_SEC")) is not None:
        shell_timeout_sec = _parse_positive_int("MCPG_SHELL_TIMEOUT_SEC", raw)

    shell_max_output_bytes = 64 * 1024 * 1024
    if (raw := env.get("MCPG_SHELL_MAX_OUTPUT_BYTES")) is not None:
        shell_max_output_bytes = _parse_positive_int("MCPG_SHELL_MAX_OUTPUT_BYTES", raw)

    subprocess_bin_allowlist: tuple[str, ...] = ()
    if (raw := env.get("MCPG_SUBPROCESS_BIN_ALLOWLIST")) is not None:
        dirs = tuple(d.strip() for d in raw.split(",") if d.strip())
        for d in dirs:
            if not Path(d).is_absolute():
                raise ConfigError(f"MCPG_SUBPROCESS_BIN_ALLOWLIST entries must be absolute paths (got {d!r})")
        subprocess_bin_allowlist = dirs

    subprocess_cpu_seconds: int | None = None
    if (raw := env.get("MCPG_SUBPROCESS_CPU_SECONDS")) is not None:
        subprocess_cpu_seconds = _parse_positive_int("MCPG_SUBPROCESS_CPU_SECONDS", raw)

    subprocess_memory_mb: int | None = None
    if (raw := env.get("MCPG_SUBPROCESS_MEMORY_MB")) is not None:
        subprocess_memory_mb = _parse_positive_int("MCPG_SUBPROCESS_MEMORY_MB", raw)

    allow_listen = False
    if (raw := env.get("MCPG_ALLOW_LISTEN")) is not None:
        allow_listen = _parse_bool("MCPG_ALLOW_LISTEN", raw)

    elicit_confirm_writes = False
    if (raw := env.get("MCPG_ELICIT_CONFIRM_WRITES")) is not None:
        elicit_confirm_writes = _parse_bool("MCPG_ELICIT_CONFIRM_WRITES", raw)

    listen_queue_max = 1000
    if (raw := env.get("MCPG_LISTEN_QUEUE_MAX")) is not None:
        listen_queue_max = _parse_positive_int("MCPG_LISTEN_QUEUE_MAX", raw)

    audit_persist = False
    if (raw := env.get("MCPG_AUDIT_PERSIST")) is not None:
        audit_persist = _parse_bool("MCPG_AUDIT_PERSIST", raw)

    audit_events_backend: str | None = None
    if (raw := env.get("MCPG_AUDIT_EVENTS_BACKEND")) is not None:
        stripped = raw.strip().lower()
        if stripped not in ("timescaledb", "pg_partman", "native"):
            raise ConfigError("MCPG_AUDIT_EVENTS_BACKEND must be one of timescaledb / pg_partman / native")
        audit_events_backend = stripped

    audit_events_retention_days: int | None = None
    if (raw := env.get("MCPG_AUDIT_EVENTS_RETENTION_DAYS")) is not None:
        audit_events_retention_days = _parse_positive_int("MCPG_AUDIT_EVENTS_RETENTION_DAYS", raw)

    _events_interval_pattern = re.compile(
        r"\A\d+\s+(?:second|minute|hour|day|week|month|year)s?\Z",
        re.IGNORECASE,
    )
    audit_events_chunk_interval = "1 day"
    if (raw := env.get("MCPG_AUDIT_EVENTS_CHUNK_INTERVAL")) is not None:
        stripped = raw.strip()
        if not stripped or not _events_interval_pattern.match(stripped):
            raise ConfigError(
                f"MCPG_AUDIT_EVENTS_CHUNK_INTERVAL {stripped!r} is not a valid interval "
                "(expected: <digits> <second|minute|hour|day|week|month|year>[s])"
            )
        audit_events_chunk_interval = stripped

    audit_events_compress_after = "7 days"
    if (raw := env.get("MCPG_AUDIT_EVENTS_COMPRESS_AFTER")) is not None:
        stripped = raw.strip()
        if not stripped or not _events_interval_pattern.match(stripped):
            raise ConfigError(
                f"MCPG_AUDIT_EVENTS_COMPRESS_AFTER {stripped!r} is not a valid interval "
                "(expected: <digits> <second|minute|hour|day|week|month|year>[s])"
            )
        audit_events_compress_after = stripped

    audit_events_rls = True
    if (raw := env.get("MCPG_AUDIT_EVENTS_RLS")) is not None:
        audit_events_rls = _parse_bool("MCPG_AUDIT_EVENTS_RLS", raw)

    audit_events_reader_role: str | None = None
    if (raw := env.get("MCPG_AUDIT_EVENTS_READER_ROLE")) is not None:
        stripped = raw.strip()
        if not stripped:
            raise ConfigError("MCPG_AUDIT_EVENTS_READER_ROLE must not be blank when set")
        audit_events_reader_role = stripped

    rag_telemetry_backend: str | None = None
    if (raw := env.get("MCPG_RAG_TELEMETRY_BACKEND")) is not None:
        stripped = raw.strip().lower()
        if stripped not in ("timescaledb", "pg_partman", "native"):
            raise ConfigError("MCPG_RAG_TELEMETRY_BACKEND must be one of timescaledb / pg_partman / native")
        rag_telemetry_backend = stripped

    rag_telemetry_retention_days = 90
    if (raw := env.get("MCPG_RAG_TELEMETRY_RETENTION_DAYS")) is not None:
        rag_telemetry_retention_days = _parse_positive_int("MCPG_RAG_TELEMETRY_RETENTION_DAYS", raw)

    rag_telemetry_chunk_interval = "1 day"
    if (raw := env.get("MCPG_RAG_TELEMETRY_CHUNK_INTERVAL")) is not None:
        stripped = raw.strip()
        if not stripped or not _events_interval_pattern.match(stripped):
            raise ConfigError(
                f"MCPG_RAG_TELEMETRY_CHUNK_INTERVAL {stripped!r} is not a valid interval "
                "(expected: <digits> <second|minute|hour|day|week|month|year>[s])"
            )
        rag_telemetry_chunk_interval = stripped

    rag_telemetry_compress_after = "7 days"
    if (raw := env.get("MCPG_RAG_TELEMETRY_COMPRESS_AFTER")) is not None:
        stripped = raw.strip()
        if not stripped or not _events_interval_pattern.match(stripped):
            raise ConfigError(
                f"MCPG_RAG_TELEMETRY_COMPRESS_AFTER {stripped!r} is not a valid interval "
                "(expected: <digits> <second|minute|hour|day|week|month|year>[s])"
            )
        rag_telemetry_compress_after = stripped

    rag_telemetry_rls = True
    if (raw := env.get("MCPG_RAG_TELEMETRY_RLS")) is not None:
        rag_telemetry_rls = _parse_bool("MCPG_RAG_TELEMETRY_RLS", raw)

    rag_telemetry_reader_role: str | None = None
    if (raw := env.get("MCPG_RAG_TELEMETRY_READER_ROLE")) is not None:
        stripped = raw.strip()
        if not stripped:
            raise ConfigError("MCPG_RAG_TELEMETRY_READER_ROLE must not be blank when set")
        rag_telemetry_reader_role = stripped

    pool_min_size = 1
    if (raw := env.get("MCPG_POOL_MIN_SIZE")) is not None:
        pool_min_size = _parse_positive_int("MCPG_POOL_MIN_SIZE", raw)

    pool_max_size = 5
    if (raw := env.get("MCPG_POOL_MAX_SIZE")) is not None:
        pool_max_size = _parse_positive_int("MCPG_POOL_MAX_SIZE", raw)

    if pool_max_size < pool_min_size:
        raise ConfigError(f"MCPG_POOL_MAX_SIZE ({pool_max_size}) must be >= MCPG_POOL_MIN_SIZE ({pool_min_size})")

    pool_check_connections = True
    if (raw := env.get("MCPG_POOL_CHECK_CONNECTIONS")) is not None:
        pool_check_connections = _parse_bool("MCPG_POOL_CHECK_CONNECTIONS", raw)

    turbovec_oversample: float | None = None
    if (raw := env.get("MCPG_TURBOVEC_OVERSAMPLE")) is not None:
        turbovec_oversample = float(
            _parse_turbovec_number("MCPG_TURBOVEC_OVERSAMPLE", raw, "oversample", integer=False)
        )
    turbovec_rerank_multiplier: float | None = None
    if (raw := env.get("MCPG_TURBOVEC_RERANK_MULTIPLIER")) is not None:
        turbovec_rerank_multiplier = float(
            _parse_turbovec_number("MCPG_TURBOVEC_RERANK_MULTIPLIER", raw, "rerank_multiplier", integer=False)
        )
    turbovec_search_k: int | None = None
    if (raw := env.get("MCPG_TURBOVEC_SEARCH_K")) is not None:
        turbovec_search_k = int(_parse_turbovec_number("MCPG_TURBOVEC_SEARCH_K", raw, "search_k", integer=True))
    turbovec_probes: int | None = None
    if (raw := env.get("MCPG_TURBOVEC_PROBES")) is not None:
        turbovec_probes = int(_parse_turbovec_number("MCPG_TURBOVEC_PROBES", raw, "probes", integer=True))

    allowed_functions: tuple[str, ...] = ()
    if (raw := env.get("MCPG_ALLOWED_FUNCTIONS")) is not None:
        allowed_functions = _parse_allowed_functions("MCPG_ALLOWED_FUNCTIONS", raw)

    http_auth_token: str | None = None
    if (raw := secrets.get("MCPG_HTTP_AUTH_TOKEN")) is not None:
        stripped = raw.strip()
        if not stripped:
            raise ConfigError("MCPG_HTTP_AUTH_TOKEN must not be blank when set")
        http_auth_token = stripped

    http_allow_unauthenticated = False
    if (raw := secrets.get("MCPG_HTTP_ALLOW_UNAUTHENTICATED")) is not None:
        http_allow_unauthenticated = _parse_bool("MCPG_HTTP_ALLOW_UNAUTHENTICATED", raw)

    auth_mode = "static"
    if (raw := env.get("MCPG_AUTH_MODE")) is not None:
        candidate = raw.strip().lower()
        if candidate not in {"static", "oidc"}:
            raise ConfigError(f"MCPG_AUTH_MODE must be one of: static, oidc (got {raw!r})")
        auth_mode = candidate

    oidc_issuer: str | None = None
    oidc_audience: str | None = None
    oidc_jwks_url: str | None = None
    oidc_role_claim: str | None = None
    if (raw := env.get("MCPG_OIDC_ISSUER")) is not None:
        stripped = raw.strip()
        if not stripped:
            raise ConfigError("MCPG_OIDC_ISSUER must not be blank when set")
        oidc_issuer = stripped
    if (raw := env.get("MCPG_OIDC_AUDIENCE")) is not None:
        stripped = raw.strip()
        if not stripped:
            raise ConfigError("MCPG_OIDC_AUDIENCE must not be blank when set")
        oidc_audience = stripped
    if (raw := env.get("MCPG_OIDC_JWKS_URL")) is not None:
        stripped = raw.strip()
        if not stripped:
            raise ConfigError("MCPG_OIDC_JWKS_URL must not be blank when set")
        oidc_jwks_url = stripped
    if (raw := env.get("MCPG_OIDC_ROLE_CLAIM")) is not None:
        stripped = raw.strip()
        if not stripped:
            raise ConfigError("MCPG_OIDC_ROLE_CLAIM must not be blank when set")
        oidc_role_claim = stripped

    if auth_mode == "oidc":
        if oidc_issuer is None:
            raise ConfigError("MCPG_AUTH_MODE=oidc requires MCPG_OIDC_ISSUER")
        if oidc_audience is None:
            raise ConfigError("MCPG_AUTH_MODE=oidc requires MCPG_OIDC_AUDIENCE")

    default_role: str | None = None
    if (raw := env.get("MCPG_DEFAULT_ROLE")) is not None:
        stripped = raw.strip()
        if not stripped:
            raise ConfigError("MCPG_DEFAULT_ROLE must not be blank when set")
        _validate_role_identifier("MCPG_DEFAULT_ROLE", stripped)
        default_role = stripped

    allowed_roles: tuple[str, ...] = ()
    if (raw := env.get("MCPG_ALLOWED_ROLES")) is not None:
        roles = tuple(r.strip() for r in raw.split(",") if r.strip())
        for role in roles:
            _validate_role_identifier("MCPG_ALLOWED_ROLES", role)
        allowed_roles = roles
        if default_role is not None and default_role not in allowed_roles:
            raise ConfigError(
                f"MCPG_DEFAULT_ROLE ({default_role!r}) is not in MCPG_ALLOWED_ROLES ({list(allowed_roles)!r})"
            )

    replica_urls: tuple[str, ...] = ()
    if (raw := env.get("MCPG_REPLICA_URLS")) is not None:
        urls = tuple(u.strip() for u in raw.split(",") if u.strip())
        if not urls:
            raise ConfigError("MCPG_REPLICA_URLS must not be blank when set")
        replica_urls = urls

    # Multi-database selector (roadmap 13.1). Parse ``name=dsn`` entries,
    # comma- or newline-separated. Names must be simple identifiers, unique,
    # and not collide with the reserved ``primary`` id. DSNs get the same TLS
    # enforcement as the primary further down (alongside the replica check).
    secondary_database_urls: tuple[tuple[str, str], ...] = ()
    if (raw := env.get("MCPG_SECONDARY_DATABASE_URLS")) is not None:
        entries = [piece.strip() for piece in re.split(r"[,\n]", raw) if piece.strip()]
        if not entries:
            raise ConfigError("MCPG_SECONDARY_DATABASE_URLS must not be blank when set")
        seen: set[str] = set()
        pairs: list[tuple[str, str]] = []
        for entry in entries:
            name, sep, dsn = entry.partition("=")
            name = name.strip()
            dsn = dsn.strip()
            if not sep:
                raise ConfigError(f"MCPG_SECONDARY_DATABASE_URLS entry {entry!r} is not in name=dsn form")
            if not name:
                raise ConfigError(f"MCPG_SECONDARY_DATABASE_URLS entry {entry!r} has an empty name")
            if not dsn:
                raise ConfigError(f"MCPG_SECONDARY_DATABASE_URLS entry for {name!r} has an empty DSN")
            if not _SECONDARY_DB_NAME.match(name):
                raise ConfigError(
                    f"MCPG_SECONDARY_DATABASE_URLS name {name!r} must match [a-z0-9_]+ "
                    "(lowercase letters, digits, underscores)"
                )
            if name == "primary":
                raise ConfigError("MCPG_SECONDARY_DATABASE_URLS name 'primary' is reserved for MCPG_DATABASE_URL")
            if name in seen:
                raise ConfigError(f"MCPG_SECONDARY_DATABASE_URLS has a duplicate name {name!r}")
            seen.add(name)
            pairs.append((name, dsn))
        secondary_database_urls = tuple(pairs)

    nl2sql_provider: str | None = None
    if (raw := env.get("MCPG_NL2SQL_PROVIDER")) is not None:
        candidate = raw.strip().lower()
        if not candidate:
            raise ConfigError("MCPG_NL2SQL_PROVIDER must not be blank when set")
        # Membership is validated after MCPG_NL2SQL_CUSTOM_PROVIDERS is
        # parsed below — the pin may name a declared custom provider.
        nl2sql_provider = candidate

    # Discover every provider whose conventional vendor env var is set.
    # Each becomes callable via ``translate_nl_to_sql(provider=...)``,
    # not just the configured default. Operator can also point one
    # provider at an explicit key via ``MCPG_NL2SQL_API_KEY`` —
    # which always wins over the vendor-conventional fallback.
    # Discovery is driven entirely by nl2sql's provider registry
    # (VENDOR_KEY_ENV_VARS): for each built-in provider, try its candidate
    # env vars in order and take the first one set. Adding a provider to
    # the registry makes it discoverable here with no change to this file.
    # The candidate lists cover the vendors that deviate from the
    # <VENDOR>_API_KEY convention — Gemini (GOOGLE_API_KEY), Qwen
    # (QWEN_API_KEY), Hugging Face (HF_TOKEN), DeepInfra (DEEPINFRA_TOKEN).
    api_keys: dict[str, str] = {}
    for provider, env_vars in VENDOR_KEY_ENV_VARS.items():
        for var in env_vars:
            if key := (secrets.get(var) or "").strip():
                api_keys[provider] = key
                break

    # Operator-declared OpenAI-compatible providers (the pluggable
    # path). Same list convention as MCPG_SECONDARY_DATABASE_URLS;
    # each entry is ``name=base_url|model``. Keys come from
    # ``<NAME>_API_KEY``; a missing key is allowed (keyless local
    # endpoints — Ollama, vLLM, LM Studio) and recorded as the
    # placeholder ``unused`` so the provider still registers as
    # configured/callable.
    custom_providers: list[tuple[str, str, str]] = []
    if (raw := env.get("MCPG_NL2SQL_CUSTOM_PROVIDERS")) is not None:
        entries = [piece.strip() for piece in re.split(r"[,\n]", raw) if piece.strip()]
        if not entries:
            raise ConfigError("MCPG_NL2SQL_CUSTOM_PROVIDERS must not be blank when set")
        seen_custom: set[str] = set()
        for entry in entries:
            name, sep, rest = entry.partition("=")
            name = name.strip().lower()
            if not sep or not name:
                raise ConfigError(f"MCPG_NL2SQL_CUSTOM_PROVIDERS entry {entry!r} is not name=base_url|model")
            if not re.fullmatch(r"[a-z][a-z0-9_]*", name):
                raise ConfigError(f"MCPG_NL2SQL_CUSTOM_PROVIDERS name {name!r} must match [a-z][a-z0-9_]*")
            if name in AUTO_PICK_ORDER:
                raise ConfigError(
                    f"MCPG_NL2SQL_CUSTOM_PROVIDERS name {name!r} clashes with a built-in provider; "
                    "use MCPG_NL2SQL_BASE_URL to re-point a built-in instead"
                )
            if name in seen_custom:
                raise ConfigError(f"MCPG_NL2SQL_CUSTOM_PROVIDERS has a duplicate name {name!r}")
            seen_custom.add(name)
            base_url, pipe, tail = rest.partition("|")
            base_url = base_url.strip()
            model, _, key_env = tail.partition("|")
            model = model.strip()
            key_env = key_env.strip()
            if not pipe or not base_url or not model:
                raise ConfigError(
                    f"MCPG_NL2SQL_CUSTOM_PROVIDERS entry for {name!r} must be "
                    "name=base_url|model or name=base_url|model|KEY_ENV_VAR "
                    "(custom endpoints have no default model)"
                )
            if key_env and not re.fullmatch(r"[A-Z][A-Z0-9_]*", key_env):
                raise ConfigError(
                    f"MCPG_NL2SQL_CUSTOM_PROVIDERS key env var {key_env!r} for {name!r} "
                    "must be an UPPER_SNAKE_CASE environment variable name"
                )
            parsed = urlparse(base_url)
            host = (parsed.hostname or "").lower()
            if parsed.scheme == "http":
                if host not in {"localhost", "127.0.0.1", "::1"}:
                    raise ConfigError(
                        f"MCPG_NL2SQL_CUSTOM_PROVIDERS base_url for {name!r} uses http:// against a "
                        "remote host — plain HTTP is only allowed for loopback endpoints"
                    )
            elif parsed.scheme != "https":
                raise ConfigError(f"MCPG_NL2SQL_CUSTOM_PROVIDERS base_url for {name!r} must be http(s)://")
            custom_providers.append((name, base_url, model))
            # Key discovery: `<NAME>_API_KEY` by convention (holds for
            # Groq/Mistral/Together/xAI/...), with an explicit third
            # segment for vendors that deviate (e.g. Hugging Face's
            # HF_TOKEN). Keyless is allowed for local endpoints.
            custom_key = (secrets.get(key_env or f"{name.upper()}_API_KEY") or "").strip()
            api_keys[name] = custom_key or "unused"

    if (raw := secrets.get("MCPG_NL2SQL_API_KEY")) is not None:
        stripped = raw.strip()
        if not stripped:
            raise ConfigError("MCPG_NL2SQL_API_KEY must not be blank when set")
        if nl2sql_provider is None:
            raise ConfigError(
                "MCPG_NL2SQL_API_KEY is set but MCPG_NL2SQL_PROVIDER is not — "
                "MCPg can't tell which provider this key is for. Either set "
                "MCPG_NL2SQL_PROVIDER too, or drop "
                "MCPG_NL2SQL_API_KEY and use the vendor-conventional env var "
                f"({' / '.join(VENDOR_ENV_VAR_HINT[p] for p in AUTO_PICK_ORDER)}) "
                "so the provider is implicit."
            )
        # Explicit key targets the configured default provider.
        api_keys[nl2sql_provider] = stripped

    # Auto-pick a default when MCPG_NL2SQL_PROVIDER is unset but at
    # least one vendor key is present. Preference order is documented
    # in README + docs/user-guide.md.
    custom_names = {name for name, _, _ in custom_providers}
    if nl2sql_provider is not None and nl2sql_provider not in AUTO_PICK_ORDER and nl2sql_provider not in custom_names:
        raise ConfigError(
            f"MCPG_NL2SQL_PROVIDER must be one of: {', '.join(AUTO_PICK_ORDER)} "
            f"or a name declared in MCPG_NL2SQL_CUSTOM_PROVIDERS (got {nl2sql_provider!r})"
        )
    if nl2sql_provider is None and api_keys:
        # Built-ins first (existing behaviour preserved), then declared
        # customs in declaration order.
        for candidate in AUTO_PICK_ORDER:
            if candidate in api_keys:
                nl2sql_provider = candidate
                break
        else:
            for name, _, _ in custom_providers:
                nl2sql_provider = name
                break

    if nl2sql_provider is not None and nl2sql_provider not in api_keys:
        raise ConfigError(
            f"MCPG_NL2SQL_PROVIDER={nl2sql_provider!r} but no API key found; "
            f"set {VENDOR_ENV_VAR_HINT[nl2sql_provider]} in the environment, "
            "or set MCPG_NL2SQL_API_KEY explicitly."
        )

    # Settings expects a stable, immutable order so the repr is stable
    # too — sort by provider name.
    nl2sql_api_keys = tuple(sorted(api_keys.items()))

    nl2sql_model: str | None = None
    if (raw := env.get("MCPG_NL2SQL_MODEL")) is not None:
        stripped = raw.strip()
        if not stripped:
            raise ConfigError("MCPG_NL2SQL_MODEL must not be blank when set")
        nl2sql_model = stripped

    nl2sql_base_url: str | None = None
    if (raw := env.get("MCPG_NL2SQL_BASE_URL")) is not None:
        stripped = raw.strip()
        if not stripped:
            raise ConfigError("MCPG_NL2SQL_BASE_URL must not be blank when set")
        nl2sql_base_url = stripped

    nl2sql_max_tokens = 2048
    if (raw := env.get("MCPG_NL2SQL_MAX_TOKENS")) is not None:
        nl2sql_max_tokens = _parse_positive_int("MCPG_NL2SQL_MAX_TOKENS", raw)
        if nl2sql_max_tokens > 16_384:
            raise ConfigError(f"MCPG_NL2SQL_MAX_TOKENS ({nl2sql_max_tokens}) exceeds the hard cap of 16384")

    nl2sql_audit_persist = False
    if (raw := env.get("MCPG_NL2SQL_AUDIT_PERSIST")) is not None:
        nl2sql_audit_persist = _parse_bool("MCPG_NL2SQL_AUDIT_PERSIST", raw)

    nl2sql_audit_backend: str | None = None
    if (raw := env.get("MCPG_NL2SQL_AUDIT_BACKEND")) is not None:
        stripped = raw.strip().lower()
        if stripped not in ("timescaledb", "pg_partman", "native"):
            raise ConfigError("MCPG_NL2SQL_AUDIT_BACKEND must be one of timescaledb / pg_partman / native")
        nl2sql_audit_backend = stripped

    nl2sql_audit_retention_days = 90
    if (raw := env.get("MCPG_NL2SQL_AUDIT_RETENTION_DAYS")) is not None:
        nl2sql_audit_retention_days = _parse_positive_int("MCPG_NL2SQL_AUDIT_RETENTION_DAYS", raw)

    # Interval strings here reach Timescale / pg_partman DDL as
    # ``INTERVAL '<value>'`` and can't be parameterised — pin them to
    # ``<digits> <unit>`` at startup so a misconfigured env can't
    # smuggle SQL into the audit-table setup path
    # (gemini critical review, PR #107).
    _interval_pattern = re.compile(
        r"\A\d+\s+(?:second|minute|hour|day|week|month|year)s?\Z",
        re.IGNORECASE,
    )

    nl2sql_audit_chunk_interval = "1 day"
    if (raw := env.get("MCPG_NL2SQL_AUDIT_CHUNK_INTERVAL")) is not None:
        stripped = raw.strip()
        if not stripped:
            raise ConfigError("MCPG_NL2SQL_AUDIT_CHUNK_INTERVAL must not be blank when set")
        if not _interval_pattern.match(stripped):
            raise ConfigError(
                f"MCPG_NL2SQL_AUDIT_CHUNK_INTERVAL {stripped!r} is not a valid interval "
                "(expected: <digits> <second|minute|hour|day|week|month|year>[s])"
            )
        nl2sql_audit_chunk_interval = stripped

    nl2sql_audit_compress_after = "7 days"
    if (raw := env.get("MCPG_NL2SQL_AUDIT_COMPRESS_AFTER")) is not None:
        stripped = raw.strip()
        if not stripped:
            raise ConfigError("MCPG_NL2SQL_AUDIT_COMPRESS_AFTER must not be blank when set")
        if not _interval_pattern.match(stripped):
            raise ConfigError(
                f"MCPG_NL2SQL_AUDIT_COMPRESS_AFTER {stripped!r} is not a valid interval "
                "(expected: <digits> <second|minute|hour|day|week|month|year>[s])"
            )
        nl2sql_audit_compress_after = stripped

    nl2sql_audit_rls = True
    if (raw := env.get("MCPG_NL2SQL_AUDIT_RLS")) is not None:
        nl2sql_audit_rls = _parse_bool("MCPG_NL2SQL_AUDIT_RLS", raw)

    nl2sql_audit_reader_role: str | None = None
    if (raw := env.get("MCPG_NL2SQL_AUDIT_READER_ROLE")) is not None:
        stripped = raw.strip()
        if not stripped:
            raise ConfigError("MCPG_NL2SQL_AUDIT_READER_ROLE must not be blank when set")
        nl2sql_audit_reader_role = stripped

    rate_limit_enabled = True
    if (raw := env.get("MCPG_RATE_LIMIT_ENABLED")) is not None:
        rate_limit_enabled = _parse_bool("MCPG_RATE_LIMIT_ENABLED", raw)

    rate_limit_max_requests = 60
    if (raw := env.get("MCPG_RATE_LIMIT_MAX_REQUESTS")) is not None:
        rate_limit_max_requests = _parse_positive_int("MCPG_RATE_LIMIT_MAX_REQUESTS", raw)

    rate_limit_window_seconds = 60
    if (raw := env.get("MCPG_RATE_LIMIT_WINDOW_SECONDS")) is not None:
        rate_limit_window_seconds = _parse_positive_int("MCPG_RATE_LIMIT_WINDOW_SECONDS", raw)

    rate_limit_heavy_max = 5
    if (raw := env.get("MCPG_RATE_LIMIT_HEAVY_MAX")) is not None:
        rate_limit_heavy_max = _parse_positive_int("MCPG_RATE_LIMIT_HEAVY_MAX", raw)

    rate_limit_heavy_window = 60
    if (raw := env.get("MCPG_RATE_LIMIT_HEAVY_WINDOW")) is not None:
        rate_limit_heavy_window = _parse_positive_int("MCPG_RATE_LIMIT_HEAVY_WINDOW", raw)

    allow_insecure_tls = False
    if (raw := env.get("MCPG_ALLOW_INSECURE_TLS")) is not None:
        allow_insecure_tls = _parse_bool("MCPG_ALLOW_INSECURE_TLS", raw)

    # PG TLS enforcement: refuse plaintext to remote hosts unless the
    # operator has explicitly opted in. Loopback ("localhost",
    # "127.0.0.1", "::1") is exempt — local sockets / Unix-domain
    # sockets are a different threat model and require their own
    # operator opt-in to be reachable from outside the box anyway.
    if not allow_insecure_tls:
        _require_tls_or_loopback("MCPG_DATABASE_URL", database_url)
        for idx, replica_dsn in enumerate(replica_urls):
            _require_tls_or_loopback(f"MCPG_REPLICA_URLS[{idx}]", replica_dsn)
        for sec_name, sec_dsn in secondary_database_urls:
            _require_tls_or_loopback(f"MCPG_SECONDARY_DATABASE_URLS[{sec_name}]", sec_dsn)

    statement_timeout_ms = 30000
    if (raw := env.get("MCPG_STATEMENT_TIMEOUT_MS")) is not None:
        try:
            val = int(raw)
            if val < 0:
                raise ValueError()
            statement_timeout_ms = val
        except ValueError:
            raise ConfigError(f"MCPG_STATEMENT_TIMEOUT_MS must be a non-negative integer (got {raw!r})") from None

    enable_analytical_queries = True
    if (raw := env.get("MCPG_ENABLE_ANALYTICAL_QUERIES")) is not None:
        enable_analytical_queries = _parse_bool("MCPG_ENABLE_ANALYTICAL_QUERIES", raw)

    def _positive_int(var: str, default: int) -> int:
        if (v := env.get(var)) is None:
            return default
        try:
            parsed = int(v)
        except ValueError:
            raise ConfigError(f"{var} must be a positive integer (got {v!r})") from None
        if parsed < 1:
            raise ConfigError(f"{var} must be a positive integer (got {v!r})")
        return parsed

    analytical_timeout_ms = _positive_int("MCPG_ANALYTICAL_TIMEOUT_MS", 120000)
    analytical_max_timeout_ms = _positive_int("MCPG_ANALYTICAL_MAX_TIMEOUT_MS", 600000)
    analytical_max_concurrency = _positive_int("MCPG_ANALYTICAL_MAX_CONCURRENCY", 2)
    if analytical_timeout_ms > analytical_max_timeout_ms:
        raise ConfigError(
            f"MCPG_ANALYTICAL_TIMEOUT_MS ({analytical_timeout_ms}) must not exceed "
            f"MCPG_ANALYTICAL_MAX_TIMEOUT_MS ({analytical_max_timeout_ms})"
        )

    lock_timeout_ms = 5000
    if (raw := env.get("MCPG_LOCK_TIMEOUT_MS")) is not None:
        try:
            val = int(raw)
            if val < 0:
                raise ValueError()
            lock_timeout_ms = val
        except ValueError:
            raise ConfigError(f"MCPG_LOCK_TIMEOUT_MS must be a non-negative integer (got {raw!r})") from None

    slow_call_threshold_ms = 1000
    if (raw := env.get("MCPG_SLOW_CALL_THRESHOLD_MS")) is not None:
        try:
            slow_call_threshold_ms = int(raw)
        except ValueError:
            raise ConfigError(f"MCPG_SLOW_CALL_THRESHOLD_MS must be an integer (got {raw!r})") from None

    otel_enabled = False
    if (raw := env.get("MCPG_OTEL_ENABLED")) is not None:
        candidate = raw.strip().lower()
        if candidate not in {"true", "false", "1", "0", "yes", "no"}:
            raise ConfigError(f"MCPG_OTEL_ENABLED must be a boolean (got {raw!r})")
        otel_enabled = candidate in {"true", "1", "yes"}

    otel_service_name = env.get("MCPG_OTEL_SERVICE_NAME", "mcpg").strip() or "mcpg"

    migration_scripts_roots: tuple[str, ...] = ()
    if (raw := env.get("MCPG_MIGRATION_SCRIPTS_ROOTS")) is not None:
        # OS-pathsep separated absolute directories — ``:`` on POSIX,
        # ``;`` on Windows so Windows drive-letter paths like
        # ``C:\migrations`` don't get split mid-prefix. Validation
        # deeper down (path resolution + existence check) happens at
        # tool call time; here we only verify the syntactic shape so
        # a malformed entry is surfaced at boot rather than the first
        # tool call.
        from os import pathsep

        parts = [piece.strip() for piece in raw.split(pathsep) if piece.strip()]
        for part in parts:
            if not Path(part).is_absolute():
                raise ConfigError(f"MCPG_MIGRATION_SCRIPTS_ROOTS entries must be absolute paths (got {part!r})")
        migration_scripts_roots = tuple(parts)

    # Re-arm the audit-trail redaction pattern with the operator's
    # MCPG_AUDIT_REDACT_KEYS extension (if any) so the very first audit
    # event the server records honours the configured list.
    from mcpg.audit import configure_log_format, configure_redaction

    configure_redaction(env)
    configure_log_format(log_format)

    cache_enabled = True
    if (raw := env.get("MCPG_CACHE_ENABLED")) is not None:
        cache_enabled = _parse_bool("MCPG_CACHE_ENABLED", raw)

    cache_ttl_seconds = 300
    if (raw := env.get("MCPG_CACHE_TTL_SECONDS")) is not None:
        cache_ttl_seconds = _parse_positive_int("MCPG_CACHE_TTL_SECONDS", raw)

    cache_maxsize = 1024
    if (raw := env.get("MCPG_CACHE_MAXSIZE")) is not None:
        cache_maxsize = _parse_positive_int("MCPG_CACHE_MAXSIZE", raw)

    redis_url = env.get("MCPG_REDIS_URL", "").strip() or None

    enable_heavy_diagnostics = True
    if (raw := env.get("MCPG_ENABLE_HEAVY_DIAGNOSTICS")) is not None:
        enable_heavy_diagnostics = _parse_bool("MCPG_ENABLE_HEAVY_DIAGNOSTICS", raw)

    http_max_body_bytes = 1048576
    if (raw := env.get("MCPG_HTTP_MAX_BODY_BYTES")) is not None:
        http_max_body_bytes = _parse_positive_int("MCPG_HTTP_MAX_BODY_BYTES", raw)

    http_allowed_origins: tuple[str, ...] = ()
    if (raw := env.get("MCPG_HTTP_ALLOWED_ORIGINS")) is not None:
        http_allowed_origins = tuple(o.strip() for o in raw.split(",") if o.strip())

    http_ip_allowlist: tuple[str, ...] = ()
    if (raw := env.get("MCPG_HTTP_IP_ALLOWLIST")) is not None:
        import ipaddress

        parts = [piece.strip() for piece in raw.split(",") if piece.strip()]
        for part in parts:
            # ``strict=False`` accepts both single addresses (``1.2.3.4``)
            # and CIDR ranges (``10.0.0.0/8``); ``ip_network`` raises on
            # anything else so the operator finds out at boot, not the
            # first denied request.
            try:
                ipaddress.ip_network(part, strict=False)
            except ValueError as exc:
                raise ConfigError(f"MCPG_HTTP_IP_ALLOWLIST entry is not a valid IP / CIDR (got {part!r})") from exc
        http_ip_allowlist = tuple(parts)

    http_hsts_max_age = 63072000
    if (raw := env.get("MCPG_HTTP_HSTS_MAX_AGE")) is not None:
        try:
            val = int(raw)
            if val < 0:
                raise ValueError()
            http_hsts_max_age = val
        except ValueError:
            raise ConfigError(f"MCPG_HTTP_HSTS_MAX_AGE must be a non-negative integer (got {raw!r})") from None

    http_trusted_hosts: tuple[str, ...] = ()
    if (raw := env.get("MCPG_HTTP_TRUSTED_HOSTS")) is not None:
        http_trusted_hosts = tuple(h.strip() for h in raw.split(",") if h.strip())

    # HTTP TLS / mTLS. Parsed together so we can enforce the
    # invariant "if either cert or key is set, the other must be too"
    # at boot — uvicorn doesn't validate this until startup, by which
    # point the operator has already restarted the service.
    http_tls_certfile = env.get("MCPG_HTTP_TLS_CERTFILE", "").strip() or None
    http_tls_keyfile = env.get("MCPG_HTTP_TLS_KEYFILE", "").strip() or None
    http_tls_ca_certs = env.get("MCPG_HTTP_TLS_CA_CERTS", "").strip() or None
    http_tls_client_cert_required = False
    if (raw := env.get("MCPG_HTTP_TLS_CLIENT_CERT_REQUIRED")) is not None:
        http_tls_client_cert_required = _parse_bool("MCPG_HTTP_TLS_CLIENT_CERT_REQUIRED", raw)

    if (http_tls_certfile is None) != (http_tls_keyfile is None):
        raise ConfigError("MCPG_HTTP_TLS_CERTFILE and MCPG_HTTP_TLS_KEYFILE must both be set or both be unset")
    if http_tls_client_cert_required and not http_tls_ca_certs:
        # CERT_REQUIRED without a CA bundle would either reject every
        # client or accept anyone with a self-signed cert (depending
        # on the SSL backend). Both are footguns — fail at boot.
        raise ConfigError("MCPG_HTTP_TLS_CLIENT_CERT_REQUIRED=true needs MCPG_HTTP_TLS_CA_CERTS to verify against")
    # Verify paths exist on disk so a typo fails at config time
    # instead of at the first incoming connection.
    for env_var, path in (
        ("MCPG_HTTP_TLS_CERTFILE", http_tls_certfile),
        ("MCPG_HTTP_TLS_KEYFILE", http_tls_keyfile),
        ("MCPG_HTTP_TLS_CA_CERTS", http_tls_ca_certs),
    ):
        if path is not None and not Path(path).is_file():
            raise ConfigError(f"{env_var} points to a non-existent file: {path!r}")

    http_request_timeout_seconds = 0
    if (raw := env.get("MCPG_HTTP_REQUEST_TIMEOUT_SECONDS")) is not None:
        try:
            val = int(raw)
            if val < 0:
                raise ValueError()
            http_request_timeout_seconds = val
        except ValueError:
            raise ConfigError(
                f"MCPG_HTTP_REQUEST_TIMEOUT_SECONDS must be a non-negative integer (got {raw!r})"
            ) from None

    shutdown_drain_seconds = 30
    if (raw := env.get("MCPG_SHUTDOWN_DRAIN_SECONDS")) is not None:
        shutdown_drain_seconds = _parse_positive_int("MCPG_SHUTDOWN_DRAIN_SECONDS", raw)

    audit_hmac_key: str | None = None
    if (raw := secrets.get("MCPG_AUDIT_HMAC_KEY")) is not None:
        stripped = raw.strip()
        if not stripped:
            raise ConfigError("MCPG_AUDIT_HMAC_KEY must not be blank when set")
        audit_hmac_key = stripped

    audit_integrity = False
    if (raw := env.get("MCPG_AUDIT_INTEGRITY")) is not None:
        audit_integrity = _parse_bool("MCPG_AUDIT_INTEGRITY", raw)

    if audit_integrity and audit_hmac_key is None:
        raise ConfigError("MCPG_AUDIT_INTEGRITY=true requires MCPG_AUDIT_HMAC_KEY")

    session_intent: tuple[str, ...] = ()
    if (raw := env.get("MCPG_SESSION_INTENT")) is not None:
        from mcpg.session_intent import parse_intent_setting

        session_intent = parse_intent_setting(raw)

    dynamic_session_intent = False
    if (raw := env.get("MCPG_DYNAMIC_SESSION_INTENT")) is not None:
        dynamic_session_intent = _parse_bool("MCPG_DYNAMIC_SESSION_INTENT", raw)

    return Settings(
        database_url=database_url,
        access_mode=access_mode,
        transport=transport,
        http_host=env.get("MCPG_HTTP_HOST", "127.0.0.1"),
        http_port=http_port,
        log_level=log_level,
        log_format=log_format,
        allow_ddl=allow_ddl,
        allow_shell=allow_shell,
        allow_listen=allow_listen,
        allow_timescaledb_admin=allow_timescaledb_admin,
        allow_alter_system=allow_alter_system,
        alter_system_allowlist=alter_system_allowlist,
        alter_system_denylist=alter_system_denylist,
        elicit_confirm_writes=elicit_confirm_writes,
        shell_timeout_sec=shell_timeout_sec,
        shell_max_output_bytes=shell_max_output_bytes,
        subprocess_bin_allowlist=subprocess_bin_allowlist,
        subprocess_cpu_seconds=subprocess_cpu_seconds,
        subprocess_memory_mb=subprocess_memory_mb,
        listen_queue_max=listen_queue_max,
        audit_persist=audit_persist,
        audit_events_backend=audit_events_backend,
        audit_events_retention_days=audit_events_retention_days,
        audit_events_chunk_interval=audit_events_chunk_interval,
        audit_events_compress_after=audit_events_compress_after,
        audit_events_rls=audit_events_rls,
        audit_events_reader_role=audit_events_reader_role,
        rag_telemetry_backend=rag_telemetry_backend,
        rag_telemetry_retention_days=rag_telemetry_retention_days,
        rag_telemetry_chunk_interval=rag_telemetry_chunk_interval,
        rag_telemetry_compress_after=rag_telemetry_compress_after,
        rag_telemetry_rls=rag_telemetry_rls,
        rag_telemetry_reader_role=rag_telemetry_reader_role,
        pool_min_size=pool_min_size,
        pool_max_size=pool_max_size,
        pool_check_connections=pool_check_connections,
        allowed_functions=allowed_functions,
        turbovec_oversample=turbovec_oversample,
        turbovec_rerank_multiplier=turbovec_rerank_multiplier,
        turbovec_search_k=turbovec_search_k,
        turbovec_probes=turbovec_probes,
        http_auth_token=http_auth_token,
        http_allow_unauthenticated=http_allow_unauthenticated,
        auth_mode=auth_mode,
        oidc_issuer=oidc_issuer,
        oidc_audience=oidc_audience,
        oidc_jwks_url=oidc_jwks_url,
        oidc_role_claim=oidc_role_claim,
        default_role=default_role,
        allowed_roles=allowed_roles,
        replica_urls=replica_urls,
        secondary_database_urls=secondary_database_urls,
        nl2sql_provider=nl2sql_provider,
        nl2sql_api_keys=nl2sql_api_keys,
        nl2sql_model=nl2sql_model,
        nl2sql_base_url=nl2sql_base_url,
        nl2sql_custom_providers=tuple(custom_providers),
        nl2sql_max_tokens=nl2sql_max_tokens,
        nl2sql_audit_persist=nl2sql_audit_persist,
        nl2sql_audit_backend=nl2sql_audit_backend,
        nl2sql_audit_retention_days=nl2sql_audit_retention_days,
        nl2sql_audit_chunk_interval=nl2sql_audit_chunk_interval,
        nl2sql_audit_compress_after=nl2sql_audit_compress_after,
        nl2sql_audit_rls=nl2sql_audit_rls,
        nl2sql_audit_reader_role=nl2sql_audit_reader_role,
        rate_limit_enabled=rate_limit_enabled,
        rate_limit_max_requests=rate_limit_max_requests,
        rate_limit_window_seconds=rate_limit_window_seconds,
        rate_limit_heavy_max=rate_limit_heavy_max,
        rate_limit_heavy_window=rate_limit_heavy_window,
        allow_insecure_tls=allow_insecure_tls,
        statement_timeout_ms=statement_timeout_ms,
        enable_analytical_queries=enable_analytical_queries,
        analytical_timeout_ms=analytical_timeout_ms,
        analytical_max_timeout_ms=analytical_max_timeout_ms,
        analytical_max_concurrency=analytical_max_concurrency,
        lock_timeout_ms=lock_timeout_ms,
        slow_call_threshold_ms=slow_call_threshold_ms,
        otel_enabled=otel_enabled,
        otel_service_name=otel_service_name,
        migration_scripts_roots=migration_scripts_roots,
        cache_enabled=cache_enabled,
        cache_ttl_seconds=cache_ttl_seconds,
        cache_maxsize=cache_maxsize,
        redis_url=redis_url,
        enable_heavy_diagnostics=enable_heavy_diagnostics,
        http_max_body_bytes=http_max_body_bytes,
        http_allowed_origins=http_allowed_origins,
        http_ip_allowlist=http_ip_allowlist,
        http_hsts_max_age=http_hsts_max_age,
        http_trusted_hosts=http_trusted_hosts,
        http_tls_certfile=http_tls_certfile,
        http_tls_keyfile=http_tls_keyfile,
        http_tls_ca_certs=http_tls_ca_certs,
        http_tls_client_cert_required=http_tls_client_cert_required,
        http_request_timeout_seconds=http_request_timeout_seconds,
        shutdown_drain_seconds=shutdown_drain_seconds,
        audit_hmac_key=audit_hmac_key,
        audit_integrity=audit_integrity,
        secrets_backend=secrets_backend,
        session_intent=session_intent,
        dynamic_session_intent=dynamic_session_intent,
    )
