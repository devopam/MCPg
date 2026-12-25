# Changelog

All notable changes to MCPg are documented here. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project
adheres to [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Security

- **CI zizmor bumped from 1.9.0 to 1.33.1, and what the newer rules reported is fixed.** The pin predated zizmor's
  `issue_comment` check (added in 1.31.0), so CI could not see that finding, and `uvx` pins in a `run:` line are not
  tracked by Dependabot. The newer rules reported:
  - `bot-conditions` (high) in `auto-merge-bot-prs.yml`: the job gated on `github.actor`, which is only the last
    account to act on a PR and can be spoofed. It now checks the PR author against an explicit list
    (`dependabot[bot]`, `renovate[bot]`, `github-actions[bot]`) and requires a branch in this repository. It used to
    match any `[bot]` actor; only `dependabot[bot]` has ever opened a PR here. A Dependabot PR that a maintainer last
    touched (for example with "Update branch") now gets auto-merge enabled too, where the actor check skipped it.
  - `cache-poisoning` (high, low confidence) twice in `publish.yml`: `setup-uv` caching is now off in the release
    workflow, so a cache entry written by another run cannot end up in the published artifacts.
  - `superfluous-actions` (informational): `softprops/action-gh-release` is kept on purpose (it is what Scorecard's
    Token-Permissions check recognises, alert #92) and the finding is suppressed on that step with the reason.

### Fixed

- **The nightly ClusterFuzzLite batch fuzzing build works again.** `rpds-py` 2026.12.2 (released 2026-12-24)
  needs Python 3.12 or newer and ships no 3.11 wheel. The fuzz image runs 3.11 and installs with
  `--ignore-requires-python`, so pip picked it, tried to build it from source, and failed because the image has no
  Rust toolchain (`cargo: No such file or directory`); both sanitizer jobs failed on 2026-12-25. The build now installs
  with `-c .clusterfuzzlite/constraints.txt`, which caps `rpds-py` below 2026.12.
- **Automated PR reviewers no longer fail on Dependabot PRs.** The Robin and Qodo PR-Agent workflows ran on every
  Dependabot bump and failed each time (`Input required and not supplied: llm-base-url` for Robin, `OPENAI_KEY not
  set` for Qodo): a Dependabot-triggered run reads the separate "Dependabot secrets" store rather than the repo's
  Actions secrets, so the LLM credentials arrived empty. Both workflows now skip PRs authored by
  `dependabot[bot]` (the alternative is to add the same secrets under the Dependabot secrets tab). Comment-triggered runs (`/review`, `/robin`, …
  by the owner, a member or a collaborator) are unchanged and still work on those PRs. CI-config only; neither
  workflow is a required check. The two workflows' `issue_comment` trigger, which zizmor 1.31+ flags as
  `dangerous-triggers`, is recorded as an accepted risk with an inline `# zizmor: ignore` and its rationale.

## [0.8.6] - 2026-12-07

A follow-up to 0.8.5 that completes the pg_textsearch and pg_turbovec work (GH #381, #382). No tool was removed or
renamed and no default changed. The tool surface grows from 292 to **294** tools with every `MCPG_ALLOW_*` gate on
(296 with `MCPG_DYNAMIC_SESSION_INTENT`), and the default read-only surface from 201 to **203**.

### Added

- **`hybrid_textsearch_vector_search`** (GH #382): Reciprocal Rank Fusion of a pg_textsearch BM25 leg and a pgvector
  leg, with per-leg ranks in the result. Verified on pg_textsearch 1.6.0 with pgvector.
- **`turbovec_recall_at_k`** (GH #381): measures recall@k of a turbovec index against an exact sequential scan, with the
  same `oversample` / `rerank_multiplier` / `search_k` / `probes` arguments, so the effect of tuning can be measured on
  your own data. Rows with no vector are left out of both scans. It warns when the planner did not use an index scan (a
  recall of 1.0 would then be trivial) and reads the `oversample` the queries actually ran with. Verified on
  pg_turbovec 2.16.4. The pgvector tools `vector_search` and `vector_recall_at_k` point to the turbovec equivalents in
  their descriptions; they stay pgvector-only on purpose.
- **`audit_database` categories for pg_textsearch and pg_turbovec** (GH #381, #382). pg_textsearch: library missing from
  `shared_preload_libraries`, INVALID indexes, indexes needing compaction. pg_turbovec: INVALID indexes. Each category is
  omitted when the extension is absent. If a pg_textsearch check cannot run, the category reports it
  (`pg_textsearch:checks_skipped`); if the pg_turbovec index-list probe cannot run, the category is **omitted**, which
  looks the same as the extension being absent. The pg_textsearch compaction check covers only the first 20 BM25
  indexes.
- `Database.is_secondary()`: whether an id names a configured secondary database (the primary answers to `None`,
  `"primary"` and its real database name).

### Changed

- **`get_textsearch_index_stats` and `get_turbovec_index_health` are refused on the primary database when tenant roles
  are configured** (`MCPG_DEFAULT_ROLE`, `MCPG_ALLOWED_ROLES` or `MCPG_OIDC_ROLE_CLAIM`). Both report whole-index figures
  from the extension, which include rows that row-level security hides from a tenant, and the extensions offer no
  per-role variant. A configured secondary database applies no tenant roles and is not refused. The same guard now also
  covers an OIDC role claim for `create_textsearch_index` and `create_turbovec_index`. The 0.8.5 release notes described
  the stats exposure as a limitation; it is now enforced. If you call these two tools from a tenant-role deployment, they
  now return an error.
- CI: `Tests (PG 19)` is a required check on `main`; the PostgreSQL apt key download times out and retries instead of
  hanging; the OSS Scanner image is pinned by digest and tracked by Dependabot.

### Security

- A tenant could previously read whole-index statistics (document counts, tombstone and slot counts) that include rows
  hidden by row-level security, through the two tools above. Fixed as described under Changed.

## [0.8.5] - 2026-12-07

A MINOR-sized content release shipped as a patch, following the 0.8.x practice: two new extension surfaces
(pg_textsearch, pg_turbovec) and a handful of new opt-in settings, with every new default preserving the previous behaviour
(no tool removed or renamed). The tool surface grows from 279 to **292** tools with every `MCPG_ALLOW_*` gate on
(294 with `MCPG_DYNAMIC_SESSION_INTENT`), and the default read-only surface from 191 to **201**.

### Security

- `opentelemetry-*` 1.45.1 → 1.46.1 (GHSA-mf5v-w3w3-f6cg: quadratic-time `traceparent` parsing denial of service).
- Dev-only: `filelock` 4.2.4 → 4.3.3 (30 advisories).
- `psycopg-pool` floor raised to 3.3.2: 3.3.1 swallowed task cancellation raised during the checkout health check.

### Added

- **pg_turbovec support** (GH #381), in the new module `mcpg.pg_turbovec`. Six tools: `get_turbovec_status`,
  `list_turbovec_indexes`, `get_turbovec_index_metadata`, `get_turbovec_index_health`, `turbovec_search` and
  `create_turbovec_index` (DDL). Built and tested against a real pg_turbovec 2.16.4 on PostgreSQL 19.0; the observed
  behaviour is in [docs/pg_turbovec.md](docs/pg_turbovec.md). Findings that shaped the code: no
  `shared_preload_libraries` entry is needed; vector dimensionality must be a multiple of 8 to build an index;
  `turbovec.vector` takes no type modifier; an index serves only the operator that matches its operator class; a NULL
  vector has a NULL distance; the first query on each connection materialises the index and is slow; pgvector `vector` /
  `halfvec` columns are indexed through `(col::real[])::turbovec.vector`; `WITH (graph = true)` is deprecated by the
  extension, so it is not offered. Column types are recognised by the extension that owns them, all extension objects
  are called schema-qualified, and index creation is refused when `MCPG_DEFAULT_ROLE` / `MCPG_ALLOWED_ROLES` is set.
- **`turbovec_search` tuning: `oversample`, `rerank_multiplier`, `search_k`, `probes`**, per call or as server defaults
  `MCPG_TURBOVEC_OVERSAMPLE` / `_RERANK_MULTIPLIER` / `_SEARCH_K` / `_PROBES` (ranges validated against the extension's
  own). On clustered 100k x 64-d test data the extension's default (`oversample = 1`) recalled only about 27% of the true
  top 10 and `oversample = 20` (with `rerank_multiplier = 256` on a flat index) about 97%, with no error either way, so
  the result carries a warning when `oversample` is left at 1 and a `settings_applied` field. Settings are applied with
  `SET LOCAL` inside the query's own read-only transaction and verified not to leak to later calls on the pooled
  connection.
- **pg_textsearch (Tiger Data BM25) support** (GH #382), in the new module `mcpg.pg_textsearch` (`mcpg.textsearch`
  already holds the built-in search tools). Seven tools: `get_textsearch_status`, `list_textsearch_indexes`,
  `get_textsearch_index_metadata`, `get_textsearch_index_stats`, `textsearch_run` (BM25 ranking with an optional tsquery
  filter), `maintain_textsearch_index` (`compact` / `merge` / `spill`) and `create_textsearch_index` (DDL, one plain
  column). Verified against pg_textsearch 1.6.0 on PostgreSQL 19.0; see [docs/pg_textsearch.md](docs/pg_textsearch.md).
  What that testing established: `CREATE EXTENSION` fails unless the library is in `shared_preload_libraries`;
  `text_config` is required; `k1` must be 0.1 to 10 and `b` 0 to 1; multi-column indexes are unsupported; a filter's
  text-search config must equal the index's `text_config` for the planner to use the index (so `textsearch_run` defaults
  to it); scores are negative distances and a seq-scan plan also returns non-matches with score 0 (dropped); statistics
  include rows hidden by row-level security; NULL documents are not indexed; index names must be quoted per part. The
  tools call the extension schema-qualified, run DDL and maintenance probes on the primary, refuse index creation under
  tenant roles, and check that the index covers the given table and column. pg_textsearch and pg_search both register an
  access method named `bm25`, so the tools check for `pg_textsearch` explicitly.
- `pg_textsearch` and `pg_turbovec` are enableable extensions.
- **`MCPG_ALLOWED_FUNCTIONS`: operator-granted functions for `run_select`** (GH #380). A comma-separated list of
  `schema.name` / `schema.*` entries that the SQL-safety validator accepts in addition to its built-in allowlist, so a
  runbook query can call a trusted user-defined function. Entries must be schema-qualified (a user function cannot
  shadow a built-in), system schemas (`pg_*`, `information_schema`) are refused at startup, and queries still run in a
  read-only transaction. Grants match the parsed name parts (quoted case-sensitive or dotted names never match), and
  `pg_*`, `lo_*`, `dblink*`, `set_config` and sequence functions can never be granted, even via `schema.*`. The refusal
  message now names the setting. Default: empty (deny).
- **Connection-pool health check on checkout** (`MCPG_POOL_CHECK_CONNECTIONS`, default `true`; GH #373, #379). The pool
  runs `AsyncConnectionPool.check_connection` before handing a connection to a tool call, so a connection that died with
  the server (for example after a PostgreSQL restart) is discarded and replaced transparently instead of failing the
  first call. Set it to `false` to skip the extra round-trip.

### Changed

- **CI: PostgreSQL 19 is a regular lane on the GA image** (issue #120). `Tests (PG 19)` builds from
  `pgvector/pgvector:pg19` plus PostGIS like PG 14-18 instead of building pgvector from `postgres:19beta1`; the beta
  Dockerfile is removed and the lane is no longer `continue-on-error`. The PG 19 benchmark and smoke scripts use the shared
  image.
- **`pglast` 8.5 → 8.9** (pinned). The SQL-safety kernel only parses and walks the AST, so the upstream printer fixes
  do not change its decisions; the kernel adversarial and fuzz suites pass unchanged.

### Fixed

- **A SQL error no longer breaks later calls with `the pool 'pool-N' is closed`** (GH #377). Any exception, even an
  undefined column, marked the whole pool invalid, so the next call closed and rebuilt it, and overlapping calls closed
  each other's half-built pools. Now only connection-level failures (client-side libpq errors, SQLSTATE class 08,
  `PoolClosed`) invalidate the pool, rebuilding it is serialised by a lock, callers queued behind a failed open share its
  outcome, and `close()` waits for an open in flight.
- **Unknown `database` id errors are actionable** (GH #367). The error lists the valid ids, says when no secondary
  databases are configured (naming `MCPG_SECONDARY_DATABASE_URLS`), and states that a server database name is not an id
  unless configured. The `database` parameter text now says to use an id and that unconfigured names are rejected.
- **CI uses a matching PostgreSQL client.** The PG 14-16 and WarehousePG integration jobs put the matching client first on
  `PATH` (the WarehousePG lane uses the PG 16 client), so dumps no longer contain `SET transaction_timeout`.

### Removed

- **Smithery publishing.** Smithery now rejects server updates (`403: Updating servers has been removed`), which failed the
  `publish-smithery` job on v0.8.4. The job, `packaging/smithery/`, its test, and the README badge/link are removed.

## [0.8.4] - 2026-11-03

A patch release: no tool added, removed or renamed (tool surface unchanged). It carries the `mcp` 2.2.0 security bump, tool-error-message fixes for `mcp` 2.x, and the Cursor Marketplace plugin sources. See [release notes](docs/release-notes-0.8.4.md).

### Added

- **MCP ServerList tutorial badge** next to the existing listing badge in the README
  ([mcp-serverlist.com/mcp/mcpg](https://mcp-serverlist.com/mcp/mcpg); GH #365).
- **Cursor Marketplace plugin sources.** `.cursor-plugin/plugin.json` plus
  `packaging/cursor/mcp.json` package MCPg as a Cursor plugin (`uvx mcpg@X.Y.Z`, DSN
  and access mode as `${VAR}` placeholders). Version is synced by
  `packaging/cursor/sync_plugin_version.py` and guarded by `tests/unit/test_cursor_plugin.py`.
  Submit the public repo at [cursor.com/marketplace/publish](https://cursor.com/marketplace/publish);
  listing is a manual Cursor review, not a publish-workflow step.

### Security

- **`pyasn1` ≥ 0.6.5** (`gcp` extra, via google-auth; GHSA-9m75-vc3g-4x39, GHSA-mm57-4v3p-rchx, GHSA-fm9c-5rcf-2q5p,
  GHSA-2qm8-x737-gmw5: quadratic-time DoS in BER/CER/DER decoding).
- **`mcp` 2.0.0 → 2.2.0** (GHSA-84m7-p3x7-pcfv, CVE-2026-59951: unbounded session accumulation in the StreamableHTTP
  transport). (Dependabot #356)
- **`certifi` ≥ 2026.10.19** (GHSA-6q48-6c7w-9gw2 / PYSEC-2026-4320: bundled emSign roots with compromised
  intermediate CA keys). Floor declared next to `httpx`.
- **OpenTelemetry `api`/`sdk`/`exporter-otlp-proto-http` ≥ 1.45.1** (GHSA-xcq7-p3pf-p88h: unbounded tracestate
  parsing in `opentelemetry-api`).
- **`virtualenv` ≥ 21.14.9** (dev extra; pre-commit's dependency) to clear CVE-2026-113716–113776
  (activation scripts, symlink-following file creation).
- **`filelock` ≥ 4.2.1** (dev; CVE-2026-112940 and Windows ReadWriteLock / oplock GHSAs) and
  **`msgpack` ≥ 1.2.3** (dev; CVE-2026-114613).

### Fixed

- **Tool error messages survive `mcp` 2.2.0.** The SDK now replaces the message of any exception that is not a
  `ToolError` with a generic "Error executing tool <name>". MCPg's own errors (`MCPgError` subclasses, e.g. an
  unconfigured NL→SQL provider that names the env var to set) are re-raised as `ToolError` by the call wrapper, and the
  audit log records their text; the heavy-diagnostics gate raises `ToolError`. Unexpected exceptions keep the SDK's
  generic message. The wrapper reads the `MCPgError` from the exception's `__cause__` or, failing that, its `__context__`
  (CodeRabbit on #356).
- **`run_select` keeps the validator's inner verdict** (GH #364). `Error validating query: <sql>` now includes the
  cause (`Function pg_read_file is not allowed`, …) so mcp 2.x `ToolError` wrapping does not leave the client with
  only the SQL text. Client-session tests cover a disallowed function and an undefined-column error. Disallowed-statement
  messages no longer append `str(stmt)` AST dumps (those can render literal passwords).

### Changed

- **SQL allowlist: `jsonb_exists`, `jsonb_exists_any`, `jsonb_exists_all`.** These are the function spellings of the
  already-allowed jsonb operators `?` / `?|` / `?&` (GH #364).

## [0.8.3] - 2026-10-14

A feature release by content (new tools and opt-in flags, nothing removed or renamed), shipped as a patch per the maintainer's call: the default tool surface only gains five read-only tools, and every new write or admin tool needs an explicit `MCPG_ALLOW_*` flag. See [release notes](docs/release-notes-0.8.3.md).

### Added

- **`ALTER SYSTEM` GUC tools.** `inspect_guc` (read), plus `alter_system`, `alter_system_reset_all` and
  `reload_config` behind unrestricted mode + `MCPG_ALLOW_ALTER_SYSTEM`. Runs on an autocommit connection,
  requires `confirm=true` plus a per-statement `confirmation_token`, and blocks connectivity/preload GUCs and
  settings that run OS commands or hold credentials (`archive_command`, `restore_command`, `primary_conninfo`, …) by
  default (`MCPG_ALTER_SYSTEM_ALLOWLIST` / `MCPG_ALTER_SYSTEM_DENYLIST`). `RESET ALL` enforces that policy on every
  current override, `inspect_guc` redacts secret-bearing values, and the write tools refuse to run under
  `MCPG_DEFAULT_ROLE` / `MCPG_ALLOWED_ROLES`. See `docs/alter-system.md`. (PR #352)
- **TimescaleDB read-only functions are now allowed in the SQL-safety kernel** (#353): `time_bucket`, `time_bucket_gapfill`,
  `first`/`last`, `locf`, `interpolate`, `histogram`, the `hypertable_*_size` / `*_compression_stats` / `*_columnstore_stats`
  family, `show_chunks`, `by_range`/`by_hash`, the uuidv7 helpers and `timescaledb_experimental.show_policies`. Mutating
  functions, procedures, `timescaledb_pre/post_restore` and `get_telemetry_report` stay blocked.
- **TimescaleDB tool family** (design: `docs/plans/timescaledb-tools.md`, reference: `docs/timescaledb.md`): reads
  `get_hypertable_stats`, `list_timescale_jobs`, `list_continuous_aggregates`, `get_timescaledb_telemetry_report`;
  additive DDL `add_dimension`, `set_chunk_time_interval`, `add_continuous_aggregate_policy`, `add_reorder_policy` and four
  `remove_*_policy` tools; and, behind the new `MCPG_ALLOW_TIMESCALEDB_ADMIN` flag with a `dry_run` / `confirm` +
  `confirmation_token` flow, `drop_chunks`, `compress_chunk`, `decompress_chunk`, `reorder_chunk`, `merge_chunks`,
  `refresh_continuous_aggregate`, `run_job`, `alter_job`, `delete_job`. Behaviour was verified on TimescaleDB 2.30.2, and a
  new experimental `TimescaleDB` CI job runs the integration tests.

### Security

- **Bumped `pyjwt` to ≥ 2.15.0 (2.15.1 resolved)** to clear the October 2026
  advisory cascade against 2.13.0 — thirteen `PYSEC-2026-414x` findings plus
  `CVE-2026-102275`, all flagged by `pip-audit --strict` and fixed in
  2.14.0 / 2.15.0. 2.15's `PyJWKClient` hardened its JWKS fetch against SSRF
  (own `build_opener`/no-redirect handler instead of the module-level
  `urllib.request.urlopen`); the OIDC verifier uses the stable public API so
  no source change was needed, but the `test_oidc.py` JWKS mock now patches
  pyjwt's `PyJWKClient.fetch_data` boundary rather than urllib internals.

### Changed

- **`pglast` 8.4 → 8.5** (PR #350; `uv.lock` updated). The SQL-safety kernel's adversarial and fuzz suites pass on 8.5.
- **The contract fixtures now enable `MCPG_ALLOW_ALTER_SYSTEM` and `MCPG_ALLOW_TIMESCALEDB_ADMIN`**, so the tool-surface
  snapshot (now 281 tools), annotations and return-shape contracts cover the ALTER SYSTEM and TimescaleDB admin tools.
- **ORM exporters explain why they reject delimited names.** `generate_prisma_schema` and the Drizzle,
  SQLAlchemy, sqlc, Diesel, jOOQ, Ent and Ecto exporters still accept only plain `[A-Za-z_][A-Za-z0-9_]*`
  names (the name becomes an identifier in generated source), but their errors and tool descriptions now
  say so and point at the SQL tools that accept delimited names.

### Fixed

- `docs/tools.md` tool-index heading and the hand-written tool counts (README, tour, user guide) were stale; regenerated.
- **SQL-safety fuzz harness now actually explores the validator.** `sql_safety_fuzzer` decoded its input
  with `ConsumeUnicodeNoSurrogates`, which turns ASCII SQL into garbage code points, so `pglast` rejected
  nearly every input at the first token and coverage never grew. It now decodes bytes directly and ships a
  seed corpus and SQL dictionary (`.clusterfuzzlite/`); a 60 s run goes from `cov: 4` to `cov: 277`. Roadmap 23.1.

### Documentation

- New [`docs/identifier-policy.md`](docs/identifier-policy.md): which names SQL tools accept
  (delimited identifiers via `quote_identifier`) versus the plain-identifier-only sinks and why.
- README "Safe by default" no longer claims identifiers go through a strict regex; `adding-tools.md`
  now recommends `quote_identifier`; the `subscribe_channel` description and a `config.py` comment no
  longer claim plain-identifier-only names.
- `CODE_OF_CONDUCT.md` (Contributor Covenant 2.1) is now linked from the README, `CONTRIBUTING.md` and
  the docs index.

## [0.8.2] - 2026-09-04

### Added

- **`mcpg.identifiers` — one escape-based SQL identifier quoter (`quote_identifier` / `ensure_identifier`).**
  It doubles embedded double quotes (`"` → `""`) so any name PostgreSQL accepts as a *delimited*
  identifier can be spliced safely, and rejects only the values that are not addressable identifiers at
  all: the empty string, an embedded NUL, and names over PostgreSQL's 63-byte limit (which the server
  would silently truncate). It replaces the copy-pasted `[A-Za-z_][A-Za-z0-9_]*` regex that ~20 modules
  each carried, where that regex was doing double duty as both the injection guard *and* (accidentally)
  a blanket ban on every hyphen / space / mixed-case / quoted name. Covered by an adversarial test suite
  (`tests/unit/test_identifiers.py`).

### Fixed

- **Tools rejected valid PostgreSQL object names that need delimited-identifier quoting**
  ([#329](https://github.com/devopam/MCPg/issues/329)). The reported case was `dump_database`: a real
  schema such as `adm-pgbench` failed with `ShellError: invalid schema name: 'adm-pgbench'` before
  `pg_dump` was ever spawned. `pg_dump --schema` takes a *pattern* (psql `\d` rules) — an unquoted
  `*` / `?` / `[` is a wildcard and bare letters fold to lowercase — so each `schemas` entry is now
  encoded as a double-quoted literal pattern (`_encode_schema_pattern`); `copy_table_between_databases`
  encodes its `--table` the same way. The access-mode requirement (`unrestricted` + `MCPG_ALLOW_SHELL`)
  and the `DumpResult` contract are unchanged.

  A sweep fixed the same class of over-restriction across the in-process SQL tools, which now quote
  via `mcpg.identifiers` instead of validating against the plain-identifier allowlist:
  `export_table` / `import_csv` / `import_json` / `import_vectors` (data movement), the pgvector suites
  (`vector_ops`, `vector_tuning`, `rag_efficiency`, `pg_search`, `turboquant`), `textsearch`,
  `composite`, `rls` and `tenancy` / `config` roles (`SET LOCAL ROLE`), `logical_replication`,
  `migrations`, `test_data` / `test_row_factory`, `redis_fdw`, `listen` (LISTEN/NOTIFY channels), and
  `timescaledb` (whose `create_hypertable` / policy calls take the relation as a `regclass` *text*
  argument, so the quoted relation is wrapped in a single-quoted literal with both layers escaped).
  Hyphens, spaces, mixed case, and embedded quotes now work and are safely escaped everywhere; only
  empty / NUL / overlong names are rejected.

  Left deliberately strict, because the name is not being used as a PostgreSQL identifier there:
  the Apache AGE graph tools (`graph`, `graph_projection`, `cypher`, `graph_diagram`), where labels
  follow AGE's own naming rules; the ORM/query-builder code generators (`prisma`, `drizzle`, `diesel`,
  `ecto`, `ent`, `jooq`, `sqlc`, `sqlalchemy_export`), where the name becomes an identifier in generated
  Go/Rust/Elixir/Python source; and SQL/PGQ property-graph names (`pgq`). `textsearch` also keeps the
  strict allowlist for the one value it embeds in a string literal (a `regconfig` name).

## [0.8.1] - 2026-09-01

### Added

- Dev dependencies: `pytest-mock`, `pytest-randomly`, `pytest-socket`, `time-machine`,
  `pytest-rerunfailures`. Of these, only `pytest-randomly` is active today — it auto-enables and
  randomizes test order by default. The other four (`pytest-mock`, `pytest-socket`, `time-machine`,
  `pytest-rerunfailures`) are staged for planned future test-hygiene work and are not yet wired
  into any test: no `mocker` fixture, `time_machine` call, `--reruns`/`@pytest.mark.flaky` usage,
  or `disable_socket`/`socket_enabled` usage exists anywhere in `tests/` as of this writing.

- License enumeration (`pip-licenses`) added to CI as a non-blocking report step.

- `/readyz` readiness endpoint on the HTTP transport — reports 503 when the DB pool can't currently serve
  a connection, distinct from `/healthz`'s liveness-only check. Previously reserved in the auth-exemption
  set but never mounted. Reads `Database.is_connected` (no fresh connection attempted on every poll);
  `create_server` now stashes the primary `Database` on the server object (`server.mcpg_database`,
  alongside the existing `mcpg_settings`/`otel_tracer`/`rate_limiter`) so `build_http_app` can reach it.

- `mcpg.errors.MCPgError`, a common base class every domain-specific exception (`ConfigError`,
  `DatabaseError`, `CursorError`, and 62 others — 65 exception classes across 64 modules in total)
  now subclasses — lets calling code catch "any MCPg-internal error" with one type instead of an
  enumerated list. No existing exception's name, message, or call sites changed. Two of the 65
  (`TenancyError`, `DynamicIntentError`) previously subclassed `ValueError` rather than `Exception`;
  they now subclass both `MCPgError` and `ValueError`, so anything catching them as `ValueError`
  today keeps working.

- Optional `TrustedHostMiddleware` support via `MCPG_HTTP_TRUSTED_HOSTS` (comma-separated), off by
  default, matching the existing `MCPG_HTTP_ALLOWED_ORIGINS` convention.

- `TranslationResult` (NL→SQL) now records `schema_context` — the schema evidence actually sent to the
  model for that translation — so a generated query's provenance is traceable, not just which
  model/provider produced it.

- Circuit breaker (`circuitbreaker`) around each NL→SQL provider's `complete()` call and the OIDC
  discovery-document fetch (`OIDCVerifier._resolve_jwks_url`) — after 5 consecutive failures against a
  degraded vendor/IdP, further calls fail fast for 30s instead of each one separately paying the full
  request timeout. A tripped breaker still surfaces as the module's existing error type (`NL2SQLError` /
  `OIDCError`), never a bare `CircuitBreakerError`, so calling code's exception handling is unaffected.

- Retry with exponential backoff + jitter (`tenacity`) around the same NL→SQL provider calls and OIDC
  discovery fetch, layered *inside* the circuit breaker added above (up to 3 attempts, ~0.1-2s apart) —
  a single dropped connection or transient 5xx is retried transparently instead of surfacing as an
  error. Because retry sits inside the breaker, an exhausted retry cycle counts as exactly one breaker
  failure (not one per retry attempt), and a call that fails twice then succeeds never touches the
  breaker's failure count at all.

### Fixed

- **`auto-merge-bot-prs.yml` could never actually merge a bot PR — it always timed out after ~10
  minutes.** The workflow polled `checks.listForRef` on the PR's head SHA in a loop, waiting for every
  check run to report `completed` before merging. That check-run list includes the workflow's *own*
  currently-running check run, which by definition isn't `completed` while the loop is still polling —
  a self-referential deadlock that guaranteed "N-1 of N complete" forever, until the loop's own 60-attempt
  timeout threw (see PRs #324, #325, #326, all of which timed out this way). Replaced the whole hand-rolled
  wait-then-merge loop with GitHub's native `gh pr merge --squash --auto`, which delegates "wait for the
  branch's *required* status checks, then merge" to GitHub itself — no self-polling, and it correctly
  waits only on branch protection's required-checks list rather than every check run present on the SHA.
  Also made the existing (previously inert) `workflow_dispatch` trigger actually usable by accepting a
  `pr_number` input.
- **`run_select` / `run_select_tuned` fully materialized a query's entire result set into Python
  `dict`/`RowResult` objects before truncating to `max_rows`,** rather than bounding the fetch itself —
  a query without its own `LIMIT` against a large table could build millions of row objects into memory
  before the truncation line ever ran. `SqlDriver.execute_query` / `SafeSqlDriver.execute_query` (and the
  tenancy-role-wrapped execute path) now take an optional `row_limit` parameter and use
  `cursor.fetchmany(row_limit)` instead of `cursor.fetchall()`; both call sites in `query.py` now pass
  `max_rows + 1`. Note the precise scope: `psycopg`'s regular (client-side) cursor already pulls the whole
  result set into libpq's buffer during `cursor.execute()`, so this bounds how many rows are converted to
  Python objects, not the server-side network transfer — a true wire-level bound would need a named
  server-side cursor or an injected `LIMIT`, which is out of scope here (a server-side cursor can't
  support `run_select_tuned`'s `SET LOCAL ...; SELECT ...` two-statement pattern or the SHOW/EXPLAIN/VACUUM
  paths `SafeSqlDriver` also allows).
- **`py.typed` marker was missing despite the `Typing :: Typed` classifier.** Added `src/mcpg/py.typed`
  and verified it ships in the built wheel.
- **`license-files` in `pyproject.toml` pointed at `src/mcpg/_vendor/LICENSE`, which hasn't existed since
  the SQL kernel was de-vendored (ADR-0007).** Removed the stale entry.
- **Broken readiness probe on the `warehousepg-latest` CI lane was
  burning ~6 minutes of dead time on every run.** The lane's readiness
  poll used `docker exec mcpg-db pg_isready -U gpadmin`, but
  `woblerr/warehousepg:7.4.1-WHPG` doesn't ship `pg_isready` on PATH —
  every poll attempt failed with `exec: "pg_isready": executable file
  not found in $PATH`, so the loop could never observe success and
  always waited out its full 90 × 4s = 360s budget regardless of how
  fast the database actually came up. Swapped the probe to `psql`
  against the published port, the same path pytest itself uses —
  identified from real `gh run view` timings (the "Start PostgreSQL"
  step accounted for ~6-6.5 min of the lane's ~9-10 min total vs.
  ~20-30s on every other PG version; the `pytest` step itself was
  already the same duration as any other lane).
- **Seven `except Exception: pass` sites now log at `debug` level with `exc_info=True`** instead of
  swallowing silently — `advisors.py`, `audit.py`, `audit_trail.py` (×3), `listen.py`, `migrations.py`.
  No control flow changed; these were already best-effort/cleanup paths and remain so, now with
  observability into how often they actually fire.
- **Error-logging call sites inside `except` blocks now preserve tracebacks** (`exc_info=True`, added
  to the existing `logger.error`/`logger.warning` calls) where they previously logged only the
  exception's string form and lost the traceback — audited every `logger.error`/`logger.warning` call
  across `src/mcpg` (33 candidate sites), 23 sites fixed across `audit_nl2sql.py` (×2), `cache.py` (×6),
  `cursors.py`, `database.py` (×2), `graph_diagram.py` (×2), `http_runtime.py` (×2), `nl2sql.py` (×3),
  `otel_tracing.py`, `replicas.py` (×3), and `tenancy.py`. The remaining 10 sites were left unchanged:
  one (`listen.py`) already carried `exc_info=True`; nine log about something other than the exception
  just caught, or aren't inside an `except` block at all (e.g. a slow-call warning, an audit-event
  record, an egress notice, a config-collision warning).

### Changed

- **Task 23 (ruff sweep, Parts A-E + Step 11) complete.** `pyproject.toml`'s `[tool.ruff.lint] select`
  list now includes `C90`, `ASYNC`, `C4`, `SIM`, `PTH`, `PYI`, and `FBT` alongside the pre-existing
  `E`/`F`/`I`/`B`/`W`/`N`/`UP`/`RUF`, and `uv run ruff check .` is clean with zero outstanding
  violations across all 7 categories. The `external = ["ASYNC", "C90"]` workaround added mid-sweep (so
  `RUF100` wouldn't flag the mandated per-violation `# noqa` justifications as unused before these
  categories were selected) is removed now that both are enforced; `RUF100` polices those ~113 `noqa`
  comments normally and none are stale. No `[tool.ruff.lint.mccabe]` section was added — `C901`
  findings were measured against ruff's unconfigured default `max-complexity` of 10, corroborated by
  several findings at exactly 11 (`audit_database`, `tenancy._execute_with_role`,
  `data_movement.dump_database`, `http_runtime.build_http_app`) that a higher threshold would have
  missed.

  **418 violations addressed in total:**
  - Part A — 74 mechanical fixes: `PTH` (9), `C4` (1), `SIM` (48), `PYI` (16).
  - Part B — 84 `ASYNC`/`C901` findings individually assessed: `ASYNC` (18, all justified-suppressed —
    each is a pass-through `timeout=` parameter already enforced by a lower layer, e.g. httpx's own
    per-request timeout or `SafeSqlDriver`'s `asyncio.timeout()`); `C901` (66: 7 refactored, 59
    justified-suppressed, including the security-critical `SafeSqlDriver._validate_node`, suppressed
    rather than refactored per its existing adversarial/fuzz-pinning rationale).
  - Parts C+D+E+Step 11 — 260 `FBT` (flake8-boolean-trap) violations, now clean repo-wide: 103 in
    `src/mcpg/tools.py` (Part C — all 43 affected functions are registered MCP tools), 30 in the rest
    of `src/` + `tools/` (Part D), 126 in `tests/` (Part E), and 1 in `benchmarks/`, found only once
    `FBT` was selected repo-wide in Step 11 — a scope gap (`benchmarks/` sat outside every part's glob),
    fixed directly as a trivial single-call-site change.

  Assessed but deliberately left disabled, per the rescoping decision recorded at Task 23's start: `D`
  (2,284 violations, outside the public `tools.py` surface), `ANN` (475, redundant with `mypy --strict`,
  already clean), `TC` (165), `PT` (75, test-only) — baseline counts kept for a possible future pass.

  The substantive code change inside the `FBT` sweep is in the SQL kernel: `force_readonly` is now
  keyword-only across the whole `execute_query` / `_execute_with_connection` override family
  (`sql/driver.py`, `sql/safety.py`, `multidb.py`, `replicas.py`, `tenancy.py`), so a security-relevant
  read-only flag can no longer be passed in the wrong positional slot. **No public MCP tool signature or
  contract snapshot moved anywhere in the sweep** — a `*` marker before each signature's first boolean
  parameter (never reordered) is transparent to pydantic's JSON-Schema derivation, so `tests/contract/`
  passes unmodified throughout and both snapshots (`tool_surface.snapshot.json`,
  `tool_return_shapes.snapshot.json`) regenerate byte-for-byte. Most non-`tools.py` `FBT` hits were
  invisible to the linter itself (`FBT003` fires only on boolean *literals*, never on a boolean
  *variable* forwarded positionally), so an AST arity sweep was used instead — and it caught two
  genuine near-miss bugs the linter alone would have missed: a positionally-mismatched
  `TenantTimeoutSqlDriver` call in `replicas.py` (would have raised `TypeError` at runtime on the
  multi-tenant + timeout path), and the mandatory Part D -> Part E test-fake handoff
  (`tests/unit/_fakes.py`'s three standalone fakes — `FakeDriver`, `FakeRoutingDriver`,
  `FakeParamRoutingDriver` — plus their 5 positional call sites across 4 test files), verified with
  `grep -rn "force_readonly" tests/` before and after so no `TypeError` slipped through.

  **Live FBT breakdown:** of the 157 hits that remained once `tools.py`'s 103 were fixed, 26 were in
  `src/`, 126 in `tests/`, 4 in `tools/` dev scripts, and 1 in `benchmarks/` (the last not discovered
  until Step 11 selected `FBT` repo-wide). Full per-part, per-file detail — the granular
  commit-by-commit narrative this entry summarizes — is preserved in
  `.superpowers/sdd/2026-08-25-audit-remediation/batch-ruff*.md`.
- Pinned `hatchling>=1.26` as the build-system floor (previously unpinned).
- HSTS `max-age` default bumped from 31536000 (1 year) to 63072000 (2 years), OWASP's current
  recommendation — the old value remains the `hstspreload.org` minimum-eligibility floor, not the target.
- NL→SQL providers (`AnthropicProvider`, `OpenAIProvider`, `GeminiProvider`) now reuse one process-wide
  `httpx.AsyncClient` instead of opening `async with httpx.AsyncClient(...)` fresh on every
  `translate_nl_to_sql` call. A new provider instance is still built per call (provider selection can
  vary per-request via `provider=`), so the client lives at module scope rather than on the instance —
  closed via `mcpg.nl2sql.aclose_shared_client()`, wired into `make_lifespan`'s existing shutdown path.
  The OIDC discovery-document fetch similarly moves from a per-fetch client to one held for
  `OIDCVerifier`'s lifetime (`aclose()` closes it); since the verifier is constructed after
  `make_lifespan`'s closure already exists, `build_http_app` wraps the ASGI app's own lifespan to close it
  on shutdown instead. Each avoids paying a fresh TCP/TLS handshake per call/fetch.

### Security

- **Fixed a SQL injection defect in `describe_graph` and `generate_graph_diagram`.** Both read Apache
  AGE vertex/edge label names back from `ag_catalog.ag_label` and interpolated them directly into
  f-string SQL (`FROM "{graph}"."{label}"`) with no identifier validation. Postgres/AGE quoted
  identifiers can contain arbitrary characters, including embedded double quotes, so a label name
  created via a prior `run_cypher` write could carry attacker-controlled SQL into that later
  re-interpolation. Every catalog-derived label name is now identifier-validated
  (`[A-Za-z_][A-Za-z0-9_]*`) before it reaches a generated SQL string or the diagram's Mermaid output;
  an invalid name aborts the call with a `GraphError` instead of being silently used, matching the
  existing `graph_projection` precedent for catalog-derived identifiers. Both tools' backing count/fetch
  queries also now run under `force_readonly=True`, and `describe_graph` gained the same
  `Capability.READ` access-mode gate its sibling read tools (`run_cypher`'s read path,
  `generate_graph_diagram`) already had.
- **BREAKING: rate limiting (`MCPG_RATE_LIMIT_ENABLED`) now defaults to `true`** (previously `false`).
  Set it to `false` explicitly to restore the previous unlimited behavior.
- **BREAKING: the HTTP transport now refuses to start unauthenticated by default.** Previously it started
  anyway and only logged a warning if neither `MCPG_HTTP_AUTH_TOKEN` nor `MCPG_AUTH_MODE=oidc` was set.
  Deployments that relied on the unauthenticated default must now either configure auth or set
  `MCPG_HTTP_ALLOW_UNAUTHENTICATED=true` to explicitly opt back in (loudly logged when set). The default
  `stdio` transport is unaffected.
- **Bumped transitive `pip` 26.1.2 → 26.2.1 (PYSEC-2026-3721).**
  `pip-audit`'s own `pip_api` dependency pulled in a `pip` version with
  a known vulnerability, flagged by the local pre-commit hook's
  dependency audit.
- Added a centralized log-redaction filter (`RedactionFilter`) as a backstop for a log call's message
  or `%`-style arguments reaching a handler without having explicitly redacted a connection string
  first — complements, doesn't replace, the existing per-call-site `obfuscate_password()` discipline.
  Does not cover exception tracebacks attached via `exc_info` (e.g. `logger.exception(...)`) — those
  are rendered separately by `logging.Formatter.formatException()`, which bypasses this filter.

## [0.8.0] - 2026-08-19

### Security

- **Release SBOM + build provenance, and a `CODEOWNERS` file.** Cutting a
  release now generates a **CycloneDX SBOM** (`cyclonedx-bom`, new dev dep)
  for the runtime dependencies and attaches it to the GitHub release, and
  attests **GitHub-native build provenance** (`actions/attest-build-provenance`)
  for the wheel + sdist — complementing the PEP 740 attestations PyPI Trusted
  Publishing already emits. Added `.github/CODEOWNERS` routing the SQL-safety
  kernel, access-mode policy, and CI/release pipeline to the maintainer.
  (Complements the already-landed Actions SHA-pinning, Docker digest pinning,
  Scorecard, CodeQL, and fuzzing.)
- **Pipeline-security tooling: Harden-Runner, zizmor, actionlint.**
  - **StepSecurity Harden-Runner** added (audit/egress-monitoring mode) as the
    first step of every job across all workflows — captures a runtime egress
    baseline so outbound traffic can later be allow-listed (block mode). This
    provides defence against a compromised Action calling home or exfiltrating
    secrets.
  - **zizmor** (`.github/workflows/actions-security.yml`) — static security
    analysis of the Actions workflows (template injection, artifact
    credential persistence, over-broad permissions) → SARIF to the
    code-scanning dashboard.
  - **actionlint** — workflow linter (syntax, expression + shell bugs).
  - Both scanners start in reporting mode (findings surface without blocking),
    matching the Harden-Runner audit rollout; promote to blocking after the
    baseline is triaged.
- **zizmor baseline cleared.** Fixed every finding zizmor flagged on the
  workflows: scoped `id-token: write` from the workflow level down to only the
  five OIDC jobs that use it — PyPI Trusted Publishing (TestPyPI **and** PyPI),
  the MCP-registry login, the build-provenance attestation, and the Pages
  deploy (`excessive-permissions`) — and set `persist-credentials: false` on all
  repo checkouts so a persisted git credential can't be captured in an artifact
  (`artipacked`).
- **zizmor baseline cleared, round 2 — the vendored `pg_turboquant` workflow.**
  `actions-security.yml` invokes zizmor against `.` (repo root), which
  recursively picks up **every** nested `.github/workflows/*.yml`, including
  `scratch/pg_turboquant/.github/workflows/ci.yml` — a first-party PostgreSQL
  extension's own CI config, checked in whole but never actually triggered by
  GitHub Actions (nested `.github` dirs aren't discovered as workflow sources).
  Round 1 missed it; the code-scanning dashboard still showed 12 open
  findings (1 `unpinned-uses`, 6 `excessive-permissions`, 5 `artipacked`)
  against it. Applied the same hardening as round 1 — pinned
  `actions/checkout`, `actions/upload-artifact`, `actions/download-artifact`,
  and `SonarSource/sonarqube-scan-action` to SHAs, added a workspace-level
  `permissions: contents: read`, and `persist-credentials: false` on every
  checkout. Verified clean with the exact same `uvx zizmor@1.9.0` invocation
  CI uses. zizmor now genuinely reports no findings across the whole repo
  tree, not just the top-level workflows.

### Added

- **`server.json` now sets `websiteUrl`** (`https://devopam.github.io/MCPg/`),
  the field the MCP Registry surfaces as the server's homepage link.
- **OpenSSF Best Practices badge** added to the README badge row
  (project [13958](https://www.bestpractices.dev/projects/13958),
  `passing`).
- **Docker MCP Registry submission prep** (roadmap 21.1). Added
  `packaging/docker-mcp-registry/` with a `server.yaml` draft and a
  `generate_tools_json.py` script that derives the registry's `tools.json`
  bypass file (`{name, description, arguments}` — confirmed against real
  registry entries, not MCP-native `inputSchema`) from
  `tests/contract/tool_surface.snapshot.json`, guarded by
  `tests/contract/test_docker_mcp_registry_tools_json.py` so it can't
  drift. The bypass is needed because MCPg requires a live
  `MCPG_DATABASE_URL` to start, which their build sandbox can't supply.
  Confirmed via a local build that `run.env: MCPG_TRANSPORT: stdio`
  cleanly overrides the image's baked-in `streamable-http` default with a
  real `initialize` + `tools/list` smoke test — no `Dockerfile` change
  needed.
- **Docker MCP Registry submission sent** (roadmap 21.2):
  [docker/mcp-registry#4689](https://github.com/docker/mcp-registry/pull/4689).
  Their own validator caught a real, docs-invisible issue: `about.title`
  can't contain the literal substring `MCP` (case-sensitive), so
  `about.title: MCPg` failed — retitled to `PostgreSQL` for that field only
  (the description still says "MCPg" freely). `source.commit` re-pinned to
  `main`'s tip at submission time rather than the stale commit drafted
  alongside 21.1.
- **Dynamic session intent** (roadmap 22, extends 8.8). A sixth
  `MCPG_SESSION_INTENT` preset, `"core"`, built from `about.py`'s curated
  headline tools rather than capability buckets: it narrows a default
  (`read-only`) deployment to 12 tools — the ten headline schema/query
  tools plus the two always-kept introspection tools — down from the
  186-tool read-only default, no new flag needed. On top of it, a new
  opt-in `MCPG_DYNAMIC_SESSION_INTENT` flag lets a session grow its own
  visible tool surface at runtime, without a restart and without
  affecting any other concurrent session: two new always-visible
  meta-tools, `list_session_intents()` and `enable_session_intent(name)`,
  let a session move from its starting intent (`core` by default) up to
  whatever the static `MCPG_SESSION_INTENT` filter already left
  registered. This is a **visibility** filter, not an **authorization**
  boundary — `tools/call` is never filtered by it, and `MCPG_ACCESS_MODE`
  / capability gating remain the real permission boundary, unaffected by
  either layer. Off by default; adds the 2 meta-tools to the maximal
  254-tool ceiling (→ 256) only when enabled. Lives in
  `mcpg.session_intent` and the new `mcpg.dynamic_session_intent`.
  Documented in the user guide's "Dynamic session intent" section.

### Fixed

- **`server.json`'s checked-in version no longer drifts.** It tracked
  a stale release (last hand-bumped at `0.6.8`) because the registry
  publish job only patched a version derived from the tag in the CI
  checkout, never committing it back. Added
  `tools/sync_server_json_version.py` (mirrors the existing `.mcpb`
  bundle sync script) plus `tests/unit/test_server_json.py`, which
  fails CI if the checked-in version stops matching
  `mcpg.__version__` — same guard pattern as `test_mcpb_bundle.py`.
  `docs/release-process.md` §4.2 now lists the sync as an explicit
  release step.

## [0.7.1] - 2026-08-04

### Changed

- **New `.mcpb` bundle icon** (`packaging/mcpb/icon.png`). Replaces the
  previous database-cylinder-plus-wordmark icon with an abstract
  "convergence" mark — several streams meeting at one bright point —
  designed to hold up at the small sizes directory listings actually
  render icons at, without relying on embedded text.

### Security

- **Code-scanning triage (CodeQL + OpenSSF Scorecard).** Removed the
  unused, broken `apisec-scan.yml` workflow (pointed at a demo project
  with no real credentials). Added least-privilege `permissions:` blocks
  to the three `ci.yml` jobs CodeQL flagged
  (`actions/missing-workflow-permissions`) — all three only check out the
  repo and run local commands, so a single top-level `contents: read`
  covers them. Pinned Docker base images (`Dockerfile`,
  `local-postgres.Dockerfile`, `.github/ci-postgres-warehousepg.Dockerfile`,
  `.github/ci-postgres-pg19.Dockerfile`,
  `scratch/pg_turboquant/docker/Dockerfile.dev`) to `@sha256:` content
  digests; `.github/ci-postgres.Dockerfile` is intentionally left
  unpinned (parameterized by `PG_MAJOR` to drive the CI matrix) with a
  comment explaining the exception. Pinned the unversioned
  `pip install huggingface_hub` step in `publish.yml`'s (non-blocking)
  HF-Space-refresh job to `==1.26.0`.
- **Hardened `SqlDriver`'s query-error log line against clear-text secret
  leakage (CodeQL `py/clear-text-logging-sensitive-data`, high severity).**
  `_execute_with_connection`'s exception handler logged the raw `query`
  text verbatim. Root-caused: this is a real, reachable path —
  `mcpg.redis_fdw.create_redis_user_mapping` resolves a real secret from
  the configured secrets backend and interpolates it into a
  `CREATE USER MAPPING ... OPTIONS (password '...')` statement (SQL
  literal syntax, no `=` sign) before calling `execute_query`; if that
  call raises, the literal secret would have reached the log verbatim.
  `obfuscate_password`'s existing DSN-style patterns (`password=...`)
  didn't match this `=`-less SQL-literal form. Added a new
  `obfuscate_password` pattern for bare-keyword SQL literals
  (`password '...'` / `IDENTIFIED BY '...'`) and routed both the logged
  `query` and exception text through `obfuscate_password` in
  `src/mcpg/sql/driver.py`. Regression tests added in
  `tests/unit/test_sql_kernel_obfuscate.py` and
  `tests/unit/test_sql_kernel_driver.py` — confirmed against
  `mcpg.redis_fdw.create_redis_user_mapping`'s actual generated SQL, so
  the pattern match is exact, not assumed. The `test_sql_kernel_driver.py`
  regression test as first committed (WIP commit 038b5dd) never actually
  exercised the fix — it needed two follow-up corrections (a broken mock
  of the async-context-manager protocol that caused a genuine infinite
  loop, then a test-isolation fix for cross-test logger-handler leakage
  from `test_obs_logging.py`) before its redaction assertion could
  genuinely fire; see the fix commit's message for the full root-cause
  trail. Verified redacted end-to-end (`password '****'` present, secret
  absent) as part of a full green `pytest tests/unit tests/contract` run.
- **Fixed an incomplete-redaction bug in the SQL-literal `obfuscate_password`
  pattern added above.** Its literal-body group was a plain `[^']+`, which
  stops at the *first* single quote — but `create_redis_user_mapping`
  escapes an embedded `'` in the secret by doubling it (standard SQL
  string-literal syntax: `password.replace("'", "''")`), so a password
  containing a literal quote (e.g. `it's-a-secret` → `it''s-a-secret`) was
  only partially redacted (`password '****''s-a-secret'` — the real
  password's tail leaked in clear text). Changed the group to
  `(?:[^']|'')*`, which consumes doubled-quote pairs as part of the
  literal so the whole secret is matched; confirmed not vulnerable to
  catastrophic backtracking (the two alternatives never overlap at a
  given position — stress-tested at 50k adversarial chars, ~2ms).
  Regression test added in `tests/unit/test_sql_kernel_obfuscate.py`.
- Reviewed the CodeQL `py/incomplete-url-substring-sanitization` alert on
  `tests/unit/test_secrets.py:234` — a test-only false positive (a
  hardcoded-literal `assert "vault.example.com" in rendered` debug-repr
  check, not a URL-sanitization decision on untrusted input); suppressed
  with an inline `codeql[...]` comment explaining why.
- Bumped the transitive `cryptography` dependency (pulled in via
  `pyjwt[crypto]` / `google-auth`, no direct `pyproject.toml` pin) from
  49.0.0 to 50.0.0, resolving CVE-2026-69247 / GHSA-g6cj-pr64-35w5 (a
  Bleichenbacher timing oracle in PKCS#7 `EnvelopedData` decryption).
  `main`'s branch protection requires the `Security audit (SAST &
  Dependencies)` check (`pip-audit --strict`), which this advisory was
  failing; `uv.lock` only — verified with the same `uv export --no-dev
  --no-emit-project --format requirements-txt` + `pip-audit --strict
  --disable-pip` invocation CI runs, and confirmed no JWT/OIDC test
  regressions (`tests/unit/test_oidc.py`, `test_http_runtime.py`,
  `test_config.py`).

## [0.7.0] - 2026-08-03

### Fixed

- **Friendly error for a missing required tool argument (#287).** Calling
  any tool with a required argument omitted used to leak the MCP SDK's raw
  `pydantic` `ValidationError` dump — including a `For further information
  visit https://errors.pydantic.dev/...` link — to both the MCP client and
  the audit log, e.g. `Error executing tool list_indexes: 1 validation
  error for list_indexesArguments\ntable\n  Field required [type=missing,
  ...]`. This was generic to every tool (the failure happens in the shared
  MCP SDK argument-validation path, not per-tool code).
  `AuditedMCPServer.call_tool` in `src/mcpg/server.py` now detects a
  `pydantic.ValidationError` (directly, or as the SDK's wrapping
  `ToolError.__cause__`/`__context__`) and replaces it with a short,
  actionable message built from `ValidationError.errors()` before it
  reaches the audit log or the client, e.g.
  `list_indexes: table: Field required`. Non-validation tool errors (e.g.
  a plain `ValueError`/`RuntimeError` raised for a business-logic reason)
  are unaffected — only the pydantic-validation-error case is reformatted.
- **`translate_nl_to_sql` now reports its internal LLM call's token usage.**
  The tool makes its own HTTP call to whichever NL→SQL provider is
  configured — independent of and invisible to whatever's driving MCPg over
  MCP — and `TranslationResult` previously reported no token usage for it at
  all, a total blind spot for any external cost accounting (an agent's own
  budget, or a benchmark). Each provider's `.complete()` now returns a
  `ProviderCompletion` (text + `tokens_in`/`tokens_out`) parsed from that
  vendor's usage block (Anthropic `usage.input_tokens`/`output_tokens`,
  OpenAI-compatible `usage.prompt_tokens`/`completion_tokens`, Gemini
  `usageMetadata.promptTokenCount`/`candidatesTokenCount`) instead of
  discarding it; missing/malformed usage defaults to 0 rather than raising.
  Also wires the counts into `audit_nl2sql.py`'s already-existing but
  previously-unused `prompt_tokens`/`completion_tokens` audit columns.
- **`mcpg --demo` now indexes `reviews.customer_id`.** The seed script's own
  comment claimed `order_items` and `reviews` both get "proper FK indexes,"
  but the DDL only ever indexed `reviews.product_id` — a second, unplanted
  unindexed FK alongside the intentionally-planted `orders.customer_id`
  finding (which is untouched).
- **Capped `mcp[cli]` below 2.0** (`>=1.28.1,<2`), as an interim hotfix
  (#290). The upstream `mcp` SDK published a `2.0.0` release that renames
  `mcp.server.fastmcp.FastMCP` to `mcp.server.mcpserver.MCPServer` (and
  restructures the module tree around it) with no back-compat shim — since
  MCPg's dependency spec had no upper bound, a fresh `pip install mcpg`
  started resolving `mcp==2.0.0` and crashing at import
  (`ModuleNotFoundError: No module named 'mcp.server.fastmcp'`) before
  `src/mcpg/server.py` could even start. Pinned the resolved SDK to the
  last compatible 1.x line (`uv.lock` regenerated, resolving
  `mcp==1.28.1`) pending the full migration. **Superseded in this release**
  by the "Migrated to the `mcp` 2.0 SDK" entry below — the `<2` cap no
  longer applies now that the floor has moved to `mcp>=2.0.0`.
- **README "Listed On" Setext-heading rendering bug** on the published
  GitHub Pages site (kramdown/Jekyll, not GitHub.com's cmark renderer): the
  `- **[Glama](...)**` bullet was immediately followed by the `---`
  thematic-break divider with no blank line between them, so kramdown read
  `---` as a Setext heading underline for "Glama" instead of a horizontal
  rule, rendering just that one bullet as an `<h2>` in the theme's large
  heading font. Fixed by inserting the blank line kramdown needs to end the
  list before the divider. A repo-wide grep for the same precondition
  (non-blank line directly followed by a bare `---`/`***`/`___` line,
  excluding legitimate YAML front-matter closes) found no other instances.
- **`asyncio.WindowsSelectorEventLoopPolicy` forward-compat for CPython
  3.14.** CPython 3.14 privatized the class to
  `_WindowsSelectorEventLoopPolicy` (confirmed against typeshed's
  `windows_events.pyi`); the two Windows-only call sites that pin the
  selector policy for psycopg (`__main__.py`, `http_runtime.run_http`) now
  fall back to the private name when the public one is gone, instead of
  raising `AttributeError` at startup on 3.14. Surfaced by `mypy --strict`
  run on Windows (the repo's `python_version = "3.14"` target). Hardened
  per review feedback (#290): the public-name lookup now uses
  `try`/`except (AttributeError, NameError)` rather than
  `getattr(..., default)`, since CPython 3.14's own deprecation shim can
  raise `NameError` reading the removed name — a bare `getattr` with a
  default only swallows `AttributeError` and would have re-raised
  uncaught. Covered by
  `test_run_http_falls_back_to_private_policy_name_when_public_name_raises`.
- **Two Windows-only test bugs**, surfaced while verifying the above on a
  Windows dev box: `test_subprocess_hardening_parses_allowlist_and_limits`
  (and the adjacent relative-path-rejection test) hardcoded POSIX
  `/usr/bin`-style paths that `os.path.isabs` doesn't accept on Windows —
  now anchored via `abspath()` so the assertion holds on either platform.
  `test_run_http_builds_app_and_serves_via_uvicorn`'s fake `uvicorn.run`
  didn't accept the `loop` kwarg that `run_http` has always passed on
  `win32` — now accepts `**kwargs`.

### Changed

- **Migrated to the `mcp` 2.0 SDK.** Lifts the `mcp[cli]<2` cap from the #290
  hotfix. `FastMCP` → `MCPServer`, `AuditedFastMCP` → `AuditedMCPServer`.
  Tenancy's per-request role propagation moved off the removed
  `request_ctx` ambient contextvar onto a `ServerMiddleware` — a
  simplification that makes `current_role` reliably authoritative on every
  transport (previously only guaranteed on stdio). Zero changes to any of
  the 254 tool registration call sites. See
  `docs/plans/mcp-2.0-migration.md` for the full
  rationale.

### Added

- **`MCPG_ELICIT_CONFIRM_WRITES`** (opt-in, default `false`): when set,
  every write/DDL/shell/listen/migrate-tier tool call requires an accepted
  `ctx.elicit()` confirmation before running, for clients that declare
  elicitation support. Centralized in `AuditedMCPServer.call_tool`; no
  per-tool changes.

### Upgrade impact

- **Dependency floor is now `mcp>=2.0.0`.** This is a hard break for any
  deployment pinned to `mcp` 1.x — the 1.x `mcp.server.fastmcp.FastMCP` API
  is gone from the resolved dependency; upgrade `mcp` alongside MCPg.
- **`mcpg.server.AuditedFastMCP` is renamed to `AuditedMCPServer`**, with
  **no backward-compatibility alias**. Anything importing
  `AuditedFastMCP` directly (it was exported in `__all__`) must update the
  import name.

## [0.6.12] - 2026-07-28

### Added

- **`run_analytical_query` — long-running reads on an isolated pool.**
  `run_select` is bounded to a short (~30s) timeout on the shared 5-connection
  pool so an agent can't pin a connection with a runaway query — which made
  genuine analytical queries (large aggregations / joins / window functions)
  infeasible, and `MCPG_STATEMENT_TIMEOUT_MS` didn't help (it moves Postgres's
  `statement_timeout` but not the client-side asyncio cap). The new tool runs a
  read-only SELECT through the **same** allowlist + tenancy/RLS + read-only
  transaction, but on a **dedicated connection pool** isolated from the main
  one, with an **elevated, bounded** timeout — so a slow query can never starve
  the fast-path tools. A per-call `timeout_ms` (clamped to the max) and optional
  `work_mem` are exposed; a `run_select` timeout now points the agent at the
  tool. Boot-time knobs: `MCPG_ENABLE_ANALYTICAL_QUERIES` (default true, gates
  the tool — it's a READ tool, so set false to withdraw it from an anonymous
  read-only deployment), `MCPG_ANALYTICAL_TIMEOUT_MS` (default 120000),
  `MCPG_ANALYTICAL_MAX_TIMEOUT_MS` (600000), `MCPG_ANALYTICAL_MAX_CONCURRENCY`
  (2 — the isolated pool size, which is also the concurrency cap). Primary
  database only for now. Tool surface **253 → 254**.

- **Cache-freshness controls for out-of-band schema changes.** MCPg's read
  cache is invalidated automatically by MCPg's own write/DDL tools, but it
  could serve stale introspection/advisor results for up to
  `MCPG_CACHE_TTL_SECONDS` (default 300s) after a schema change made *outside*
  MCPg (a direct `psql`/migration change, another connection, or a second
  process) — e.g. re-running index/constraint validation after altering a
  foreign key returned the pre-change answer. Two escape hatches:
  - a per-call **`fresh: bool = False`** argument on the introspection/advisor
    reads (`describe_table`, `list_indexes`, `list_constraints`,
    `list_foreign_keys`, `get_compact_schema`, `recommend_indexes`,
    `audit_database`) — bypasses the cache read, re-queries live, and refreshes
    the entry;
  - a new **`clear_cache`** tool — a full flush for a known out-of-band change,
    gated to write-capable modes (not exposed on the read-only surface).

  Tool surface **252 → 253**. `docs/user-guide.md` caching section corrected
  (automatic invalidation covers through-MCPg mutations, not arbitrary
  out-of-band DDL).

### Security

- **Bumped `mcp` SDK ≥ 1.28.1** (from `≥ 1.25.0`) to clear three advisories in
  the resolved `mcp` 1.27.1: CVE-2026-52870 and CVE-2026-52869 (fixed in
  1.27.2) and CVE-2026-59950 (fixed in 1.28.1). No MCPg source change required:
  the tenancy per-request role path (`tenancy._role_from_request` →
  `mcp.server.lowlevel.server.request_ctx` +
  `ServerMessageMetadata.request_context`) is unchanged in 1.28.1, and the full
  unit + contract suite (incl. `test_tenancy.py`, `test_http_runtime.py`)
  passes. `pip-audit --strict` on the resolved runtime deps is clean.

### Changed

- **`run_analytical_query` hardening (follow-up to the feature above).**
  Query timeouts now raise a typed `QueryTimeoutError` (a `QueryError`
  subclass) covering **both** the client-side asyncio wall-clock cap and the
  server-side `statement_timeout` (SQLSTATE 57014) — the `run_select` "retry
  with `run_analytical_query`" hint branches on the type instead of matching
  message text, so it fires reliably (and locale-independently) for the
  Postgres-side timeout it previously missed. The hint is now shown only when
  a runner is actually wired up. `AnalyticalRunner` is injectable via
  `create_server(..., analytical_runner=...)`, and `run_analytical_query` is
  registered only when a runner will back it, so an injected-database setup no
  longer advertises a non-functional tool. `MCPG_ENABLE_ANALYTICAL_QUERIES` is
  the authoritative off-switch — it wins even over an injected runner. Timeout
  detection walks the full `__cause__`/`__context__` exception chain (not just
  the immediate cause), so extra wrapping layers can't hide a timeout. Also
  documents the analytical env vars in the README env-var table, the T3 (DoS)
  threat model, and the scaling pool-overhead budget. No tool-surface change
  (still 254).

- **Bumped `pglast` 7.15 → 8.2** (the SQL-safety kernel's parser). pglast 8
  tracks `libpg_query` 18-latest (PostgreSQL 18 grammar) and now ships type
  hints. No behaviour change for MCPg: the full adversarial + fuzz +
  differential-parity SQL-kernel suites and the PG-grammar characterisation
  tests all pass unchanged. The AST walker's `__slots__` recursion gets a
  targeted `type: ignore` since pglast 8's `Node` base type doesn't declare it
  (the concrete node subclasses still carry their fields there at runtime).

## [0.6.11] - 2026-07-10

### Added

- **`recommend_indexes` now flags unindexed foreign keys.** PostgreSQL indexes
  PRIMARY KEY / UNIQUE columns automatically but *not* foreign keys, so an
  unindexed FK silently forces sequential-scan joins and slow cascading
  UPDATE/DELETE. For each seq-scan-heavy table the advisor now recommends a
  **btree** on any single-column FK that has no covering index (leading the
  type-driven GIN/trigram suggestions). Closes the gap the demo walkthrough
  demonstrates.

### Fixed

- **`mcpg --help` / `-h`** now prints usage instead of dying with a
  `MCPG_DATABASE_URL is required` config error; an unknown argument is
  reported clearly (exit 2) rather than falling through to the same misleading
  message.
- **README HTTP quickstart** pointed clients at `http://localhost:8000`; the
  handler is mounted at `/mcp` (`/sse` for SSE) — corrected so a copy-pasted
  first connection doesn't 404.
- **Stdio startup is no longer silent** — `mcpg` logs one line to stderr
  (`ready on stdio (<mode> mode) — waiting for an MCP client`) so a first-time
  user doesn't think it hung.

### Security

- **Per-request tenancy role now works on `streamable-http` / `sse`.** The
  `X-MCPG-Role` header (and per-request OIDC role claim) was set in a ContextVar
  in the ASGI request task, but FastMCP dispatches tool calls in a long-lived
  per-session task whose context is copied once at session start — so the
  override was silently **pinned to the session's first request**, a
  multi-tenant isolation break (static `MCPG_DEFAULT_ROLE` and stdio were
  unaffected). The middleware now stashes the validated role on the request,
  and the tenancy driver resolves it **per message** from the SDK's request
  context at query time. Regression tests cover the frozen-ContextVar case.
- **Audit log: error text is now redacted.** A DSN embedded in a tool's error
  message (e.g. a secondary/replica/data-movement connection) is run through
  `obfuscate_password` before logging, matching the existing argument
  redaction, so a password can't leak into the audit sink.
- **`EXPLAIN ANALYZE` (`io=True`) now runs read-only.** The only agent-SQL path
  that executed at `force_readonly=False`, reachable in read-only mode, now
  wraps execution in `BEGIN TRANSACTION READ ONLY` like every other path.

## [0.6.10] - 2026-07-09

### Fixed

- **Cross-database read-cache bleed with `MCPG_SECONDARY_DATABASE_URLS`
  (roadmap 13.1).** The process-wide read cache keyed entries by tool +
  arguments + tenant role but **not** by the target `database` selector, so a
  cached read against the primary was served for a secondary with matching
  arguments (and vice-versa) — most visibly, `audit_database(database=…)`
  against a secondary returned the primary's report. The `database` selector is
  now folded into the cache key inside `_cached_call` (normalising `None` /
  `"primary"` to one entry) and threaded from every one of the 70 read tools
  that accept a `database` argument. Added `tests/unit/test_multidb_cache.py`
  as a regression guard.

- **`inner_product` recall advisors reported ~0 recall (pgvector).**
  `vector_recall_at_k`, `recommend_hnsw_ef_search`, and
  `recommend_ivfflat_probes` ranked the ANN side with pgvector's `<#>` operator
  (the *negated* inner product — nearest-first under `ASC`) but the brute-force
  ground-truth side with the `inner_product()` function (*raw* dot product —
  nearest-first under `DESC`). Under one `ASC` ordering the ground truth became
  the k *farthest* rows, collapsing `metric="inner_product"` recall to ~0 and
  wrongly advising an index rebuild. The ground-truth `ORDER BY` direction is
  now metric-correct (`DESC` for `inner_product`); `l2`/`cosine` were always
  right.

- **Redis cache could bleed across a multi-database fleet.** The Redis backend
  keyed entries without any physical-database identity, so a Redis instance
  shared by processes serving *different* databases (all under the `"primary"`
  label) served one database's cached result for another. Keys are now
  namespaced by a credential-free hash of the primary's `host:port/dbname`; a
  same-database fleet still shares correctly.

- **`recommend_index_drops` could recommend dropping a covering index.**
  `idx_tup_fetch == 0` was treated as "returned zero rows, drop it", but
  index-only scans never increment `idx_tup_fetch` — so a heavily-used covering
  index got a `DROP INDEX`. `scan_no_fetch` now also requires `idx_tup_read == 0`
  (the genuine existence-check pattern), leaving covering indexes alone.

- **`open_cursor` could exceed `MCPG_MAX_OPEN_CURSORS` under concurrency.** The
  cap check and the cursor insert happened under two separate lock acquisitions
  with the connection open in between, so concurrent opens all passed the check
  and overshot the cap. Opens are now reserved against the cap under the lock.

- **WarehousePG `check_segment_health` false-alarmed on mirrorless clusters.**
  `mode='n'` (normal for a healthy primary with no mirror) was counted as
  "out of sync". Sync is now only evaluated when the cluster actually has
  mirrors (`role='m'`).

### Changed

- **The primary database is now addressable by its real name (roadmap 13.1).**
  It was registered only under the generic literal id `"primary"` while
  secondaries use their real names, so `database="lookup"` errored even though
  `lookup` *is* the primary. The primary's advertised id is now its real
  database name (derived from the `MCPG_DATABASE_URL` dbname); `list_databases`
  and error messages show it, and `database=<real name>` works. `"primary"` and
  omitting the argument remain accepted aliases.


- **Install docs: per-OS commands + `docker run --name mcpg`.** The
  installation guide's quick-start and Docker sections now carry ready-to-copy
  **Linux/macOS, Windows PowerShell, and Windows Command Prompt** blocks (the
  only per-OS difference is how environment variables are set and the shell's
  line-continuation character), fronted by a one-time translation table. The
  `docker run` examples gain `--name mcpg` so the container is addressable by
  name.

- **De-vendored the SQL-safety kernel (roadmap 18.1).** The formerly-vendored
  `crystaldba/postgres-mcp` `sql/` subpackage (`src/mcpg/_vendor/`) is
  replaced by a first-party `src/mcpg/sql/` package — `allowlist.py` (the
  permitted statement/node/function/extension policy, as data), `safety.py`
  (`SafeSqlDriver`, the `pglast` allowlist validator), and `driver.py`
  (`SqlDriver` / `DbConnPool` / `obfuscate_password`). Behaviour is
  **identical** (proven by a differential parity harness — 0 divergence —
  plus the ported 760-LOC adversarial suite, a fuzz pass, and a
  `/security-review` with no findings); the public seam is unchanged, so no
  tool signatures moved. The kernel is now inside the coverage gate,
  `mypy --strict`, `ruff`, and `bandit` (the vendored code was excluded from
  all four). MCPg now ships no vendored runtime code. Supersedes ADR-0001
  with ADR-0007.

### Added

- **Three more built-in NL→SQL providers (19 → 22).** `translate_nl_to_sql`
  now ships **GLM** (Zhipu AI / Z.ai — `ZAI_API_KEY`, default
  `glm-4.5-flash`), **Doubao** (ByteDance / Volcengine Ark — `ARK_API_KEY`,
  default `doubao-seed-1-6-251015`; the model must be activated in the Ark
  console), and **Sakana Fugu** (`SAKANA_API_KEY`, default `fugu`). Each is
  a one-line entry in the `nl2sql._PROVIDERS` registry; base URLs and key
  env vars were verified against each vendor's own docs.
- **NL→SQL EXPLAIN dry-run pre-flight.** `translate_nl_to_sql` runs a
  non-executing `EXPLAIN` on the generated SQL before returning/executing,
  catching queries that pass the structural allowlist but reference a
  non-existent column/table. A planner rejection surfaces as
  `error="query invalid: …"` (SQL returned, nothing executed); a pre-flight
  timeout degrades to "proceed". Toggle via the `explain_preflight` arg
  (default on).
- **NL→SQL prompt-injection hardening (boundary defence).**
  `translate_nl_to_sql` now fences the user question in
  `<user_request>` … `</user_request>` delimiters and instructs the model
  to treat it as data, refusing any out-of-scope request via a
  `-- MCPG_REFUSED: <reason>` sentinel. The sentinel is detected and
  surfaced as `TranslationResult(refused=True, refusal_reason=…)` with
  empty `sql` — never forwarded to execution. The AST allowlist remains
  the enforcement backstop.
- **Doc-table drift guard.** `tools/generate_doc_tables.py` regenerates
  the `docs/tools.md` tool index and the `docs/architecture.md` module
  map from the single sources of truth (the registered tool surface and
  the package layout), and `tests/contract/test_doc_tables.py` fails CI
  if either doc drifts — so a new tool or module can't ship undocumented.
- **Architecture diagram.** `docs/architecture.md` gains a Mermaid
  layered-request-path diagram (with a prose fallback for the docs site).

### Changed

- **Documentation refresh across the board.** Regenerated the tool index
  (was ~90 tools stale, listed 3 phantom tools) and the module map (was
  ~35 modules short, several mis-named); corrected the NL→SQL provider
  understatement (3 → 19 built-in), stale tool counts (→ 252), Windows
  file path, PG/Python version claims, wrong-on-use recipe params,
  AWS/GCP secrets env vars, and access-mode terminology throughout;
  archived three fully-shipped plans and de-staled the PG 19 status
  table. Added a per-release documentation-validation checklist and an
  actionable quarterly NL→SQL default-model sweep to the release process.
- **`restricted` access mode now permits data writes.** Previously
  `restricted` was functionally identical to `read-only` (reads only —
  the "additional execution constraints" it implied were never
  implemented). It now grants the `WRITE` capability, exposing DML write
  tools (`run_write`, maintenance, query management, etc.) while still
  withholding schema changes (DDL), subprocess/shell, `LISTEN/NOTIFY`,
  and migrations. This makes it the intended **"safe read-write" tier**
  between `read-only` and `unrestricted`. `read-only` (the default) and
  `unrestricted` are unchanged. Operators who set `MCPG_ACCESS_MODE=restricted`
  expecting read-only behaviour should switch to `read-only`.

## [0.6.9] - 2026-07-07

### Added

- **12 more built-in NL→SQL providers + a metadata-driven provider
  registry** — `translate_nl_to_sql` now ships **19** built-in providers.
  The expanded fleet adds **xAI (Grok), GitHub Models, Hugging Face,
  Groq, Mistral, Together, Fireworks, DeepInfra, Cerebras, Nebius,
  SambaNova, and Moonshot (Kimi)** alongside the original seven. Each is
  plug-and-play: set the vendor's conventional API-key env var and it's
  auto-discovered — including the ones that deviate from the
  `<VENDOR>_API_KEY` convention (Hugging Face's `HF_TOKEN`, GitHub's
  `GITHUB_TOKEN`, DeepInfra's `DEEPINFRA_TOKEN`). Internally, all provider
  metadata now lives in a single declarative registry
  (`nl2sql.ProviderSpec` / `_PROVIDERS`) that every lookup table derives
  from, so adding or refreshing a provider — e.g. bumping a default model
  when a vendor retires one — is a one-line data edit, no code change.
  Base URLs and key env vars were verified against each vendor's official
  docs. Local stacks (Ollama, vLLM, LM Studio) stay on the keyless
  `MCPG_NL2SQL_CUSTOM_PROVIDERS` path by design.
- **Four new NL→SQL providers: DeepSeek, Qwen, OpenRouter, and
  Perplexity** — `translate_nl_to_sql` now supports seven providers.
  The new four all speak the OpenAI-compatible chat API, so they reuse
  the existing client with vendor-preset endpoints (one dict entry per
  vendor, no new HTTP code). Enable with the conventional env vars —
  `DEEPSEEK_API_KEY`, `DASHSCOPE_API_KEY` (or `QWEN_API_KEY`),
  `OPENROUTER_API_KEY`, `PERPLEXITY_API_KEY` — exactly like the
  original three; auto-pick preference order keeps anthropic → openai
  → gemini first so existing deployments keep their current default.
  Self-hosted OpenAI-compatible stacks (Ollama, vLLM, LM Studio)
  remain reachable by pointing the `openai` provider's
  `MCPG_NL2SQL_BASE_URL` at them — now documented. Pairs with the
  client-integrations guide: Qwen Code / DeepSeek-driven-client users
  can now run NL→SQL on their own vendor's models.
- **Pluggable NL→SQL providers (`MCPG_NL2SQL_CUSTOM_PROVIDERS`)** — any
  OpenAI-compatible vendor or local model server can be added through
  configuration alone, no code change: comma/newline-separated
  `name=base_url|model` entries (optional `|KEY_ENV_VAR` third segment
  for vendors whose key env var deviates from the `<NAME>_API_KEY`
  convention, e.g. Hugging Face's `HF_TOKEN`). Keyless declarations are
  allowed for loopback endpoints, making local Ollama/vLLM/LM Studio
  first-class; remote endpoints require HTTPS (mirroring the database
  TLS policy). Declared names are callable via `provider=`, listed by
  `get_server_info`, and join auto-pick after the built-ins.

### Changed

- **Version single-sourced** from `src/mcpg/__init__.py` — `pyproject.toml`
  now declares `dynamic = ["version"]` and reads `__version__` via
  hatchling, so a release bumps exactly one line and pip, `mcpg --version`,
  and the MCP `serverInfo` handshake can never disagree.

### Fixed

- **Windows: HTTP transport now connects to Postgres.** Under
  `streamable-http` / `sse` on Windows, uvicorn reinstalled the
  `ProactorEventLoop`, which async psycopg rejects — every database
  connection failed with a 30 s pool timeout. `run_http` now pins the
  `WindowsSelectorEventLoopPolicy` and runs uvicorn on it. stdio was
  unaffected.
- **`serverInfo` reports MCPg's own version.** The MCP `initialize`
  handshake advertised the MCP SDK's version instead of mcpg's; the
  low-level server's version is now pinned to `mcpg.__version__` via the
  `AuditedFastMCP` wrapper.

## [0.6.8] - 2026-07-05

### Added

- **One-click installs for Cursor and VS Code + a client integration
  guide** — README install badges using the official HTTPS deeplink
  endpoints (`cursor.com/install-mcp`, `vscode.dev/redirect`; GitHub
  strips custom URL schemes from READMEs, so the raw `cursor://` /
  `vscode:` forms would render dead). The VS Code install uses a
  masked `promptString` input for the connection URL, so it never
  lands in plain-text settings. New `docs/integrations.md` covers 14
  clients: Cursor, VS Code (GitHub Copilot agent mode), Claude
  Desktop/Code, Windsurf, JetBrains AI Assistant, Cline/Roo, Zed,
  Google Antigravity (+ Gemini CLI), Qwen Code, Perplexity, ChatGPT
  (remote connectors), Microsoft Copilot Studio, Continue, and
  generic HTTP clients — plus an honest "not yet coverable" section
  for Aider (no native MCP support upstream) and DeepSeek (a model
  provider, not a client). Badge payloads are pinned by a unit test
  that decodes them out of both README and docs and asserts
  cross-file consistency.
- **One-click Claude Desktop install (`.mcpb`)** — every release now
  attaches a `mcpg-<version>.mcpb` desktop-extension bundle. It uses
  the MCPB `uv` server type, so the bundle is ~2 kB and works on every
  platform/architecture: Claude Desktop resolves the pinned `mcpg`
  release from PyPI at install time. The connection URL is declared
  `sensitive` (OS-keychain storage) and access mode defaults to
  read-only. Bundle sources live in `packaging/mcpb/`; versions are
  synced from the release tag by the publish workflow (same
  never-goes-stale pattern as `server.json`).
- **Human-readable titles on all 252 tools** — auto-derived from the
  snake_case name with an acronym/product-name table (`run_ddl` →
  "Run DDL", `recommend_ivfflat_probes` → "Recommend IVFFlat probes"),
  filling the one remaining metadata gap for connector-directory
  listings. Explicit per-registration titles still win.
- **Explicit `destructiveHint` on every write-capable tool** — the 67
  write tools are now classified by a curated destructive (18) /
  non-destructive (49) partition instead of relying on the implicit
  MCP default. A contract test requires the partition to cover the
  write surface exactly, so a new write tool cannot ship unclassified.
- **`PRIVACY.md`** — states the self-hosted/no-telemetry posture, the
  single documented external call (`translate_nl_to_sql` → your
  configured LLM provider), and credential-handling guarantees.

### Fixed

- **GitHub Release bodies were always the fallback stub.** The
  release-notes extraction in the publish workflow used an awk range
  pattern whose start line also matched its end pattern (GNU awk
  collapses that to a single line), so every release since the job was
  added shipped "See CHANGELOG.md" instead of the changelog section.
  Replaced with an explicit flag-variable scan; this release is the
  first to exercise it.

## [0.6.7] - 2026-07-03

### Added

- **MCP `ToolAnnotations` on every tool** — all 252 tools now publish
  `readOnlyHint` (185 read-only / 67 write-capable) and `openWorldHint`
  on the wire, derived mechanically from the same READ / WRITE / DDL /
  SHELL / LISTEN capability gates that already enforce access, so a
  moved tool can never ship a stale hint. Clients like Claude Desktop
  use these to decide which calls to auto-approve — MCPg's safety
  classification is now visible to them, not just internal.
  `openWorldHint` is `false` everywhere except `translate_nl_to_sql`
  (the one tool that calls an external LLM API). `destructiveHint` is
  deliberately left unset for write-capable tools: the MCP default
  (true) is the cautious reading. A contract test pins the derivation
  exhaustively: the hinted read-only set must equal the surface
  actually reachable in read-only access mode.
- **Prompt argument descriptions** — all 7 arguments across the 3 MCP
  prompts (`diagnose_slow_query`, `bisect_slow_migration`,
  `review_rls_policy`) now carry wire-visible descriptions.
- **`mcpg --demo` / `mcpg --demo-drop`** (roadmap **17.1**) — one-shot CLI
  commands that seed / remove a small, deterministic, curated e-commerce
  demo dataset (400 customers, 120 products, 3,000 orders, 900 reviews)
  in an `mcpg_demo` schema inside the configured database. The dataset
  plants teaching moments for the pivotal tools — an un-indexed foreign
  key that `analyze_query_plan` / `recommend_indexes` catch, PII-shaped
  columns for `find_sensitive_columns`, a camelCase naming violation for
  `lint_naming_conventions`, review prose for `full_text_search`, and an
  optional pgvector `embedding` column when the extension is installed.
  Safety: the seed is a single transaction, re-seeding refuses rather
  than clobbers, and `--demo-drop` only removes a schema carrying the
  MCPg ownership marker. A captured walkthrough of the pivotal tools
  running against this dataset ships as `docs/demo.md`, generated from
  real runs by `tools/generate_demo_walkthrough.py` and pinned by
  integration tests so it cannot silently go stale.

### Changed

- **Runtime moves to Python 3.14.** The Docker image, CI (`lint`,
  `security`, and the full PG 14-19 + WarehousePG test matrix), and the
  publish workflow all now build/run on Python 3.14 (previously 3.13).
  `pyproject.toml` still declares `requires-python = ">=3.12"` and
  classifies 3.12/3.13/3.14 as supported — this is a change to which
  version *we* build and test with, not a narrowing of what versions
  `pip install mcpg` accepts.

### Fixed

- **Startup warning noise eliminated.** Running MCPg printed a wall of
  benign pydantic `Field name "schema" ... shadows an attribute in
  parent "BaseModel"` warnings on the first `tools/list` call (the
  `mcp` SDK builds a pydantic model from each tool-return dataclass,
  and `schema` — the natural name for "which Postgres schema" — collides
  with a deprecated pydantic v1 shim). The specific message is now
  suppressed at import time; renaming the field would have broken every
  affected tool's JSON output shape. A contract test builds the full
  tool surface and asserts zero shadow warnings leak.
- **TestPyPI smoke-test race in the publish pipeline.** The
  wait-for-indexing step polled TestPyPI's JSON API, which can report a
  release "ready" before the PEP 503 simple index (what `pip install`
  actually reads) catches up — observed on the v0.6.6 release, which
  needed a manual re-run. The step now polls the simple index directly
  and retry-wraps the install.

## [0.6.6] - 2026-07-01

### Added

- **`generate_graph_projection`** — relational → Apache AGE graph-projection
  mapper (roadmap **2.10**). Given a schema (and optional table subset), emits
  the openCypher `CREATE` / `MERGE` statements that project rows→vertices (one
  label per table) and FKs→edges into an AGE graph, reusing
  `introspection.describe_table` + `introspection.list_foreign_keys` and a
  primary-key probe. Emit-for-review, **never executed** (like
  `generate_test_data` / `recommend_redistribute`): `row_limit=0` (default)
  returns a schema-level template plan (one CREATE per label, one MERGE per
  edge type, `$prop` placeholders) reading only the catalog; `row_limit>0`
  also emits concrete per-row statements (values escaped `'`→`''`, NULL
  properties omitted, capped at 1000 rows/table). Tables without a primary key
  still get node CREATEs but their edges are skipped with a warning (they
  can't be reliably `MATCH`ed). AGE presence is an advisory `available` flag —
  statements are emitted regardless. **Caveat surfaced in the tool +
  warnings:** AGE *materializes* the projection (a graph-load, not a virtual
  view); run node statements before edge statements. Read-only; every schema /
  table / graph name is identifier-validated. Typed return → `outputSchema`.
  Lives in `mcpg.graph_projection`; `graph_operations` bucket. Closes the
  roadmap.
- **`retrieve_with_context`** — context-packed hybrid retrieval / "one-shot
  RAG" (roadmap **9.11**). Runs a pgvector k-NN for a caller-supplied query
  vector, then expands each hit **1 hop along foreign keys** — parent rows
  (outbound FKs) and up to `max_related` child rows (inbound, same-schema
  FKs) — and packs each hit plus its related records into one structured
  context object, so an agent gets the matching row *and* its surrounding
  relational context in a single call. Read-only; the embedding column is
  dropped from returned rows. Typed return → `outputSchema`. Lives in
  `mcpg.vector_ops`; `vector_search` bucket. (1-hop only + same-schema
  inbound expansion in this first cut.)
- **`recommend_ivfflat_probes`** — IVFFlat counterpart to
  `recommend_hnsw_ef_search` (roadmap **9.12**). Samples query vectors,
  builds an exact brute-force top-k ground truth, sweeps `ivfflat.probes`
  measuring mean recall@k + p50/p95 latency, and recommends the smallest
  `probes` clearing `target_recall`. Verifies an IVFFlat index exists on the
  column (`has_ivfflat_index=false` with guidance otherwise). Typed return →
  `outputSchema`. Lives in `mcpg.vector_tuner_advanced`; `vector_search` bucket.
- **`analyze_table_bloat`** — live table + index bloat analysis with targeting
  (roadmap **2.7**). Returns per-table **and** per-index estimated bloat %
  (catalog-only estimate by default; precise `pgstattuple` / `pgstatindex`
  mode when the extension is installed, otherwise it falls back to the
  estimate and reports `method="estimate"`), plus per-table dead-tuple %,
  live/dead tuple counts, and byte sizes — sorted worst-first and capped by
  `limit` — so the agent targets VACUUM / REPACK precisely. Read-only;
  `available=false` only on driver failure. Typed return → `outputSchema`.
  Lives in `mcpg.health`; `operations_and_health` bucket.
- **`dry_run_ddl`** — DDL lock / WAL impact dry-run (roadmap **2.8**, DDL-gated).
  Runs a proposed `ALTER TABLE` / non-concurrent `CREATE INDEX` inside a
  transaction under a tight `lock_timeout`, captures the lock modes held
  (`max_lock_mode`, e.g. `AccessExclusiveLock`), wall-clock `duration_ms`, and
  WAL bytes generated (`pg_wal_lsn_diff` delta), then **always rolls back** so
  nothing persists. CONCURRENTLY / non-transactional statements are rejected
  up front as `eligible=false` (reusing the migrations non-transactional
  regex); lock-timeout (SQLSTATE 55P03) and other errors return as structured
  results rather than raising. Honest caveat documented: a *rewriting* DDL
  still does the rewrite work — and holds its lock — before the rollback, so
  the dry-run measures impact by incurring it. Requires `MCPG_ALLOW_DDL`.
  Typed return → `outputSchema`. New `mcpg.ddl_dryrun` module;
  `operations_and_health` bucket.
- **`run_select_tuned`** — heavy read-only SELECT with elevated, bounded
  `work_mem` (roadmap **2.9**). Validates `work_mem` (and optional
  `maintenance_work_mem`) against `^\d+(kB|MB|GB)$` and a hard 2 GiB cap
  (unbounded values are an OOM risk), validates the SQL is read-only via the
  same allowlist as `run_select`, then issues `SET LOCAL work_mem='…'; <sql>`
  in a single read-only transaction so the knob applies to that one statement
  and never leaks back into the pool. `SET LOCAL` is transactional-only, so
  non-transactional maintenance (CREATE INDEX CONCURRENTLY / VACUUM) is out of
  scope. Returns a `QueryResult` like `run_select`. Lives in `mcpg.query`;
  `query_execution` bucket.

### Changed

- **`audit_database` now folds in the sequence-exhaustion (16.1) and
  `postgresql.conf` sanity (16.2) advisors** as two new scorecard
  categories — "Sequence Exhaustion" and "Configuration Settings". The
  comprehensive scan now surfaces sequences nearing their ceiling and
  dangerous / mis-sized GUCs (e.g. `fsync=off`, `maintenance_work_mem` <
  `work_mem`) directly in its top issues + recommendations, without a
  separate `audit_sequences` / `audit_settings` call. Both categories
  degrade gracefully: "Sequence Exhaustion" is omitted entirely when
  `pg_sequences` is unavailable (PG < 10), and either category drops out
  on any driver error rather than breaking the scan. The standalone
  tools remain available unchanged. `audit_database`'s return shape
  (`AuditReport`) is unchanged.
- **`dump_database` gains an optional `schemas` parameter** (roadmap
  **15.11**) to scope a `pg_dump` to specific schemas instead of the whole
  database — one repeatable `--schema=NAME` flag per entry, each validated
  against the existing identifier regex (`ShellError` on a bad name). Purely
  additive: `schemas=None` (the default, and every existing caller) emits no
  `--schema=` flag and is byte-for-byte unchanged. Threaded through the
  `dump_database` tool. Sidesteps schema collisions on restore when the
  source database has schemas the caller doesn't want captured (e.g.
  WarehousePG's built-in `gp_toolkit`), and is generally useful for scoping
  large dumps.

### Fixed

- **WarehousePG/Greenplum MPP-dialect test-fixture portability** (roadmap
  **15.9**, **15.10**), root-caused from real `warehousepg-latest` CI
  failures. (15.9) Six integration-test tables with an independent
  `PRIMARY KEY` plus a separate `UNIQUE` constraint/index (a shape WarehousePG
  rejects — every `UNIQUE`/`PRIMARY KEY` must be a superset of the table's
  distribution key) now append a conditional `DISTRIBUTED REPLICATED` clause
  via new `is_warehousepg` / `distributed_replicated_clause` fixtures in
  `tests/integration/conftest.py` — a no-op on vanilla PostgreSQL. (15.10)
  `test_copy_table_between_databases_round_trips_against_real_pg`'s
  `DROP DATABASE ... WITH (FORCE)` cleanup (PG 13+ syntax, unsupported on
  WarehousePG's older merge-base) now falls back to explicitly terminating
  lingering backends via `pg_terminate_backend` followed by a plain
  `DROP DATABASE`, preserving the original FORCE intent without needing the
  syntax.
- **`cancel_query` / `terminate_backend` could be replica-routed to the
  wrong server.** Both sent their `pg_cancel_backend(pid)` /
  `pg_terminate_backend(pid)` signal with `force_readonly=True`, which
  marks a query "safe to route to a read replica" — but a PID names a
  specific backend process on whichever physical server it lives on, not
  something portable across a replica. With `MCPG_REPLICA_URLS`
  configured, this could silently target the wrong server (a PID not found
  there just returns `succeeded=False`; a coincidentally-matching PID
  would be cancelled/terminated instead, with no error at all). Dropped
  the flag from both calls in `mcpg.liveops` — a PID-targeted admin
  signal is a primary-only action by nature, never eligible for replica
  routing.
- **MCP Registry publish step failing silently on every release since
  0.6.1.** `server.json` (the manifest `mcp-publisher` reads) was checked in
  with a fixed `version: "0.6.1"` at registry launch and never bumped again,
  so every subsequent release re-submitted "0.6.1" and the registry
  correctly rejected it as a duplicate version — while PyPI / GHCR / the
  GitHub Release all kept succeeding, so the failure went unnoticed. The
  `publish-mcp-registry` job now patches `server.json`'s `version` (and
  `packages[].version`) to the release tag before calling `mcp-publisher
  publish`, the same way the sdist/wheel build derives its version from
  `pyproject.toml` rather than a hand-maintained constant — this can't go
  stale again. The checked-in `server.json` is also bumped to `0.6.5` to
  match current state.

- **`Tests (PG warehousepg-latest)` CI lane failing on every run since it
  was added (roadmap 15.8).** The pinned image, `warehousepg/warehousepg:latest`,
  never existed on Docker Hub (confirmed 404 — "repository does not exist");
  the Docker build failed at the very first `FROM` line on every single CI
  run, masked by the matrix entry's `continue-on-error: true`. Repointed
  `.github/ci-postgres-warehousepg.Dockerfile` at the real, actively-published
  `woblerr/warehousepg:7.4.1-WHPG`; switched its env vars from the (unread)
  `POSTGRES_*` names to the `GREENPLUM_*` ones that image's entrypoint
  actually honours; and taught `ci.yml` that this lane's superuser is
  `gpadmin`, not `postgres`, with a longer readiness poll for the slower
  Greenplum-family single-node cluster init. Considered and rejected
  EnterpriseDB's `warehouse-pg-docker` as the base image — it publishes no
  pre-built image and needs an EDB auth token for the RPM build, so it
  can't run in an unauthenticated public CI pipeline. The lane stays
  `continue-on-error: true` — non-gating either way.

## [0.6.5] - 2026-06-30

### Added

- **Container images on GHCR.** The release workflow now builds the
  `Dockerfile` and pushes it to `ghcr.io/devopam/mcpg` on every tagged
  release (`:<version>` + `:latest`), so container users can
  `docker pull ghcr.io/devopam/mcpg:latest` instead of building from
  source. The push runs only after the human-approved PyPI publish
  succeeds, so the image tracks the approved release; it authenticates
  with the built-in `GITHUB_TOKEN` (no new secrets).

- **Multi-database selector with read-only secondaries** (roadmap
  **13.1**). One MCPg server can now serve multiple databases. The
  primary (`MCPG_DATABASE_URL`) stays the default target of every tool;
  additional named, **read-only** secondaries are configured via the new
  `MCPG_SECONDARY_DATABASE_URLS` env var (comma- or newline-separated
  `name=dsn` entries, e.g.
  `analytics=postgresql://…,reporting=postgresql://…`). Every
  read-capable tool gains an optional `database` argument that selects a
  secondary by name; omitting it targets the primary, so the
  primary-only path is unchanged when the var is unset.

  Secondaries are **read-only, enforced at the PostgreSQL level**: every
  query against a secondary runs inside a `BEGIN TRANSACTION READ ONLY`,
  so even a stray write is rejected by Postgres rather than by
  convention. Write / DDL / shell / listen / migrate tools always target
  the primary. A secondary that fails to open at startup is marked
  unavailable but does not abort startup (mirrors the read-replica
  tolerance). Secondary DSNs get the same TLS enforcement as the primary;
  names must be simple identifiers (`[a-z0-9_]+`), unique, and not the
  reserved `primary`.

  New **`list_databases`** READ tool (typed return → `outputSchema`,
  routed to `operations_and_health`) reports every configured database
  id (primary first), which is the primary, each `read_only` flag, and a
  live `SELECT 1` reachability probe + `detail`. New `mcpg.multidb`
  module owns the read-only driver and the discovery shapes. Closes
  13.1.

### Changed

### Fixed

## [0.6.4] - 2026-06-27

### Added

- **`check_pitr_readiness`** — point-in-time recovery readiness
  advisor (`mcpg.pitr`, roadmap **5.3**). Composes
  `get_wal_archive_status` (5.2) with the GUCs that gate PITR
  into one verdict: continuous archiving healthy, `wal_level` >=
  replica, `max_wal_senders` >= 1 (so pg_basebackup can stream a
  base backup), and `full_page_writes` on (torn-page safety in
  replay). Returns a per-gate breakdown (`name` / `ok` /
  `observed` / `remediation`), an overall `ready` verdict, and an
  ordered remediation list for the failing gates. Read-only
  advisor — changes nothing, emits no secrets. Typed return →
  `outputSchema` (manifest floor 193 → 194). Completes §5
  (Backups & DR). Routed to `operations_and_health`.

- **`get_wal_archive_status`** — WAL-archiving health probe
  (`mcpg.wal_archive`, roadmap **5.2**). Reads `pg_stat_archiver`
  + the archive-mode GUCs and returns a one-call verdict on whether
  continuous archiving is healthy. The early-warning signal for a
  failing `archive_command` / `archive_library` (full archive
  volume, bad object-store credentials, network partition), which
  otherwise silently accumulates WAL in `pg_wal/` until the volume
  fills. `healthy` is false when archiving is on and the latest
  attempt failed (the comparison is computed in SQL on the native
  `timestamptz` columns, correct across timezone offsets). The
  `archive_command` string is never echoed (it can carry
  credentials) — only a boolean `archive_command_set`. Read-only;
  never raises. Typed return → emits an `outputSchema` (manifest
  floor 192 → 193). Companion to `read_pg_wal_records` (2.3, WAL
  *records*); this covers the WAL *archive*. Routed to the
  `operations_and_health` bucket.

- **Roadmap-row linkage tooling** (roadmap **14.6**). The PR template
  now prompts for `Advances roadmap row: N.M`, and a new
  `tools/roadmap_linkage.py` parses `docs/feature-shortlist.md` into a
  `{row_id: status}` map so the cited row can be validated at
  review/merge time (`check N.M --open` exits non-zero if the row is
  missing or already ✅; `list` prints every id with its
  shipped/in_progress/open status). The convention is documented in
  `docs/contributing/adding-tools.md` §12a. Makes the previously-implicit
  PR↔roadmap linkage explicit and mechanically checkable.

### Changed

- **`outputSchema` sweep — batch 7 (advisors / ops / data / write
  remainder).** Roadmap **8.6**. 47 tools converted to typed
  frozen-dataclass returns across `advisors`, `data_movement`,
  `config_advisor`, `query`, `workload`, `indexing`,
  `logical_replication`, `composite`, `migrations`, `naming`, `rls`,
  `test_data`, `test_row_factory`, `session_advisor`, `audit_trail`,
  `audit`, `autovacuum`, `cron`, `write`, `schema_diff`,
  `migration_ingestion`, `nl2sql`, `maintenance`. Manifest floor
  145 → 192. `read_autovacuum_priority`'s helper module was hoisted
  to a top-level import (its annotation can't resolve a function-local
  import). `prepare_migration` / `validate_migration_schema` stay
  `dict[str, Any]` — they restructure their result (isoformat the TTL,
  flatten the nested diff) rather than return the dataclass verbatim,
  so they remain documented opaque exceptions. Additive only.

- **`outputSchema` sweep — batch 6 (FDW / extensions family).**
  Roadmap **8.6**. 26 tools across `pg_prewarm`, `turboquant`,
  `redis_fdw` converted to typed frozen-dataclass returns. Manifest
  floor 119 → 145. Optional (`DataClass | None`) returns — like
  list returns — are enveloped by FastMCP into a top-level
  `{"result": ...}`, so the manifest pins the `result` key for those
  (`get_turboquant_last_scan_stats`). Additive only.

- **`outputSchema` sweep — batch 5 (vector / RAG / search family).**
  Roadmap **8.6**. 42 tools across `vector_ops`, `vector_tuning`,
  `vector_tuner_advanced`, `rag_efficiency`, `rag_telemetry`,
  `pg_search`, `textsearch`, `timescaledb` converted to typed
  frozen-dataclass returns. Manifest floor 77 → 119. While converting,
  the now-enforced structured-output schema surfaced a latent
  JSON-safety bug in `detect_vector_outliers`: the `VectorOutlier.zscore`
  field stored `math.inf` for singleton / zero-variance clusters, which
  isn't representable in JSON and the schema rejected. Fixed by typing
  the field `float | None` and emitting the `None` sentinel for the
  infinite case (field name unchanged → no consumer break; `inf` was
  never valid JSON anyway).

- **`outputSchema` sweep — batch 4 (schema-introspection catalogue
  reads).** Roadmap **8.6**. 26 introspection tools converted to typed
  frozen-dataclass returns: `list_schemas`, `list_tables`,
  `describe_table`, `list_indexes`, `list_constraints`,
  `list_foreign_keys`, `list_views`, `list_functions`, `list_triggers`,
  `list_partitions`, `list_roles`, `list_grants`, `list_policies`,
  `list_sequences`, `list_enums`, `list_domains`, `list_composite_types`,
  `list_foreign_data_wrappers`, `list_foreign_servers`,
  `list_foreign_tables`, `list_user_mappings`, `list_publications`,
  `list_subscriptions`, `list_extensions`, `list_available_extensions`,
  `list_generated_columns`. Structured-output manifest floor 51 → 77.
  Additive only (field sets unchanged).

- **`outputSchema` sweep — batch 3 (live-ops / health / catalogue
  reads).** Realises roadmap **8.6**. 18 more tools converted from
  `dict[str, Any]` returns to their typed frozen-dataclass returns,
  so FastMCP auto-derives a JSON `outputSchema` LangChain / LangGraph
  clients can validate against. Tools: `list_locks`,
  `find_blocking_chains`, `walk_blocking_chains`, `read_pg_stat_io`,
  `read_pg_buffercache_summary`, `read_pg_buffercache_relations`,
  `read_pg_wal_records`, `read_pg_wal_stats`, `check_database_health`,
  `read_migration_history`, `list_active_queries`,
  `monitor_index_build`, `verify_connection_encryption`,
  `cancel_query`, `terminate_backend`, `list_cron_jobs`,
  `partman_run_maintenance`, `enable_extension`. The structured-output
  manifest floor in `test_tool_output_schemas.py` rises 33 → 51.
  Additive only — every dataclass field set is unchanged (the
  `slots=True` drop is invisible on the wire), so no consumer breaks.

### Added

- **`recommend_hnsw_ef_search`** — HNSW recall/speed advisor
  (`mcpg.vector_tuner_advanced`). Realises roadmap **9.1**. The
  actionable companion to the existing `analyze_hnsw_recall` (which
  sweeps one caller-supplied query vector and returns a raw curve):
  this one samples `sample_queries` rows (default 10) as query
  vectors, builds an exact brute-force top-k ground truth per query
  (via the pgvector distance *function*, which the planner does not
  route to the ANN index), sweeps `ef_values` (default
  16/32/64/128/256) measuring **mean recall@k + p50/p95 latency** at
  each, and recommends the smallest value clearing `target_recall`
  (default 0.95). Crucially it **verifies an HNSW index actually
  exists** on the column (`has_hnsw_index=false` with guidance
  otherwise) — the single-query tool can't tell a real index from a
  sequential scan and silently reports recall 1.0. The query row is
  excluded from its own results (a vector is its own nearest
  neighbour at distance 0). Returns a typed `HnswRecallRecommendation`
  with a `sweep` of `EfSearchSweepPoint`s. Read-only; routed to the
  `vector_search` bucket. Coexists with `analyze_hnsw_recall` per the
  no-deprecation rule — the raw-curve tool stays untouched. 11 new
  unit tests.

- **Configuration & sizing advisors bundle** (`mcpg.config_advisor`).
  pghero / pgtune coverage — three standalone tools filling the gaps
  `audit_database` doesn't cover. Realises roadmap **§16** (rows
  16.1 + 16.2 + 16.3):

    - **`audit_sequences(warning_pct=80, critical_pct=95)`** (16.1) —
      walks `pg_sequences` for serial / identity / explicit sequences
      nearing their ceiling. Sequence overflow is catastrophic and
      silent until the next `nextval()` raises "reached maximum
      value" — the int4 `serial` ceiling (2³¹-1) is hit far more
      often than operators expect. Lists only at-risk sequences
      (sorted by `used_pct` desc) with absolute `remaining` headroom;
      never-advanced sequences (NULL `last_value`) are counted but
      not flagged. `available=false` on PG < 10. Pure read.

    - **`audit_settings(total_ram_mb=None)`** (16.2) — sanity-sweeps
      `postgresql.conf` via `pg_settings`. Flags dangerous toggles
      (`fsync=off`, `full_page_writes=off`, `autovacuum=off`,
      `synchronous_commit=off`), cross-setting issues
      (`maintenance_work_mem` < `work_mem`, tiny `shared_buffers`,
      low `checkpoint_completion_target`), and — when `total_ram_mb`
      is supplied (PostgreSQL can't see host RAM itself) — RAM-relative
      ratio checks for `shared_buffers` / `effective_cache_size`.
      Memory GUCs are read in bytes via
      `pg_size_bytes(current_setting(...))` so the pg_settings unit
      column never has to be decoded by hand. Each finding carries a
      stable `code` and a one-line `suggestion`. Pure read.

    - **`recommend_postgres_conf(total_ram_mb, cpu_count=4,
      workload='mixed', storage='ssd', max_connections=None)`** (16.3)
      — a pure pgtune-style calculator (no DB connection). Returns
      recommended values for `shared_buffers`, `effective_cache_size`,
      `work_mem`, `maintenance_work_mem`, `wal_buffers`,
      `min_wal_size` / `max_wal_size`, `checkpoint_completion_target`,
      `default_statistics_target`, `random_page_cost`,
      `effective_io_concurrency`, and the parallel-worker knobs
      (which only lift above PG defaults when `cpu_count >= 4`).
      Memory fields are postgres-ready strings; `settings` mirrors
      everything as a flat `{guc: value}` dict for direct rendering.
      Pairs with `audit_settings` — audit first, then size.

  All three classify under the `advisors` bucket. 30 new unit tests.
  Standalone (not `audit_database` categories) by deliberate scope
  choice — folding into that subsystem's bespoke scoring is a clean
  follow-up. Most of pghero's surface (index suggestions, slow
  queries, bloat, replication lag, vacuum stats) is already covered
  by existing tools; these three are the strict net-new gaps.

- **Agent-surface controls bundle** — two related tools touching
  `describe_self` / agent ergonomics. Realises roadmap rows
  **8.8** + **14.4**:

    - **Session-intent surface filter** (`MCPG_SESSION_INTENT`
      env var). At server start, MCPg filters its tool surface to
      the capability buckets that match a declared intent — the
      narrowed surface is structural (tools never reach
      `tools/list`), not policy-checked at call time. Five
      built-in presets: `lookup` (read + observability),
      `migration` (schema + migrations + audit), `vector_rag`
      (catalogue + query + vector / text search + RAG
      telemetry), `monitor` (ops + advisors), `admin` (no
      filter — sentinel value). Raw bucket ids accepted alongside
      presets for combinations the presets don't cover. The
      escape hatch — `describe_self` and `describe_tool` — is
      always kept regardless of intent so the narrowed agent can
      still introspect. Big prompt-injection resilience win: a
      session declared `intent=lookup` literally cannot call
      `drop_database` because `run_ddl` was never registered with
      FastMCP. Lives in `mcpg.session_intent`.

    - **`recommend_headline_tools(lookback_days=7, top_n=6)`** —
      empirical curation of `describe_self`'s per-bucket
      `headline_tools` from `mcpg_audit.events`. Reads
      `status = 'success'` events over the configured window,
      ranks by call count per bucket, and reports `recommended`
      tuples alongside `newcomers` (recommended but not in the
      current hand-curated list) and `departures` (currently
      headlined but not in the recommendation). Reviewable
      recommendation, NOT an auto-applied override — operators
      decide whether to update the curated tuples. Returns
      `audit_table_present=False` with a diagnostic when the
      audit subsystem is off. Lives in `mcpg.headline_curator`;
      routed to the `observability` bucket alongside
      `analyze_session_cost`.

  Combined: 30 new unit tests, one new env var
  (`MCPG_SESSION_INTENT`), one new bucket override, snapshots
  regenerated. Bundled per the "fewer review cycles for related
  work" rule.

- **Logical replication management writes bundle** — four DDL-gated
  tools that close the loop on the existing `list_publications` /
  `list_subscriptions` read surface. Realises roadmap row **2.1**:

    - **`create_publication(name, all_tables=False, tables=())`** —
      emits `CREATE PUBLICATION … FOR ALL TABLES` or
      `… FOR TABLE …` with each schema-qualified table validated +
      quoted via the same `_pg_quote_ident` helper used elsewhere.
      Rejects names that don't match the unquoted-identifier regex
      so SQL injection through the publication name is impossible.

    - **`drop_publication(name, if_exists=False, cascade=False)`** —
      symmetric DROP with the standard `IF EXISTS` / `CASCADE`
      modifiers.

    - **`create_subscription(name, connection_string, publications,
      enabled=True, copy_data=True, create_slot=True, slot_name=None,
      synchronous_commit=None)`** — full WITH-clause grammar.
      `connection_string` is single-quote-doubled (libpq DSNs can
      contain `'` legitimately) and is **never echoed back**: the
      result's `__repr__` redacts the `CONNECTION '…'` literal so
      DSN credentials don't leak into logs or accidental
      `print(result)`. `synchronous_commit` is validated against
      `{on, off, local, remote_write, remote_apply}` before reaching
      SQL.

    - **`drop_subscription(name, if_exists=False)`** — plain DROP;
      the caller pairs it with `ALTER SUBSCRIPTION … DISABLE` (via
      `run_ddl`) when needed.

  All four require `MCPG_ACCESS_MODE=unrestricted` +
  `MCPG_ALLOW_DDL=true`, raise the typed `LogicalReplicationError`
  on validation / driver failure, and clear the read cache on
  success so the matching `list_*` tools see the new state
  immediately.

- **PG 19 characterisation tests bundle** — defensive coverage that
  closes audit rows **#16 + #17 + #20** under roadmap row **3.4**:

    - **`tests/contract/test_pg19_sql_characterisation.py`** — feeds
      every SQL string MCPg's PG 19 modules emit through
      `pglast.parse_sql` (libpg_query bindings). Two catalogues:
      `_PARSE_OK_CATALOGUE` is the set that **must** parse on the
      pinned pglast (catalogue SELECTs, `pg_enable_data_checksums()`,
      version probes); `_PARSE_FAIL_CATALOGUE` pins PG 19-only
      grammar (`REPACK`, `MERGE PARTITIONS`, `SPLIT PARTITION`,
      `WAIT FOR LSN`, `GRAPH_TABLE`) to the exact token pglast 7.x
      trips on so the day pglast picks up PG 19's parser source the
      test flips and we move the entry to the OK catalogue. A
      coverage guard ensures every PG 19 module gets at least one
      entry — a new module without a characterisation pin trips CI
      loudly. Today's mocked-driver unit suites can't catch a typo'd
      catalogue identifier (`pg_state_lock` for `pg_stat_lock`); this
      file is the cheapest gate that does.

    - **`stats_reset` propagation through `pg19_stats` reads** —
      `read_pg_stat_lock` and `read_pg_stat_recovery` (both PG 19
      views) now select `stats_reset::text` and surface it on
      `LockStatRow` / `RecoveryStatRow` with a `None` default. PG 19
      added the column to every `pg_stat_*` view that didn't already
      have it; the no-deprecation rule says we surface it so callers
      can tell "no contention" from "counters were just reset". Two
      new unit tests pin the propagation; the contract test pins the
      SQL substring against the module source.

    - **`docs/postgres-fdw-pushdown.md`** — characterisation of how
      PG 19 widens `postgres_fdw` pushdown (array operators, extended
      statistics, MERGE), the operator-managed setup recipe MCPg
      supports today, and the return conditions for a dedicated FDW
      tool surface. MCPg ships no FDW-specific tool today; the doc
      explains why and what would change that.

- **Agent-ergonomics bundle** — two related M-effort tools that
  together make agentic deployments cheaper to run. Realises roadmap
  rows **8.1** + **8.7**:

    - **`generate_test_row_for(schema, table)`** — produces ONE
      realistic test row designed to insert cleanly against the
      catalogue as it stands today. Sibling of the existing
      `generate_test_data` (bulk synthetic INSERTs that ignore FKs)
      and `seed_table_with_sample_data` (bulk + execute); this one
      is for the shadow-migration workflow where a single row that
      actually inserts matters more than volume. Heuristic order
      per column: identity / `GENERATED ALWAYS` columns are skipped
      (server fills them in); FK columns sample one existing row
      from the referenced table so composite FKs stay consistent;
      column-name patterns produce realistic values
      (`*_email` → `user_N@example.com`, `*_url` →
      `https://example.com/r/N`, `*_at` → recent timestamp,
      `*_phone` / `country_code` / `currency_code` / `ip_address` /
      `first_name` / etc.); type-driven synthesis is the
      fallthrough. Returns a `GeneratedTestRow` with `insert_sql`
      (single ready-to-execute INSERT) and a per-column
      `ColumnFill` carrying the chosen heuristic so reviewers see
      the decision trail. Lives in `mcpg.test_row_factory`; routed
      to the `data_movement` bucket alongside the bulk siblings.

    - **`analyze_session_cost(lookback_minutes=60, hot_threshold=10)`** —
      reads `mcpg_audit.events` and surfaces hot-path
      inefficiencies before they cost real tokens. Two finding
      classes: `redundant_listing` (catalogue-listing tools called
      > threshold → suggests `get_compact_schema`) and
      `hot_repeated_call` (any other tool called > threshold →
      suggests conversation-memory caching). Returns
      `audit_table_present=False` with a clear diagnostic when the
      audit subsystem is off, distinguishing it from an idle
      session (which gets an `idle_session` finding). Lookback
      lands as a bound parameter via `make_interval(mins => %s)` —
      no f-string composition. Lives in `mcpg.session_advisor`;
      routed to the `observability` bucket alongside
      `describe_tool`.

  Combined: 37 new unit tests, two new bucket overrides, snapshots
  regenerated. The two tools share the agent-ergonomics theme but
  no code — bundled per the "fewer review cycles for related work"
  rule.

- **`warehousepg-latest` CI lane** — adds a new matrix entry to the
  CI `test` job that runs the full suite against a community
  WarehousePG (Greenplum-derived MPP) image. Lives alongside the
  existing PG 14-19 lanes; uses `.github/ci-postgres-warehousepg.Dockerfile`
  to pull the upstream image.

  Gated `continue-on-error: true` (via `experimental: true` on the
  matrix entry) so a missing image tag / upstream outage doesn't
  block the main suite while the community image landscape
  stabilises. The lane is the characterisation-test surface for the
  whole `mcpg.warehousepg.*` family — it catches SQL syntax that
  passes unit tests against mocked drivers but breaks on the real
  parser. **Realises roadmap row 15.8 — closes section §15 in
  full.**

  Postgres client tooling install is skipped for the WarehousePG
  lane (WarehousePG is wire-compatible with libpq; the runner's
  default `psql` works) and the Dockerfile branch in the test job
  is updated alongside the existing PG 19 special-case.

- **WarehousePG advisors bundle** — two MPP-aware analysis tools.
  Both gate on the 15.1 status probe; on vanilla PG return
  `available=false` cleanly. Realises roadmap rows **15.6 + 15.7**
  (Bundle B — advisors):

    - **`analyze_mpp_query_plan(sql)`** — runs `EXPLAIN (ANALYZE,
      FORMAT JSON)` (via `mcpg.query.explain_query(io=True)`, so
      writes / DDL stay rejected) and rolls up MPP-specific facts:
      slice count, motion-node inventory (`Redistribute` /
      `Broadcast` / `Gather`), per-motion senders/receivers/rows.
      `redistribute_count > 0` flags "data isn't co-located with the
      join key" — the canonical signal an agent should suggest a
      key redistribution. Returns `available=false` on EXPLAIN
      failure with the underlying error message. (15.6)
    - **`recommend_redistribute(schema, table)`** — distribution-key
      advisor. Reads the current `gp_distribution_policy`, then
      `pg_stats.n_distinct` for every column on the table, ranks
      candidates by approximate distinct count (translating
      negative encoded fractions to absolute estimates using
      `reltuples`), and flags a rewrite when the current key has
      < `segment_count * 10` distinct values AND a better candidate
      exists. Returns a ready-to-review `ALTER TABLE … SET WITH
      (REORGANIZE=TRUE) DISTRIBUTED BY (…)` statement — **never
      executes DDL itself**. Skips RANDOM and REPLICATED tables
      (no key to optimize). (15.7)

  Bucket overrides: `analyze_mpp_query_plan` → `query_execution`;
  `recommend_redistribute` → `advisors`. Driver errors on either
  data probe surface as `available=false` with the actual error in
  `detail`.

- **WarehousePG read introspection bundle** — four read-only tools
  for the MPP-specific catalogue surface. All gate on the 15.1
  status probe; on vanilla PG they return `available=false` with a
  clean diagnostic rather than raising. Realises roadmap rows
  **15.2 + 15.3 + 15.4 + 15.5** (Bundle A — read introspection):

    - **`list_distribution_policies(schema=None)`** — joins
      `gp_distribution_policy` + `pg_class` + `pg_attribute` to
      surface per-table `method` (`HASH` / `RANDOM` / `REPLICATED`),
      `distribution_columns` (in catalog order for composite hash
      keys), and `num_segments`. Big agentic win for "is my data
      co-located with my joins" diagnosis on MPP workloads. (15.2)
    - **`check_segment_health()`** — walks `gp_segment_configuration`
      and rolls up per-segment `status` ('u' = up), `mode` ('s' =
      sync / 'n' = not-in-sync / 'c' = changetracking), and
      `role` vs `preferred_role` (post-failover detection).
      Top-level `unhealthy_count` + `out_of_sync_count` let agents
      branch without walking the segments array. (15.3)
    - **`describe_ao_table(schema, table)`** — reads `pg_appendonly`
      for AO / AO-CO storage metadata: row vs column orientation,
      compression type / level, block size, checksum. Returns
      `is_ao=false` cleanly for regular heap tables. (15.4)
    - **`list_resource_groups()`** — reads `gp_toolkit.gp_resgroup_status`
      for `concurrency`, `cpu_max_percent`, `cpu_weight`,
      `memory_limit`, `memory_shared_quota`, plus live `num_running`
      / `num_queueing`. Pairs with `analyze_workload` for
      "where's my workload time going" diagnosis. (15.5)

  All four live in `mcpg.warehousepg`. Bucket overrides:
  introspection tools classified under `schema_introspection`;
  health/ops tools under `operations_and_health`. Driver errors on
  the data query surface as `available=false` with the actual error
  in `detail`. Pure read-only; no caller-supplied identifiers in
  identifier slots.

- **`get_warehousepg_status` MCP tool** — gating status probe for
  the new `mcpg.warehousepg.*` family. Detects whether the connected
  server is a WarehousePG (Greenplum-derived MPP) cluster by
  combining TWO signals that must agree:

    1. **Version banner** — `SELECT version()` mentions `WarehousePG`
       or `Greenplum` (case-insensitive; legacy Greenplum branding
       honoured for compatibility).
    2. **Catalog presence** — `pg_catalog.gp_segment_configuration`
       view exists (probed via `to_regclass()` to avoid permission
       errors from segment-table SELECTs).

  When both agree, surfaces `coordinator_role` (`coordinator` on
  modern WarehousePG, `master` on legacy Greenplum), `segment_count`
  (primary segments only, excludes mirrors + coordinator), and
  `mirroring` (`True` when ≥1 mirror exists). On vanilla PG returns
  `available=False` cleanly so the rest of the `mcpg.warehousepg.*`
  family can stay inert without raising.

  Lives in `mcpg.warehousepg`. Classified under `operations_and_health`.
  Read-only; never raises — driver failures surface as
  `available=False` with the actual error in `detail`. Realises
  roadmap row 15.1 (gating prerequisite for sub-items 15.2-15.8).

- **`translate_nl_to_sql` advertises PG 19 SQL constructs in its
  system prompt when the connected server actually supports them.**
  Probes `current_setting('server_version_num')` once per
  translation; on PG 19+ the prompt grows a block describing:

    - `GROUP BY ALL` — emit instead of repeating non-aggregate
      column lists when grouping is exhaustive (the real win — the
      LLM will produce shorter, more readable queries).
    - Temporal `UPDATE` (`FOR PORTION OF`) — mentioned for context
      only; the hard read-only rule still forbids `UPDATE` in any
      form.
    - `ON CONFLICT DO SELECT` — same, only valid inside `INSERT`,
      forbidden here.

  Probe failures (driver error, version unparseable, empty rows)
  fall back to the conservative pre-PG-19 prompt — losing the
  shortcut is preferable to emitting syntax the server rejects.
  Realises sub-item #18 of roadmap row 2.5 (the PG 19 PR-10 small-
  tools batch) — **completes the entire 2.5 batch**.

- **`list_grants` gains a `pg_get_acl()` ACL string on PG 19+.**
  PG 19 introduces `pg_get_acl(classid, objid, objsubid)` — the
  canonical aclitem array (`{user=privs/grantor, …}`) the catalog
  stores natively and `\dp` displays. `list_grants` now invokes it
  alongside the portable `information_schema.table_privileges`
  query and attaches the returned string to every emitted
  `GrantInfo.acl`. On PG ≤ 18 (no such function) the call's
  exception is swallowed and `acl` stays `None` — the
  information_schema rows still surface unchanged, so existing
  consumers see no behaviour change.

  The new field gives agents access to the privilege-flag form
  (`r` SELECT, `w` UPDATE, `a` INSERT, `d` DELETE, `D` TRUNCATE,
  `x` REFERENCES, `t` TRIGGER, with `*` suffix for `WITH GRANT
  OPTION`) without reverse-engineering the information_schema
  view's one-row-per-(grantee, privilege) shape. Realises sub-item
  #21 of roadmap row 2.5 (the PG 19 PR-10 small-tools batch).

- **`audit_database` gains an `Authentication & Password Hygiene`
  category.** Two new security metrics surface from `pg_authid`:

    - **Role Password Expiration** — counts login roles whose
      `rolvaliduntil` has expired (`CRITICAL`) or expires within the
      next 30 days (`WARNING`). Carries a sample of the affected
      role names plus the canonical `ALTER ROLE … VALID UNTIL`
      remediation.
    - **MD5 Password Hashes (PG 19 deprecated)** — flags login
      roles whose `rolpassword` is still an MD5 hash. PG 19
      deprecates MD5 password auth (still functional, scheduled for
      removal). Suggestion points at the SCRAM-SHA-256 migration
      path: flip `password_encryption = scram-sha-256`, then
      `ALTER ROLE … WITH PASSWORD '…'` per role.

  Both probes read `pg_authid` which requires superuser; when the
  audit role can't read it the category surfaces a clean per-metric
  WARNING ("Could not read pg_authid: …") rather than failing the
  whole audit. CRITICAL on password expiry deducts 25 points from
  the category — enough to pull it below the GOOD threshold on its
  own, since expired passwords block new logins. Realises sub-item
  #13 of roadmap row 2.5 (the PG 19 PR-10 small-tools batch).

- **`read_autovacuum_priority(limit)`** — read-only catalog tool
  that surfaces tables most urgently needing autovacuum, ranked by
  how close their `n_dead_tup` count is to the per-table autovacuum
  threshold (`autovacuum_vacuum_threshold +
  autovacuum_vacuum_scale_factor * reltuples`, honouring per-table
  `reloptions` overrides). Each row carries:

    - `priority` — `overdue` (past the threshold), `watchlist`
      (within 50%), or `borderline` (everything else surfaced).
    - The full inputs: `n_dead_tup`, `n_live_tup`,
      `n_mod_since_analyze`, `n_ins_since_vacuum` (PG 13+),
      `vacuum_threshold`, `analyze_threshold`, `last_autovacuum`,
      `last_autoanalyze`, `autovacuum_enabled`.
    - `dead_tuple_ratio` / `analyze_ratio` floats for sorting beyond
      the categorical bucket.

  Top-level `overdue_count` lets agents branch without walking the
  list; the count reflects the cluster, not the `limit`-clipped
  output, so pagination can't hide an urgent backlog. Driver
  failures surface as `available=False` (no raise — same convention
  as `mcpg.health`). Lives in `mcpg.autovacuum`. Classified under
  the `operations_and_health` capability bucket. Realises sub-item
  #14 of roadmap row 2.5 (the PG 19 PR-10 small-tools batch).

- **`explain_query` / `analyze_query_plan` gain an `io=true` option**
  for PG 19's extended `EXPLAIN (ANALYZE, BUFFERS)` output. With
  `io=true`, the tools switch from `EXPLAIN (FORMAT JSON)` (plan
  only, no execution) to `EXPLAIN (ANALYZE, BUFFERS, TIMING,
  FORMAT JSON)` (executes the query and surfaces real buffer + I/O
  timing per node).

  On `analyze_query_plan`, the rolled-up `QueryPlanAnalysis` gains
  optional fields: `actual_total_time_ms`, `actual_rows`,
  `shared_blocks_read`, `shared_blocks_hit`, `io_read_time_ms`,
  `io_write_time_ms`, plus the PG 19 asynchronous-I/O split as
  `aio_read_blocks` / `aio_write_blocks`. Pre-PG-19 servers don't
  carry the AIO keys in BUFFERS output — those fields stay `None`
  rather than synthesising `0`, so the agent can tell "no AIO
  observations" apart from "zero AIO observations".

  Pairs with the already-shipped `recommend_io_method` (PR #131) to
  close the AIO observability loop end-to-end: the advisor tells
  you which `io_method` to pick, then `analyze_query_plan(io=True)`
  shows what the AIO path actually does on a representative
  workload. Realises roadmap row 2.6.

  **Safety**: `io=True` triggers actual execution. The safety
  allowlist still rejects writes / DDL — the pre-flight validates
  the SQL via `SafeSqlDriver._validate(EXPLAIN (FORMAT JSON) <sql>)`
  before running the ANALYZE variant, so `explain_query(sql='DROP
  TABLE x', io=True)` still raises `QueryError` instead of dropping
  the table. The `io=False` default is unchanged — agents who don't
  opt in pay no execution cost.

- **`describe_tool(name)` MCP tool** — single-tool deep-dive
  introspection for the agent self-recovery loop. Returns the
  registered description, `inputSchema`, `outputSchema`, and bucket
  metadata for one tool by name. Handy when:

    - the transport surfaces `tools/call` but not `tools/list` (some
      MCP clients don't expose the latter as a callable surface);
    - an agent hits a schema-validation error and wants to verify
      one tool's shape without re-walking the full `describe_self`
      payload (which on a maximal-flag server is ~250 tools).

  Unknown names come back with `registered=false` plus a
  `did_you_mean` list — close-match suggestions scored via
  `difflib.get_close_matches` so a single-letter typo like
  `run_sleect` surfaces `run_select` rather than forcing a wider
  catalogue scan. Empty `did_you_mean` distinguishes "typo with
  obvious fix" from "wrong server / wrong universe", which is
  itself the diagnostic.

  Builder lives in `mcpg.tool_introspection`; bucket classification
  reuses `mcpg.about.classify_tool`. Read-only, no DB access.
  Classified under the `observability` capability bucket. Realises
  roadmap row 8.5.

- **`get_server_info` now reports `wal_level` + `effective_wal_level`.**
  PG 19 introduced the runtime-distinct `effective_wal_level` GUC —
  it's what the server is *actually* emitting, which can lag behind
  the configured `wal_level` (post-`ALTER SYSTEM` but pre-reload).
  Surfacing both via `get_server_info` lets agents detect this drift
  at a glance without reaching for the deeper
  `get_logical_replication_status` tool. On PG ≤ 18 (no such GUC)
  `effective_wal_level` returns `None`, distinguishing "not known on
  this server" from "configured to a known value".

  The GUC probe is best-effort: driver errors during the probe leave
  both fields `None` rather than aborting the response, so a
  transiently-flapping connection doesn't break the whole tool.
  `build_server_info` is now async + accepts an optional driver;
  the existing dataclass shape is backward-compatible — the new
  fields default to `None`. Realises sub-item #19 of roadmap row
  2.5 (the PG 19 PR-10 small-tools batch).

- **MCP prompts surface** — three pre-built investigation playbooks
  exposed via the MCP `prompts/list` + `prompts/get` protocol
  primitives:

    - `diagnose_slow_query(sql)` — routes the agent through
      `explain_query`, `analyze_query_plan`, `recommend_indexes`,
      `analyze_workload` in order, then asks for a structured
      root-cause + fix + impact report.
    - `bisect_slow_migration(migration_id, baseline_schema, current_schema)`
      — confirms the migration ran, scopes what changed via
      `compare_schemas`, validates suspects with per-query
      `analyze_query_plan`, and ends with a forward-fix / rollback /
      no-op remediation decision tree.
    - `review_rls_policy(schema, table)` — RLS coverage audit:
      `describe_table` → `list_policies` → `audit_database(category=
      'security')`, with gap analysis against identity-bearing
      columns. Diagnosis-only — proposes `CREATE POLICY` statements
      but never applies them.

  Lives in `mcpg.prompts` (content builders) + `mcpg.tools.
  _register_prompts` (FastMCP wiring). Completes the MCP primitive
  triad alongside the resources surface (PR #157) and the tools
  surface. Contract test (`tests/contract/test_mcp_prompts.py`) pins
  the name + argument-shape manifest so a refactor can't silently
  drop a prompt. Realises roadmap row 8.4.

### Changed

- **outputSchema sweep across the 8 PG 19 modules** — 28 tools
  converted from `dict[str, Any]` returns to typed dataclass
  returns, so every PG 19 tool now exposes a populated MCP
  `outputSchema` for LangChain / LangGraph clients to validate
  against. Modules covered: `pgq` (6 tools), `pg19_runtime` (5),
  `pg19_partitions` (3), `pg19_stats` (4), `pg19_skip_scan` (2),
  `wait_for_lsn` (4), `aio` (2), `repack` (2).

  Per the established sweep playbook (`docs/contributing/adding-tools.md`):
  - Stripped `slots=True` from every dataclass returned to the
    wire — slot descriptors block Pydantic's schema generation.
  - Re-annotated each `@server.tool` handler return type, plus the
    7 nested `_run` helpers used by the `_cached_call` pattern in
    `pgq` / `pg19_stats` / `aio` / `repack`.
  - Removed `asdict(...)` calls; FastMCP serialises the dataclass
    directly. Write tools preserve their `await cache.clear()`
    between the helper call and the bare `return result`.

  List-returning tools (`list_property_graphs`,
  `recommend_skip_scan_indexes`, `read_pg_stat_lock`,
  `read_pg_stat_recovery`) emit FastMCP's `{"result": [...]}`
  envelope — the per-item dataclass fields live under `$defs` in
  the schema. The manifest in `test_tool_output_schemas.py` pins
  the envelope key for these; the field-level snapshot test
  (`test_tool_return_shapes.py`) still pins the per-item fields,
  so a rename / removal trips both tests in concert.

  Realises the second batch of roadmap row **8.6** (PR-13 first
  sweep covered the 5 PG 19 DDL helper tools). Manifest floor
  bumped 5 → 33; remaining ~190 legacy `dict[str, Any]` tools
  follow in further sweep PRs per the same checklist.

  Wire-format note: backward-compatible — FastMCP continues to
  emit the legacy text `content` array alongside the new
  `structuredContent` for every converted tool. Clients reading
  just `content` see no change.

### Phase 3 — PG 19 readiness (was staged for the unreleased 0.6.3)

### Added

- **MCP resources** (`mcpg.resources`) — four `mcpg://…` preload-on-connect
  URIs that close the gap between MCPg's tool surface and the MCP
  protocol's resources primitive. Pre-this-PR, the only way an agent
  could learn what MCPg does was to call `describe_self` / `list_tables`
  / `get_compact_schema` as *tools*, burning call budget on
  every session start. The resources surface skips the tool-call wire
  overhead and the per-call context-window cost — an agent reads by
  URI once, caches locally, and uses tool calls only for actual work.

  Surface (all `application/json`):

  - `mcpg://about/index` — full `describe_self`-equivalent payload
  - `mcpg://capabilities/index` — compact bucket list (id + name + summary)
  - `mcpg://capabilities/{bucket_id}` — per-bucket detail (templated)
  - `mcpg://schema/{schema_name}` — compact Markdown schema dump (templated)

  Registered alongside READ tools (resources share the READ gate).
  New contract test `tests/contract/test_mcp_resources.py` pins the
  URI set + variable shape + uniform MIME type. Realises roadmap row
  8.3.

  Wire-format note: existing clients are unaffected — resources are
  a separate MCP primitive from tools, accessed via `read_resource`
  rather than `call_tool`. Tools that emitted the same content
  (`describe_self`, `get_compact_schema`) continue working unchanged.

### Added

- **Tool-bucket usage telemetry** (`mcpg.observability` +
  `mcpg.otel_tracing`) — every `call_tool` invocation now carries
  the capability-bucket label on both observability surfaces, so
  operators can slice tool usage by capability without re-deriving
  the routing from the tool name in PromQL / their tracing backend.
  Realises roadmap row **1.4**.

  Wire-level shape:

  - **Prometheus**: `mcpg_tool_calls_total{tool, bucket, status}` —
    the existing series gained a `bucket` label. Driver:
    `sum by (bucket) (rate(mcpg_tool_calls_total[5m]))` answers
    "which capabilities is this agent actually exercising?"
  - **OpenTelemetry**: every `mcp.call_tool` span gains a
    `mcp.tool.bucket` attribute, so Honeycomb / Tempo / Datadog
    light up bucket-level facets automatically.

  Bucket lookup uses the existing `mcpg.about.classify_tool`
  routing. Tools that don't classify (shouldn't happen on the
  maximal-flag server but defensively) land on the literal
  `"unknown"` label so the label dimension stays
  cardinality-stable.

  Pre-this-change every bucket ordering decision in `describe_self`
  was hand-curated; with this telemetry in place the next iteration
  can drive `headline_tools` selection empirically (roadmap row
  14.4).

  Wire-format note: existing `mcpg_tool_calls_total` queries that
  don't reference `bucket` keep working — PromQL's label-matcher
  semantics treat the new label as a "don't care" dimension. The
  internal `Metrics.record_call` signature gained an optional
  `bucket="unknown"` kwarg; the in-tree call site
  (`server.AuditedFastMCP.call_tool`) passes the classified bucket.



### Added

- **PG 19 benchmark harness** (`scripts/benchmark_pg19.py` +
  `scripts/benchmark_pg19.sh`). Sibling of the existing smoke
  launcher; spins up a fresh PG 19 Beta container and quantifies the
  three measurable-without-restart PG 19 operational wins MCPg
  claims:

    1. **Skip-scan vs dedicated index** — same probe query on a
       composite `(status, created_at)` index (PG 19 skip-scan) vs
       a dedicated `(created_at)` index. Demonstrates PG 19 closing
       the gap to the pre-19 catch-up index.
    2. **REPACK CONCURRENTLY vs VACUUM FULL** — same bloated
       fixture rebuilt both ways; reports wall-clock + lock-mode
       contrast (VACUUM FULL holds ACCESS EXCLUSIVE; REPACK
       CONCURRENTLY doesn't block reads + writes).
    3. **LZ4 vs pglz TOAST** — same compressible payload inserted
       into two tables with explicit per-column `COMPRESSION`,
       compares resulting `pg_table_size` and INSERT throughput.

  Server-side timing throughout (`EXPLAIN (ANALYZE, TIMING)` for
  query probes, `clock_timestamp()` deltas for maintenance ops) so
  the numbers don't include psycopg / network RTT noise. Idempotent:
  drops + recreates a dedicated `mcpg_bench` schema on each run.
  AIO `io_uring` vs `worker` is a `PGC_POSTMASTER` GUC and needs a
  restart — it lives as a manual recipe in
  [`docs/plans/pg19-operations-playbook.md`](docs/plans/pg19-operations-playbook.md)
  rather than the harness. Realises roadmap row 3.3 and the
  GA-day-0 verification milestone in `pg19-readiness.md`.

- **Tool-surface overlap analyser** (`tools/analyse_tool_overlap.py`).
  Scans the snapshotted MCPg tool catalogue (now 223 tools after the
  Phase 3 sprint) for pairs likely to confuse an LLM picker — similar
  names, overlapping descriptions, near-identical input schemas.
  Output is a Markdown report ranked by a hand-tuned suspicion score
  (SequenceMatcher on names + Jaccard / containment on description
  stems + shared verb-noun + identical required-params), ready for
  a reviewer to triage. Deterministic, no API key required, runs in
  seconds against the checked-in snapshot — recovered from
  `claude/tool-overlap-sweep` (originally landed 2026-06-18) and
  rebased onto current `main`.

  Run with `python tools/analyse_tool_overlap.py > docs/reviews/tool-overlap-report.md`.
  Pairs with similarity ≥ 0.70 / Jaccard ≥ 0.45 surface; tune the
  module-level constants if signal-to-noise drifts as the catalogue
  grows.

### Changed

- **`Tests (PG 19)` CI step now succeeds gracefully when the pgdg
  apt repo hasn't yet republished `postgresql-client-19`.** Probes
  `apt-cache show` before installing; emits a workflow
  `::warning::` instead of a fatal exit when the package is
  missing. The matrix entry is already `continue-on-error: true`
  so the *job* never blocked merge, but the *step* failure was
  emitting a check-run-failed webhook on every push to every
  open PR (~15 unnecessary notifications per day during Phase 3).
  This change stops the noise at the step level without changing
  the matrix-entry semantics — once the package is republished
  the install runs normally. Realises roadmap row 14.1.

### Added

- **PG 19 `WAIT FOR LSN` + read-your-writes advisor** (`mcpg.wait_for_lsn`).
  Four new tools that turn the "read your own writes from a hot
  standby" pattern into a one-call primitive. `get_wait_for_lsn_status`
  is the version probe + standby detection (never raises).
  `get_current_wal_lsn` returns the primary write LSN or the standby
  replay LSN — the natural pairing for the RYW workflow. `wait_for_lsn`
  issues `WAIT FOR LSN '<lsn>' TIMEOUT <ms>` with strict
  `^[0-9A-Fa-f]+/[0-9A-Fa-f]+$` LSN validation up-front (the grammar
  can't parameter-bind LSN literals, so we validate then embed
  verbatim). `recommend_read_your_writes` is the advisor — combines
  server role + replay lag + version into a structured recommendation
  with reason codes `primary_no_wait_needed`, `standby_no_lag`,
  `standby_lag_unknown`, `standby_with_lag`, `standby_pg18_or_older`,
  `unavailable`.

  PR-7 of the PG 19 Phase 3 plan (PO matrix row #7, PO score 22).
  All four tools route to the `operations_and_health` capability
  bucket next to the existing replication / replica advisors.

  Per the no-deprecation rule, the poll-loop pattern stays valid on
  PG ≤ 18 — `get_wait_for_lsn_status` and `recommend_read_your_writes`
  both point at it; `wait_for_lsn` raises `WaitForLsnError` on older
  servers with the same fallback in the message. The wait surface
  also reports `timed_out=true` instead of raising when PG's own
  TIMEOUT fires; timeout detection is SQLSTATE-57014-based for
  locale-independence, and the advisor uses a single atomic
  SELECT so a transient recovery-state probe can't mis-classify a
  standby as a primary.

- **PG 19 skip-scan-aware index advisor** (`mcpg.pg19_skip_scan`). Two
  new tools that expose PG 19's B-tree skip-scan optimisation as an
  actionable advisor. `get_skip_scan_status` is the version probe
  (never raises). `recommend_skip_scan_indexes` walks `pg_index`
  joined to `pg_stats` for composite B-tree indexes whose leading
  column has a low NDV — those are the ones PG 19's skip-scan
  unlocks for queries that filter only on trailing columns. Each
  candidate's `rationale` flags the dedicated single-column indexes
  on the trailing columns as review candidates for
  `recommend_index_drops`.

  PR-8 of the PG 19 Phase 3 plan (PO matrix row #9, PO score 20).
  Both tools route to the existing `advisors` capability bucket
  next to `recommend_indexes` / `recommend_index_drops`.

  Per the no-deprecation rule, the existing `recommend_indexes` and
  `recommend_index_drops` keep working on every supported PG version
  with the same shape and reason codes. On PG ≤ 18 the new advisor
  returns an empty list; `get_skip_scan_status` points at the
  standard "add a dedicated single-column index" fallback. Advances
  #120.

- **Structured MCP tool outputs** (`outputSchema` on the wire). New
  contract surface for LangChain / LangGraph / typed-state agent
  clients: every tool with a typed return annotation now exposes a
  populated JSON Schema via MCP's `outputSchema` field. FastMCP
  auto-derives the schema from the function's dataclass return type,
  so a LangGraph node can wire its state model directly against the
  tool's output without any hand-coded translation.

  PR-13 (first sweep). Converts the PG 19 DDL helpers family
  (`get_pg19_ddl_status`, `get_role_ddl`, `get_database_ddl`,
  `get_tablespace_ddl`, `validate_check_constraint`) from
  `dict[str, Any]` returns to typed dataclass returns. Drops
  `slots=True` from the affected dataclasses (slot descriptors
  leak into Pydantic's introspection and break schema generation).
  Renames `ValidateCheckConstraintResult.schema` →
  `.table_schema` to avoid Pydantic's reserved-name shadow on
  `BaseModel.schema()`.

  New contract test `tests/contract/test_tool_output_schemas.py`
  pins the per-tool field set + locks in a monotonic-growth floor
  so the manifest never silently shrinks. The
  `docs/contributing/adding-tools.md` skill is updated with the
  typed-return pattern + sweep checklist for the remaining
  ~200 legacy `dict[str, Any]` tools.

  Wire-format note: existing clients reading the `content` array
  continue to work unchanged (FastMCP emits both the legacy text
  payload and the new `structuredContent`). Only the
  `validate_check_constraint` field rename (`schema` →
  `table_schema`) is a breaking shape change — the tool was added
  in #144 yesterday, no external consumers to migrate.

- **Roadmap observation loop.** Extended `docs/feature-shortlist.md`
  with 14 new entries capturing gaps surfaced during the Phase 3
  retrospective: tool-bucket usage telemetry (1.4), PG 19 PR-10
  small-tools batch (2.5), `EXPLAIN ANALYZE (IO)` capture (2.6),
  benchmark harness (3.3), PR-11 characterisation tests (3.4), MCP
  resources (8.3), MCP prompts (8.4), `describe_tool` (8.5),
  remaining `outputSchema` sweep (8.6), session-scope cost advisor
  (8.7), session-intent handshake (8.8), and a new section 14
  covering release engineering / hygiene papercuts (CI noise,
  changelog bloat, sourcery rotation, headline-tool drift, v0.7.0
  release-cut, roadmap-PR linkage). Roadmap intro now documents the
  **observation loop** convention so gaps always land as a numbered
  row, never as a chat-thread orphan.

- **PG 19 operations playbook** (`docs/plans/pg19-operations-playbook.md`).
  Operator-side reference for the PG 19 behaviour changes that
  *aren't* primary MCPg tool surfaces — JIT-off-by-default, LZ4
  TOAST compression, RADIUS removal, `pg_hba.conf` OAuth method,
  MD5 deprecation warnings, per-process log levels, jsonpath
  string functions. Companion to `pg19-readiness.md`, which tracks
  the MCPg-side tool work. PR-12 of the PG 19 Phase 3 plan (docs
  sweep; bundles audit rows #22, #23, plus the JSONpath / JIT /
  LZ4 / RADIUS doc-only entries). Advances #120.

- **PG 19 DDL helpers** (`mcpg.pg19_ddl`). Five new tools that close
  the "validate-and-ship constraints, dump cluster-level DDL without
  pg_dumpall" gap on the agent surface. `validate_check_constraint`
  issues `ALTER TABLE … VALIDATE CONSTRAINT` for a constraint
  originally added with `NOT VALID` — idempotent (returns
  `changed=false` when the constraint is already validated) and
  works on every supported PG version (the SQL has been around
  since 9.x). Three PG 19+ DDL-dump tools wrap the new
  `pg_get_roledef(oid)` / `pg_get_databasedef(oid)` /
  `pg_get_tablespacedef(oid)` SQL functions: `get_role_ddl`,
  `get_database_ddl`, `get_tablespace_ddl`. `get_pg19_ddl_status` is
  the per-function presence probe; never raises.

  PR-9 of the PG 19 Phase 3 plan (bundles PO matrix rows #10 + #11,
  combined PO score 34). The four read tools route to the
  `schema_introspection` capability bucket; `validate_check_constraint`
  sits in `operations_and_health` next to `run_maintenance`.

  Per the no-deprecation rule, the `pg_dumpall --roles-only` /
  `--globals-only` / `--tablespaces-only` shell-out paths stay valid
  on PG ≤ 18 — `get_pg19_ddl_status` returns `available=false` with
  a pointer at the fallback, and the per-object DDL tools raise
  `Pg19DdlError` with the same hint in the message. Advances #120.

  Side win: the return-shape contract test now also recognises
  `mcpg.aio`, `mcpg.pg19_runtime`, `mcpg.pg19_stats`, and
  `mcpg.pg19_ddl` as helper modules, so every Phase 3 PG 19 tool
  contributes its dataclass field set to the snapshot rather than
  appearing as `opaque`.

- **PG 19 partition reorganisation** (`mcpg.pg19_partitions`). Three
  new tools that finally make partition boundaries reshapable without
  the detach / create / copy / attach dance. `get_pg19_partitions_status`
  is the version probe (never raises). `merge_partitions` issues
  `ALTER TABLE … MERGE PARTITIONS (p1, p2, …) INTO new`; reuses the
  existing partition data files. `split_partition` issues
  `ALTER TABLE … SPLIT PARTITION existing INTO (PARTITION new1 FOR
  VALUES …, PARTITION new2 FOR VALUES …)`; takes a list of `{name,
  for_values_clause}` specs because PG's DDL grammar can't
  parameter-bind partition bounds (we quote the `name` identifier;
  the `for_values_clause` is embedded verbatim under the existing
  `Capability.DDL` + `allow_ddl` trust gate, same model as `run_ddl`).

  PR-5 of the PG 19 Phase 3 plan (PO matrix row #4, PO score 23 —
  next-highest after the PR-9 bundle). All three tools route to the
  existing `timeseries_partitioning` capability bucket next to the
  `partman_*` lifecycle.

  Per the no-deprecation rule, the detach / create / attach fallback
  path stays valid on PG ≤ 18 — `get_pg19_partitions_status` returns
  `available=false` with the fallback in `detail`, and both write
  surfaces raise `Pg19PartitionsError` on older servers with the
  same hint in the message. Both writes dispatch through
  `Database.run_unmanaged` (cannot run inside a transaction block,
  same constraint as VACUUM / REPACK). Advances #120.

- **PG 19 runtime toggles** (`mcpg.pg19_runtime`). Five new tools that
  flip cluster-wide settings without a restart — previously
  "plan a maintenance window" tasks. Online checksums:
  `get_data_checksums_status`, `enable_data_checksums`,
  `disable_data_checksums` wrap PG 19's `pg_enable_data_checksums()` /
  `pg_disable_data_checksums()` SQL functions. On-demand logical
  replication: `get_logical_replication_status`,
  `enable_logical_replication_on_demand` flip `wal_level = 'logical'`
  via `ALTER SYSTEM` + `pg_reload_conf()` (PG 19 makes that change
  effective without a restart). The status probe surfaces both the
  configured `wal_level` and the new PG 19 `effective_wal_level`
  preset GUC, so an agent can tell when an `ALTER SYSTEM` has been
  done but a reload is still pending.

  PR-6 of the PG 19 Phase 3 plan (bundles PO matrix rows #6 + #8,
  combined PO score 43 — highest remaining). All five tools route
  to the existing `operations_and_health` capability bucket.

  Per the no-deprecation rule, the offline `pg_checksums` shell-out
  and the documented postgresql.conf-edit-and-restart wal_level path
  stay valid on PG ≤ 18 — both status probes return `available=false`
  with diagnostics pointing at them. Both write surfaces raise
  `Pg19RuntimeError` on older servers with the same fallback guidance
  in the message, and wrap `run_unmanaged` failures preserving
  `__cause__` (consistent with REPACK / AIO). Advances #120.

- **PG 19 lock + recovery analytics** (`mcpg.pg19_stats`). Four new
  read tools: `get_pg19_stats_status` (per-view presence probe; never
  raises), `read_pg_stat_lock` (per-lock-type acquire / wait /
  wait_time counters from the new PG 19 view), `read_pg_stat_recovery`
  (replay LSN + lag + startup state on standbys), and
  `analyze_lock_hotspots` (read-only advisor classifying each lock
  type by wait dominance with stable reason codes:
  `contention_dominant`, `high_wait_time`, `high_wait_count`,
  `low_contention`).

  PR-4 of the PG 19 Phase 3 plan (bundles PO matrix rows #5 + #12,
  combined PO score 38). Routes all four tools to the existing
  `operations_and_health` capability bucket so `describe_self`
  groups them next to `find_blocking_chains` / `walk_blocking_chains` /
  `read_pg_stat_io`. Per the no-deprecation rule, the existing
  `find_blocking_chains` / `list_locks` tools in `mcpg.locks` are
  untouched and the advisor diagnostics on PG ≤ 18 point operators
  at them as the fallback path. Advances #120.

- **PG 19 async-I/O advisor** (`mcpg.aio`). Two new tools:
  `get_aio_status` (version probe + current `io_method` /
  `io_min_workers` / `io_max_workers` GUCs; never raises) and
  `recommend_io_method` (read-only advisor that maps workload
  signals from `pg_stat_database` aggregates to one of `io_uring` /
  `worker` / `sync` with a stable reason code:
  `high_concurrent_read_load`, `bursty_io_with_cache_pressure`,
  `low_io_pressure`, `current_setting_optimal`, or
  `insufficient_stats`).

  PR-3 of the PG 19 Phase 3 plan; the headline differentiator —
  release-blog tagline: "Tell me which `io_method` is right for this
  workload." Emits a `ready_to_run_sql` (`ALTER SYSTEM SET io_method
  = '…';`) only when the recommendation differs from the current
  setting; the advisor never invokes ALTER SYSTEM itself.

  Per the no-deprecation rule, the existing `read_pg_stat_io`
  surface in `mcpg.io_stats` is untouched. Both new tools route to
  the `operations_and_health` capability bucket. Advances #120.

- **PG 19 in-server `REPACK` coverage** (`mcpg.repack`). Two new
  tools: `get_repack_status` (version probe; never raises) and
  `repack_table` (`REPACK <relation> [CONCURRENTLY]`, defaults to
  `concurrently=true`). PR-2 of the PG 19 Phase 3 plan; the
  "online table rebuild without pg_repack — one tool, one
  transaction" release-blog headline. Routes to the existing
  `operations_and_health` capability bucket. Per the no-deprecation
  rule, the pg_repack extension stays on the safe-SQL allowlist for
  PG ≤ 18 operators — `get_repack_status` returns `available=false`
  with a diagnostic pointing at the pg_repack fallback. Advances #120.

- **SQL/PGQ property graph queries coverage** (`mcpg.pgq`). PG 19's
  built-in SQL standard for property-graph queries (`GRAPH_TABLE(...)` /
  `MATCH` patterns) lands as six new MCPg tools, side-by-side with the
  existing AGE-style `graph_operations` bucket:

  - `get_pgq_status` — version probe; never raises. Returns
    `available=false` on PG < 19 with a diagnostic pointing the agent
    at the AGE-style `run_cypher` surface.
  - `list_property_graphs`, `describe_property_graph` — catalog reads
    over `information_schema.sql_property_graphs`. Empty on early Beta
    builds where the view isn't populated yet.
  - `run_pgq` — executes `SELECT ... GRAPH_TABLE` queries. Refuses
    non-SELECT, missing-GRAPH_TABLE, and chained statements at the
    boundary; `max_rows` caps result size.
  - `create_property_graph` — DDL where the tool composes the
    `CREATE PROPERTY GRAPH "schema"."name"` header and the caller
    supplies the `VERTEX TABLES (...)` body (validated to begin with
    that clause and rejected if it contains `;`).
  - `drop_property_graph` — DDL with `IF EXISTS` idempotency.

  New `property_graph_queries` capability bucket in `mcpg.about`. Both
  surfaces (SQL/PGQ on PG 19+; AGE-style Cypher everywhere) coexist —
  agents choose by calling `get_pgq_status` first. PR-1 of the PG 19
  Phase 3 plan; advances #120.

- **PostgreSQL 19 readiness — Phase 1 (CI matrix + Beta scaffold)**.
  PG 19 Beta added as an experimental matrix entry on the test job
  (`continue-on-error: true` until GA — failures don't block PRs).
  Standalone `.github/ci-postgres-pg19.Dockerfile` builds pgvector v0.8.0
  from source on top of `postgres:19beta1` (pgvector doesn't ship a
  `pg19` image tag yet). PostGIS deferred until apt package is published.
  `docs/plans/pg19-readiness.md` carries the per-feature audit matrix
  for Phase 2 (skip-scan indexes, `io_method` advisor, `pg_get_acl`,
  CHECK constraint validation, etc.) — each row becomes a focused
  follow-up PR. Closes Phase 1 of #120.

- **`pg_prewarm` cache-warming coverage** (`mcpg.pg_prewarm`). Eight
  new tools: `get_prewarm_extension_status`,
  `list_prewarmed_relations`, `recommend_prewarm_targets`,
  `prewarm_relation`, `prewarm_recommended`, `schedule_autowarm`,
  `unschedule_autowarm`, `list_autowarm_jobs`.

  The headline advisor — `recommend_prewarm_targets` — inspects
  `pg_stat_user_tables` + `pg_statio_user_tables` for relations whose
  first-query latency would benefit from pg_prewarm. Caps the cumulative
  cost at `shared_buffers_budget_pct` * `shared_buffers` (default 60%)
  so the recommendation never silently exceeds the buffer pool. Ranks
  candidates by miss-volume descending and emits stable reason codes
  (`seq_scan_dominant` / `high_cold_miss_rate` /
  `small_hot_relation_uncached` / `index_in_critical_path`) plus a
  ready-to-run `SELECT pg_prewarm(...)` stub per row.

  `schedule_autowarm` / `unschedule_autowarm` drive a pg_cron-backed
  "warm after restart" loop — the canonical missing piece for DBAs
  running clusters with frequent restarts.

  `pg_prewarm` added to `ENABLEABLE_EXTENSIONS`. New `cache_warming`
  capability bucket in `mcpg.about`. Closes #119.

- **Contributing playbook for new tools**
  (`docs/contributing/adding-tools.md`). Captures the consistent
  end-to-end shape every new MCPg capability follows: module layout,
  identifier validation, tool registration, description conventions
  (the "Returns ..." sentence), naming conventions, capability bucket
  overrides, test patterns, snapshot regen, quality gates, commit
  cadence. Also installed as a `mcpg-add-tool` Claude Code skill.

- **`redis_fdw` cache-and-foreign-data coverage** (`mcpg.redis_fdw`).
  Eight new tools across read + DDL surfaces:
  `list_redis_foreign_servers`, `describe_redis_cache_table`,
  `get_redis_cache_stats`, `recommend_redis_cache_targets`,
  `enable_redis_fdw`, `create_redis_cache_server`,
  `create_redis_user_mapping`, `create_redis_cache_table`.

  The advisor — `recommend_redis_cache_targets` — inspects
  `pg_stat_user_tables` for read-heavy, low-write relations whose
  working set fits comfortably in Redis (defaults: read/write ratio ≥
  10, ≥ 1000 reads, ≤ 1M rows) and emits ready-to-run
  `CREATE FOREIGN TABLE` stubs.

  Security posture:
  - Identifier allowlist on every DDL surface (server / table / user
    / column names).
  - TLS-on by default; refuses `tls=False` against non-loopback Redis
    hosts unless `allow_insecure_tls=True` is set explicitly.
  - `create_redis_user_mapping` never accepts a raw password —
    callers pass `secret_ref`, resolved through `MCPG_SECRETS_BACKEND`.

  New `cache_and_foreign_data` capability bucket in `mcpg.about` so
  `describe_self` advertises the coverage cleanly. `redis_fdw` added
  to `ENABLEABLE_EXTENSIONS`. Closes #118.

## [0.6.2] - 2026-06-17

### Added

- **`mcpg_rag.rerank_events` + `mcpg_rag.efficiency_observations`
  partitioning retrofit**
  (`mcpg.rag_telemetry.migrate_rag_telemetry_to_partitioned`). PR-5
  of the NL→SQL remediation arc. Same partitioning / compression / RLS
  treatment now applied to both RAG telemetry tables. Migration handles
  each table independently — either or both can be absent (telemetry
  never set up).

  Unlike `mcpg_audit.events`, retention defaults **on** (90 days): no
  HMAC chain anchors these tables, so periodic chunk-drops are safe.
  Overrideable via `MCPG_RAG_TELEMETRY_RETENTION_DAYS`. LZ4 column
  compression on the JSONB columns (`extra`, `rerank_lift_curve`) for
  the pg_partman / native paths, gated on `server_version_num >=
  140000` to avoid the PG-13 transaction-abort gotcha that PR #109
  fixed for the events table.

  Native + pg_partman runs the rename-create-insert-drop dance per
  table under an `ACCESS EXCLUSIVE` lock. TimescaleDB uses in-place
  `create_hypertable(migrate_data => TRUE)` per table.

  RLS on by default; optional reader role via
  `MCPG_RAG_TELEMETRY_READER_ROLE` gets a SELECT-only policy on both
  tables. Re-running on already-partitioned tables is a near-zero-cost
  no-op.


- **`mcpg_audit.events` partitioning retrofit**
  (`mcpg.audit_trail.migrate_audit_events_to_partitioned`). One-shot
  operator-callable migration that converts an existing unpartitioned
  events table onto the same partitioning / compression / RLS stack
  introduced for `mcpg_audit.nl2sql_events` in PR #107. The HMAC chain
  is preserved (id values + `prev_hmac` / `event_hmac` columns +
  `chain_tip` pointer), so `verify_audit_chain` keeps working
  post-migration.

  Backend ladder (auto-detected, overrideable via
  `MCPG_AUDIT_EVENTS_BACKEND`): TimescaleDB hypertable
  (`create_hypertable(migrate_data => TRUE)`, in-place); pg_partman
  / native (rename + create partitioned + copy + drop dance inside
  one `ACCESS EXCLUSIVE` lock). Monthly partitions cover historical
  data; daily partitions cover ±7 days from now.

  Compression: TimescaleDB columnar or LZ4 column compression on
  `arguments` / `result` / `error` (PG 14+). Retention is **off by
  default** — the HMAC chain anchors on the oldest event, so dropping
  old chunks would break `verify_audit_chain`; operators who
  explicitly want chunked retention set
  `MCPG_AUDIT_EVENTS_RETENTION_DAYS` and must disable
  `MCPG_AUDIT_INTEGRITY` first.

  RLS on by default; optional reader role via
  `MCPG_AUDIT_EVENTS_READER_ROLE` gets a SELECT-only policy. Re-running
  on an already-partitioned events table is a near-zero-cost no-op.

### Security

- **NL→SQL hardening sweep** (PR-3 of the NL→SQL remediation arc).
  Five P1/P2 findings from the deep-review audit closed in one pass:

  - *Schema-brief character cap* — `_build_schema_brief` now applies a
    final char limit (`max_brief_chars`, default 32 KB, hard cap 128 KB)
    after the per-table / per-column bounds, so a schema with hundreds
    of long column names can't smuggle the LLM-token budget past the
    operator's `max_tokens` setting (P1 #4).
  - *Vendor-egress one-time warning* — first call per provider per
    process logs a single `mcpg.nl2sql` warning telling operators that
    catalog metadata (schema / table / column names, FK edges,
    sanitised DEFAULT expressions) leaves the network. The notice
    surfaces an operational concern most deployments don't realise
    until incident time (P2 #5).
  - *`QueryError` redaction* — execution-path failures now flow
    through `obfuscate_password` before reaching
    `TranslationResult.error`. psycopg / libpq error messages routinely
    embed DSN fragments and password-bearing connection-string values,
    same vector closed for `mcpg_audit.events.error` in PR #96 (P2 #6).
  - *Single-statement assertion* — generated SQL is parsed with pglast
    before `run_select` runs; multi-statement input (`"SELECT 1; DROP TABLE x"`)
    is refused at the NL→SQL layer as defense-in-depth ahead of the
    `SafeSqlDriver` allowlist (P2 #7).
  - *Robust fence handling* — `_parse_response` now extracts the body
    of a fenced JSON block when the outer JSON parse fails, instead of
    the leading/trailing strip-and-pray approach. Models that wrap
    valid JSON in explanatory prose + a fence now parse correctly
    instead of degrading to "raw text as explanation" (P2 #8).

### Added

- **NL→SQL audit table — partitioned, compressed, RLS-gated**
  (`mcpg.audit_nl2sql`). When `MCPG_NL2SQL_AUDIT_PERSIST=true`, every
  `translate_nl_to_sql` call records one row in
  `mcpg_audit.nl2sql_events` with the question, generated SQL, exec
  outcome, and timing. First write per driver auto-provisions the
  table against the best partitioning backend available — TimescaleDB
  hypertable with native columnar compression + retention policies,
  pg_partman with LZ4 TOAST compression, or PostgreSQL declarative
  range partitioning with daily child partitions pre-created ±7 days.
  RLS is on by default; an optional reader role
  (`MCPG_NL2SQL_AUDIT_READER_ROLE`) gets a SELECT-only policy.
  Question / SQL / error text run through `obfuscate_password` so
  embedded connection-string credentials never reach the audit table.
  All operations are idempotent and short-circuit via a per-driver
  cache after the first call.

### Security

- **NL→SQL schema policy honours caller-supplied env** (PR #106
  follow-up). `translate_nl_to_sql` now accepts an `env: Mapping[str, str]`
  parameter that flows into `_validate_schema_name` —
  `MCPG_NL2SQL_SCHEMA_DENYLIST` / `MCPG_NL2SQL_SCHEMA_ALLOWLIST` are
  enforced from custom mappings (multi-tenant servers, test harnesses)
  instead of always falling back to `os.environ`. Schema-policy error
  messages no longer echo the full allow/deny configuration —
  operators get the offending schema name only, the lists stay in
  configuration.

- **Audit error field is now redacted** (#96). `mcpg_audit.events.error`
  used to persist the raw `str(exc)` written by `write._persist_audit`;
  psycopg / libpq error messages routinely embed DSN fragments or
  password-bearing connection strings, so a write that failed because
  of a connection-pool error would write a plaintext credential into
  the audit table. `record_audit` now routes the error through the same
  `obfuscate_password` sweep as `arguments` / `result`, and the HMAC
  payload signs the redacted form so `verify_audit_chain` still
  matches.

- **OpenTelemetry spans redact `error.message`** (#96). `tool_span`
  shipped `str(exc)[:200]` straight to the OTel collector, bypassing
  every other redaction surface. Now `obfuscate_password` runs
  **before** the 200-char cap (order is load-bearing — capping first
  could truncate a recognizable DSN prefix past the obfuscate match
  window).

- **`VaultSecretsProvider.__repr__` no longer leaks the token** (#96).
  The class was a plain `@dataclass` with `token: str` — default
  `repr()` rendered `token='hvs.…'`. Any `logging.exception(provider)`,
  pytest assert, or `Settings.model_dump()` that touched a provider
  instance leaked the Vault root token. Set `repr=False` on the token
  field plus the `env` / `overlay` mappings on every provider as
  defense-in-depth (those mappings can hold sibling secrets).

- **TLS minimum + cipher allowlist pinned on the HTTP transport** (#97).
  `_uvicorn_tls_kwargs` previously set only certfile / keyfile /
  ca_certs / cert_reqs, leaving the underlying SSLContext at uvicorn's
  default — on a host with old OpenSSL a TLS 1.0/1.1 handshake could
  be negotiated. Now pins `ssl_version=ssl.PROTOCOL_TLS_SERVER` and
  `ssl_ciphers=_MOZILLA_INTERMEDIATE_CIPHERS` (AEAD-only ECDHE/DHE
  suites; no RC4, 3DES, CBC, NULL, or anonymous).

- **OIDC verifier rejects plaintext `http://` issuer / `jwks_url`** (#97).
  Discovery joined the issuer with `/.well-known/openid-configuration`
  and the explicit `jwks_url` was returned verbatim — either over
  plaintext let a path attacker swap the JWKS for keys they control
  and forge any JWT MCPg would then accept. `OIDCVerifier.__init__`
  now refuses non-`https://` URLs at construction time, with a single
  carve-out for `http://localhost` (and `127.0.0.1`, `::1`) so
  Keycloak-in-Docker / stub-IdP setups keep working.

- **Audit HMAC chain anchored against tail-truncation attack** (#105;
  re-applies the closed #98 onto the current main, which had moved
  with #99's keyset pagination + #96's `safe_error` redaction).
  `verify_audit_chain` walked `mcpg_audit.events` in id-ASC and
  stopped at the last row found, so an operator with table-write
  access could `DELETE FROM mcpg_audit.events WHERE id > N` and
  `verify` still returned `status=ok`. New single-row
  `mcpg_audit.chain_tip` table records the highest
  `(last_event_id, last_event_hmac)` the writer has signed; `record_audit`
  upserts it in **one writable-CTE statement** with the event INSERT
  so an attacker can't race between them. `verify_audit_chain`
  cross-checks the highest event walked against the anchor — match →
  `status=ok`, mismatch → `status=tampered, reason="truncation_detected"`.
  Backward compat: a pre-anchor DB returns `status=ok` with a
  `no_chain_tip` warning so operators see the upgrade gap without a
  false-positive alarm.

- **Audit HMAC compare via `hmac.compare_digest`** (#99). The two
  `!=` comparisons inside `verify_audit_chain` now use
  `hmac.compare_digest`. Verification-side timing isn't a sensitive
  oracle (operator-initiated, not per-request) but the inconsistency
  with the rest of the codebase's `hmac.compare_digest` usage was
  worth fixing.

- **Bounded LRU cache on cloud secret providers** (#101). Vault / AWS /
  GCP held unbounded `dict[str, str | None]` caches; a loop hitting
  `provider.get(unique_name)` would grow them until OOM. Shared
  `_cache_get` / `_cache_put` helpers enforce `_SECRET_CACHE_MAX_ENTRIES = 1024`
  with proper LRU eviction, and both are guarded by a
  module-level `threading.Lock` against the `asyncio.to_thread` paths
  already in use (PyJWKClient, boto3).

- **OIDC JWKS cache TTL pinned** (#101). `PyJWKClient` was constructed
  with `cache_keys=True` and no other knobs, so an upstream key-
  rotation event required a server restart to pick up. Now pins
  `lifespan=int(jwks_cache_seconds)` (1h default) and
  `max_cached_keys=16` so a PyJWKClient default change can't quietly
  grow the cap.

### Added

- **`pdb.more_like_this` tuning args** (#91). Every documented
  upstream arg on `pdb.more_like_this(anyelement, fields jsonb, …)`
  is now an optional Python kwarg on `pg_search_more_like_this`:
  `fields` (jsonb), `min_doc_frequency`, `max_doc_frequency`,
  `min_term_frequency`, `max_query_terms`, `min_word_length`,
  `max_word_length`, `boost_factor`, `stop_words`. Omitted kwargs are
  not mentioned in the rendered SQL so upstream's defaults apply.
  Supplied args use PG named-arg syntax (`name => %s`) with explicit
  type casts (`::jsonb`, `::real`, `::text[]`).

- **Multi-column BM-25 search** (#93). `pg_search_run` and
  `hybrid_bm25_vector_search` accept multiple columns via
  `columns=["body", "title", ...]`, rendered as an OR of per-column
  `@@@` predicates against the same parsed query string. The
  whole-index (`columns=None`) and single-column shapes are
  unchanged. New `_bm25_search_predicate(columns)` returns the SQL
  fragment + bind count so callers thread the right number of
  placeholders.

- **`docs/release-notes-0.6.0.md`** (#95). Mirrors the v0.5.0 release
  notes style; sourced from CHANGELOG `[0.6.0]` + the release commit's
  pre-flight numbers (1354 tests passing on PG 14-18). Highlights:
  TLS / mTLS, IP allowlist, cloud secrets backends, OpenTelemetry,
  structured JSON logging, pgvector analytics suite,
  `recommend_index_drops`, migration ergonomics, multi-provider
  NL→SQL routing.

### Changed

- **`pg_search_more_like_this` validates a JSON-serializable `fields`
  dict** (#91 follow-up). `_validate_mlt_fields` only checked the
  outer type; a dict containing non-encodable values (sets, datetimes,
  custom objects) leaked a bare `TypeError` from the downstream
  `json.dumps` rather than the documented `PgSearchError`. The helper
  now probes encodability up front.

- **`create_turboquant_index` / `reindex_turboquant_index` wrap
  driver errors as `TurboQuantError`** (#92). The two `run_unmanaged`
  call sites are now in `try / except Exception as exc:` blocks that
  re-raise as `TurboQuantError`, matching the equivalent pattern in
  `create_pg_search_index` / `reindex_pg_search_index`. The `from
  exc` chain preserves the original cause on `__cause__`.

- **`mcpg_rag.rerank_events` / `mcpg_rag.efficiency_observations`
  setup paths wrap DDL as `RagTelemetryError` and record the
  executed SQL** (#100). `setup_rag_telemetry` and
  `setup_efficiency_observations` previously called
  `database.run_unmanaged` eight times total without a try/except
  wrap. New `_run_setup_ddl` helper catches `Exception` and re-raises
  as `RagTelemetryError`, then appends each successfully-executed
  statement to `result.setup_sql` — same record-the-SQL invariant
  the pg_search / turboquant DDL surfaces hold.

- **`MaintenanceResult.maintenance_sql`** (#100). `run_maintenance`
  threads the rendered SQL through both `run_unmanaged` and the
  result so audit / change-review callers don't have to reach into a
  side-channel database double.

- **`verify_audit_chain` keyset-paginates the walk** (#99). Previously
  ran `SELECT … FROM events ORDER BY id ASC` with no LIMIT — on a
  million-row audit table that's gigabytes of jsonb loaded before the
  chain check even starts. Now walks in `_VERIFY_BATCH_SIZE = 1_000`
  batches via `WHERE id > %s ORDER BY id ASC LIMIT %s`.

- **Bounded sample sizes across `vector_ops` + `mmr_search`** (#99).
  New `_MAX_SAMPLE_SIZE = 50_000` (matching `rag_efficiency`'s
  ceiling) applied via `_validate_sample_size` to `cluster_vectors`,
  `detect_vector_outliers`, `monitor_embedding_drift`, and
  `analyze_distance_metric`. `mmr_search` gains
  `_MAX_MMR_FETCH_K = 10_000` and `_MAX_MMR_K = 1_000` since its
  diversity pass is `O(pool · k)` in pure Python.

- **Hybrid BM25 + pgvector weights bound as `%s` params** (#101).
  `hybrid_bm25_vector_search` previously spliced `bm25_weight`,
  `vector_weight`, and `per_leg_limit` into the SQL as Python
  literals — every distinct tuple produced a fresh plan-cache entry.
  All three now bind via `%s` placeholders (weights cast `::float8`);
  `k` stays inlined intentionally since it's a small enumerable RRF
  constant where binding masks integer-arithmetic optimization.

- **Typed errors across the AGE-graph + locks surfaces** (#102).
  `graph.py`, `cypher.py`, `graph_mgmt.py`, `graph_diagram.py`, and
  `locks.py` previously raised bare `ValueError` for boundary
  validation. New `GraphError` (shared across the four graph modules
  via a single import from `mcpg.graph`) and `LocksError` match the
  `*Error`-per-module convention every other surface uses.

- **`translate_nl_to_sql` wrapper business logic relocated to
  `mcpg.nl2sql`** (#102). The tool wrapper carried ~45 lines of
  provider selection / model override / API-key dispatch. Moved to a
  new `resolve_provider_call_params(settings, requested_provider) →
  ProviderCallParams` helper; wrapper shrinks to ~5 lines. The two
  normalisation bugs called out in review are fixed: whitespace-only
  `requested_provider` no longer buries a valid configured default
  behind a "no provider configured" error, and the `is_default`
  comparison normalizes both sides defensively.

### Docs

- **Multi-column BM-25 search + tuning-args coverage in tour, plan,
  and tools surfaces** (#94, #95). `docs/plans/bm25-integration.md`
  updates §2.1 (BM-0 spec) to mark the `pdb.more_like_this` tuning
  args as landed, Phase BM-2 to reflect the full
  `pg_search_more_like_this` signature, and §6 to drop the now-
  obsolete deferral bullet. `docs/tools.md` gains pg_search
  observability / search / DDL rows; `docs/tour.md` and
  `docs/user-guide.md` describe the multi-column OR shape; the
  README's licensing-matrix row drops the "planned" qualifier on
  pg_search.

- **`docs/release-notes-0.6.0.md` linked from index.md** (#95).
  Release-notes nav now points at v0.6.0 directly rather than the
  "see CHANGELOG.md for v0.5.1 and beyond" workaround.

- **Stale `mcpg --version` output bumped 0.5.1 → 0.6.1 in
  `docs/installation.md`** (#95).

### Dependencies

- **Transitive bumps to close 7 Dependabot security alerts** (#113).
  Lockfile-only refresh (`uv.lock`); no `pyproject.toml` change since
  every flagged package reaches the project transitively under loose
  constraints, so downstream PyPI installs already resolve to the
  patched versions.

  - `cryptography` 48.0.0 → 49.0.0 — OpenSSL CVE in statically-linked
    wheels (alert #5).
  - `python-multipart` 0.0.29 → 0.0.32 — closes four alerts:
    Content-Disposition RFC 2231/5987 parameter smuggling (#1),
    `application/x-www-form-urlencoded` `;` separator differential
    (#2), negative `Content-Length` unbounded read in `parse_form`
    (#3), quadratic-time `;` separator scan DoS (#4).
  - `starlette` 1.2.0 → 1.3.1 — closes two alerts: unvalidated
    request path poisons `request.url.hostname` (#6),
    `request.form()` limits silently ignored on
    `application/x-www-form-urlencoded` (#7, DoS).

## [0.6.1] - 2026-06-09

### Added

- **MCP Registry Integration.** Added `server.json` configuration and automated publishing workflow to register MCPg on the official Model Context Protocol registry (`registry.modelcontextprotocol.io`). Added `mcp-name` verification comment in `README.md` to satisfy PyPI ownership verification.

- **RAG reranker analytics + advisor + audit category (RAG-D).** Five
  read-only tools over the `mcpg_rag.rerank_events` table shipped in
  RAG-C, plus a new `audit_rag_pipeline` category wired into
  `audit_database`. Reads only; the storage layer (RAG-C) provides
  the writes.

  Analytics (each filterable by `model` + `retrieval_index`, with a
  `days` window default of 7):
  - `analyze_reranker_lift` — per-query Spearman / Kendall
    correlation between bi-encoder and cross-encoder ranks,
    aggregated. Surfaces `reranker_idle` (WARNING) when mean
    Kendall tau exceeds 0.85 (the reranker rarely changes
    ordering).
  - `analyze_topk_stability` — Jaccard overlap between
    top-K-by-bi-rank and top-K-by-cross-rank per query. Surfaces
    `topk_stable` (WARNING) when mean Jaccard exceeds 0.90 (rerank
    is barely earning its place at this K).
  - `analyze_rerank_score_distribution` — equal-width histogram of
    `cross_encoder_score` values + top-decile share. Surfaces
    `score_clustering` (WARNING) when more than 50% of scores land
    in the top decile (the reranker isn't discriminating).
  - `analyze_rerank_ndcg` — NDCG@k under bi-ordering vs
    cross-ordering, averaged across labeled queries
    (`ground_truth_relevance IS NOT NULL`). Surfaces
    `rerank_hurts_ndcg` (CRITICAL, delta < -0.02) or
    `rerank_lifts_ndcg` (GOOD, delta > 0.05).

  Roll-up advisor `recommend_rerank_strategy` runs all four
  analytics for one window and produces a single headline summary
  picking the most actionable signal. The new `audit_rag_pipeline`
  category in `audit_database` invokes the advisor over the
  default 7-day window and turns each finding into a `MetricResult`
  (same severity → score deduction as `audit_turboquant_indexes`
  and `audit_vector_indexes`). Returns `None` when the events
  table doesn't exist, so stock deployments are cleanly omitted
  from the scorecard.

  New helpers in `mcpg.rag_efficiency`: `_jaccard` (set overlap),
  `_ndcg_at_k` (log-discount sum), `_histogram` (equal-width
  buckets). Pure-Python, consistent with the no-SciPy stance.
  Threshold constants live at the module top so the future Phase E
  adaptive-thresholds framework can override them in one place.
  All five tools are READ-gated.

- **`mcpg_rag.rerank_events` schema + `setup_rag_telemetry` /
  `log_rerank_event` tools (RAG-C).** Storage layer for the
  forthcoming Phase D analytics (reranker lift, top-K stability,
  score-distribution clustering, NDCG, the
  `recommend_rerank_strategy` advisor, and the `audit_rag_pipeline`
  category). One row per `(query, candidate)` pair from a RAG
  reranker step. `query_hash` (`BYTEA`, caller-computed) is the
  join key — MCPg never sees raw query text by default, so PII
  stays out of the table; callers who want to retain it can stash
  the text in the `extra` JSONB column under their own
  responsibility. Three indexes (`occurred_at`, `query_hash`,
  composite `(reranker_model, occurred_at)`) cover the analytics'
  expected access patterns. `setup_rag_telemetry` is **idempotent**
  — catalog probes before each `CREATE … IF NOT EXISTS` let the
  result honestly report first-run vs no-op
  (`{schema_created, table_created, indexes_created}`). DDL runs
  through `Database.run_unmanaged` so each statement commits
  independently. `log_rerank_event` carries 11 required typed
  fields plus optional `used_in_context` (defaults `FALSE`),
  `ground_truth_relevance` (nullable for online traffic), and
  `extra` (free-form dict serialised as JSONB). Bool-as-int
  subclass trap caught explicitly (same pattern as TQ-4's
  `concurrently` validation). `setup` gated under unrestricted +
  `MCPG_ALLOW_DDL`; `log` gated under unrestricted (WRITE). Lives
  in `mcpg.rag_telemetry`.

### Docs

- **Doc-sync after the turboquant + RAG-A/B PR wave.** Tool count in
  `docs/tour.md`, `docs/user-guide.md`, and `docs/tools.md` bumped
  from 141 to 154. The `docs/tools.md` tool index now lists every
  tool registered by `tools.py` (verified by reconciling
  `grep '@server.tool' src/mcpg/tools.py` against the listed
  tools). New rows for the pg_turboquant observability / write /
  DDL groupings; existing rows extended with
  `analyze_vector_search_efficiency` (RAG-A),
  `verify_audit_chain` / `prune_audit_events`,
  `verify_connection_encryption`, `get_compact_schema`,
  `mmr_search`, `optimize_query`, the pgvector advisor follow-ups
  (`tune_vector_index`, `vector_recall_at_k`, `analyze_hnsw_recall`),
  and `schedule_logical_backup` under a unified "pg_cron
  scheduling (gated)" row. Stale `pg_cron.schedule` / `partman.*`
  naming convention corrected to the actual tool names
  (`schedule_cron_job` / `partman_create_parent` etc.).

- **Planning doc for the BM25 sparse-search integration.** A focused
  three-way comparison of `pg_search` (ParadeDB), `pg_textsearch`
  (Tiger Data), and `pg_tokenizer + vchord_bm25` (VectorChord)
  selected `pg_search` as the first integration target. Five-phase
  plan in `docs/plans/bm25-integration.md` (BM-1 observability →
  BM-5 advisor + audit). The other two are deferred with
  documented return conditions. Feature-shortlist gains a new
  section 12 (BM25); the old section 12 (Multi-database support)
  is renumbered to section 13.

### Added

- **`audit_vector_indexes` scorecard category (RAG-B).** Folds
  `analyze_vector_search_efficiency` into `audit_database`. Walks
  `pg_index` for every HNSW / IVFFlat / turboquant index in user
  schemas, runs a small per-index sweep (sample_size=10,
  multipliers=(1, 4), 30 queries per index) and surfaces the findings
  as a `CategoryResult` named `"ANN Index Efficiency"`. Returns
  `None` when pgvector isn't installed or no ANN indexes exist, so
  the category is cleanly omitted on stock clusters — no padding,
  no score dilution. Composite-PK and PK-less tables are skipped
  silently (surfaced as a GOOD baseline metric so the operator sees
  what was skipped). Per-index failures are isolated: one index
  raising doesn't sink the rest of the audit. Same scoring
  convention as `audit_turboquant_indexes` (CRITICAL = -30,
  WARNING = -15, clamped at 0). Lives in `mcpg.rag_efficiency`.

- **`analyze_vector_search_efficiency` cross-backend retrieval-quality
  report (RAG-A).** One report shape, three backends — HNSW, IVFFlat,
  and pg_turboquant. Detects the index's access method (`pg_am`),
  picks the right per-backend knob (`ef_search` for HNSW, `probes`
  for IVFFlat, `candidate_limit` for turboquant), samples query
  vectors from the table itself, computes a brute-force exact
  baseline via the pgvector function-form distance (documented as
  non-indexed), and sweeps the approximate retrieval across a
  multiplier curve. Reports `recall@k`, Spearman rank correlation,
  Kendall tau, per-query p50/p95 wall-clock latency, and (turboquant
  only) the page-pruning ratio from `tq_last_scan_stats`.

  Rule table (every signal documented, no speculation):
  - `baseline_recall_low` (CRITICAL) — `recall@k` at the default knob
    is below 0.80.
  - `rerank_lift_flat` (WARNING) — recall barely moves across the
    sweep (knob over-provisioned), suppressed when baseline is
    already low so the suggested action stays correct.
  - `rerank_lift_steep` (WARNING) — recall jumps from `<0.70` to
    `>=0.95` between the 1x and 4x multiplier (knob too tight).
  - `ranking_degraded` (WARNING) — recall stays high but Spearman
    rank correlation drops below 0.50 (right rows, wrong order).
  - `pruning_ineffective` (WARNING, turboquant only) — median
    `pages_pruned / pages_scanned < 0.10`.

  Statistical helpers (Spearman, Kendall tau-b with ties, recall@k,
  percentile interpolation) are pure-Python — no SciPy / NumPy at
  runtime. Identifier safety, `_MAX_SAMPLE_SIZE = 100` cap, and
  `SET LOCAL` (transaction-scoped GUC restore) match the
  `mcpg.vector_tuning` conventions. Each call burns
  `sample_size x (1 + len(multipliers))` queries; the brute-force
  baseline is sequential on the table, so this is an ad-hoc
  diagnostic — the docstring is explicit. `inner_product` is
  deferred to a follow-up because the pgvector operator (negated)
  and the function form (raw) order opposite directions, which
  requires careful handling beyond Phase A's scope.

  Read-only; registered as a new `_register_rag_efficiency` family
  in `tools.py`. Lives in `mcpg.rag_efficiency`. The turboquant arm
  composes with `mcpg.turboquant.turboquant_rerank_candidates` and
  `get_turboquant_last_scan_stats` shipped in earlier PRs.

### Changed (BREAKING)

- **`TurboQuantIndexInfo` field alignment to verified upstream keys.**
  A direct read of `src/tq_extension.c` confirmed that seven fields
  the original TQ-1 implementation exposed (`algorithm_version`,
  `quantizer_family`, `residual_sketch_kind`, `fast_path_eligible`,
  `capability_flags`, `delta_state`, `maintenance_recommended`)
  don't appear in upstream's actual `tq_index_metadata` JSON
  payload — they were extracted from English prose in the README,
  not from the source. Those fields are removed in this PR, along
  with three advisor rules that depended on them
  (`format_v1_reindex_needed`, `maintenance_due`,
  `fast_path_ineligible`) — those rules' keying conditions never
  matched against a real install and were effectively no-ops.

  New typed fields (sourced from verified keys): `access_method`,
  `opclass`, `input_type`, `heap_relation`,
  `heap_live_rows_estimate`, `capabilities` (dict), `operability`
  (dict), `delta_enabled`, `delta_head_block`, `delta_tail_block`,
  `delta_page_depth`, `delta_live_fraction`,
  `delta_merge_thresholds` (dict). The previously-added
  `delta_live_count`, `delta_batch_page_count`, and
  `delta_merge_recommended` are kept.

  Remaining advisor rules: `prerequisites_unmet` (CRITICAL —
  pgvector missing) and `delta_tier_large` (WARNING — upstream's
  own `delta_health.merge_recommended` advisory). Callers needing
  fast-path-eligibility / algorithm-version information should
  read `capabilities` / `operability` / `raw_metadata` directly
  until upstream documents what's in those sub-objects.

### Added

- **pg_turboquant post-investigation enhancements (TQ-5 un-deferred,
  `delta_tier_large` rule shipped, `tq_maintain_index` return JSON
  surfaced).** A focused investigation of upstream's
  `sql/pg_turboquant--0.1.0.sql` and `src/tq_extension.c` resolved
  three previously-deferred items:

  - **`delta_tier_large` advisor rule** (was deferred in TQ-2).
    `tq_index_metadata` was found to expose `delta_live_count`,
    `delta_batch_page_count`, and `delta_health.merge_recommended`.
    `TurboQuantIndexInfo` gains three typed fields sourced from
    those verified keys (the original prose-sourced fields like
    `delta_state` / `maintenance_recommended` are preserved for
    backwards compatibility). The new rule trusts upstream's own
    `merge_recommended` boolean rather than computing an MCPg-side
    threshold — no speculation, the extension decides.

  - **`tq_maintain_index` return JSON** (was deferred in TQ-3).
    Upstream's return shape is documented (per `src/tq_maintenance.h`):
    `delta_merge_performed`, `merged_delta_count`,
    `recycled_delta_page_count`. `MaintenanceResult` surfaces these
    three plus the raw payload; missing keys map to `None` via the
    same defensive-parsing pattern used elsewhere in the module.

  - **TQ-5 query execution + per-query knob advisor** (was deferred
    in TQ-3 PR). Full signatures (arguments + return tables) were
    read verbatim from upstream's SQL definitions, removing every
    speculation gap that motivated the original defer.
    Three new read-only tools:
    - `turboquant_approx_candidates(schema, table, id_column, embedding_column, query_vector, metric, candidate_limit, probes?, oversample_factor?, half_precision?)`
      returns `[{candidate_id, approximate_rank, approximate_distance}]`.
    - `turboquant_rerank_candidates(...)` adds `final_limit` and
      returns the exact-rerank fields too (`exact_rank`,
      `exact_distance`).
    - `recommend_turboquant_query_knobs(candidate_limit, final_limit?, index_schema?, index_name?, filter_selectivity?)`
      dispatches between upstream's plain and index-aware overloads
      based on whether `index_schema`/`index_name` are supplied.

    `metric` accepts the same public-facing names as TQ-4
    (`cosine` / `inner_product` / `l2`) but is translated internally
    to upstream's runtime token (`cosine` / `ip` / `l2`) via a new
    `_TQ_METRIC_TEXT_FOR_METRIC` mapping — single source of truth,
    separate from TQ-4's opclass mapping which lives in the same
    file. `half_precision=True` switches to upstream's `halfvec`
    overload. `query_vector` accepts a `list[float]` or a
    pre-formatted text literal, matching the existing
    `vector_search` convention.

  This un-defers the RAG efficiency suite's turboquant arm
  (`analyze_vector_search_efficiency` can now sweep `rerank_limit`
  via `tq_rerank_candidates`).

- **`create_turboquant_index` + `reindex_turboquant_index` DDL tools (TQ-4).**
  Completes the pg_turboquant integration. The create tool builds
  `CREATE INDEX … USING turboquant` under tight allowlists: `metric`
  selects the opclass from a single-source-of-truth dict
  (`tq_cosine_ops` / `tq_inner_product_ops` / `tq_l2_ops`), `bits`
  is bounded `1..64`, `lists` is bounded `0..1_000_000`,
  `transform` is an explicit allowlist of `{'hadamard'}` only
  (README documents this one value — others are refused rather than
  guessed), and `normalized` must be a true Python bool. Any option
  not supplied is omitted from the `WITH (...)` clause so upstream
  applies its default. The reindex tool wraps
  `REINDEX INDEX [CONCURRENTLY]` and applies the same catalog
  pre-flight as `maintain_turboquant_index` to refuse non-turboquant
  indexes. Both run via `Database.run_unmanaged` so they execute on
  an autocommit connection (`CONCURRENTLY` cannot run inside a
  transaction). Every identifier (schema/table/column/index/name)
  passes through `_validate_identifier` and then `_pg_quote_ident`;
  every option value passes through bounds or allowlist checks. The
  rendered SQL is preserved in `create_sql` / `reindex_sql` on the
  result for auditability. Gated under unrestricted +
  `MCPG_ALLOW_DDL`; registered in a new `_register_turboquant_ddl`
  family.

- **`maintain_turboquant_index` write tool (TQ-3).** Wraps upstream
  `tq_maintain_index(<schema>.<index>::regclass)` for lightweight
  merge / compaction of a turboquant index's physical delta tier.
  Identifier validation runs first; a catalog pre-flight
  (`pg_index ⨝ pg_am WHERE am.amname = 'turboquant'`) then confirms
  the named index is actually a turboquant index before invoking
  upstream — without this, an attacker could probe arbitrary
  catalogs via upstream's error messages. The wrapper measures
  client-side timings (start, end, elapsed) and returns those in a
  `MaintenanceResult`; the PG return value of `tq_maintain_index`
  is intentionally not parsed because upstream doesn't document a
  return shape and inventing one would invite a breaking change
  later. Gated under WRITE (unrestricted mode); registered in a new
  `_register_turboquant_writes` family.

- **pg_turboquant maintenance advisor + audit category (TQ-2).** New
  `recommend_turboquant_maintenance` tool walks every turboquant
  index and emits stable-coded findings:
  - `prerequisites_unmet` (CRITICAL) — pg_turboquant is installed but
    its hard dependency (pgvector) is not. Short-circuits before any
    per-index work since no working index can exist in that state.
  - `format_v1_reindex_needed` (CRITICAL) — `algorithm_version`
    starts with `v1`; emits `REINDEX INDEX CONCURRENTLY` as the
    suggested action.
  - `maintenance_due` (WARNING) — `tq_index_metadata` reports
    `maintenance_recommended=true`; emits `SELECT tq_maintain_index(...)`.
  - `fast_path_ineligible` (WARNING) — `fast_path_eligible=false`
    (explicit `False` — `None` means "not reported" and does not
    fire).
  The advisor reads exclusively from `TurboQuantIndexInfo` fields
  TQ-1 already surfaces, so it composes cleanly without duplicating
  catalog queries. A scorecard adapter (`audit_turboquant_indexes`)
  produces a `CategoryResult` named `"pg_turboquant Indexes"`,
  scored 100-down with CRITICAL = -30 / WARNING = -15 (clamped at 0).
  When the extension is not installed, the adapter returns `None` and
  `audit_database` cleanly omits the category — stock clusters'
  scorecards aren't padded or score-diluted. The fifth planned rule
  (`delta_tier_large`) is deferred to backlog: the upstream
  `tq_index_heap_stats` payload doesn't yet document a delta-row key
  we can rely on, and shipping a rule against an unverified contract
  would produce noise rather than signal. Will return when the
  contract is verifiable.
- **pg_turboquant read advisors (TQ-1).** Four read-only tools wrapping
  the [pg_turboquant](https://github.com/mayflower/pg_turboquant) ANN
  index extension's observability surface:
  `list_turboquant_indexes`, `get_turboquant_index_metadata`,
  `get_turboquant_heap_stats`, and `get_turboquant_last_scan_stats`.
  Each function returns cleanly (empty list / `None`) when the
  extension is not installed, so callers can treat absence as "no
  turboquant in use" rather than a hard error. Documented metadata
  keys are surfaced as typed dataclass fields; the full upstream JSON
  payload is preserved in `raw_metadata` / `raw` so future-added
  fields remain accessible without a code change. Identifier
  validation (matching the `vector_tuning` rule) runs before any SQL
  is built. `pg_turboquant` is also added to the
  `ENABLEABLE_EXTENSIONS` allowlist so the existing `enable_extension`
  tool can install it. Each `TurboQuantIndexInfo` also carries the
  index's `WITH (...)` build-time options (`bits`, `lists`,
  `transform`, `normalized`) parsed from `pg_class.reloptions` into a
  typed `index_options` dict — agents see the configuration at a
  glance without a second round-trip. Unknown reloption keys are
  preserved as strings rather than rejected, so a future upstream
  option doesn't break catalog reads. The fifth planned tool
  (`recommend_turboquant_query_knobs`, wrapping
  `tq_recommended_query_knobs`) is intentionally deferred — its
  upstream signature is not yet documented at the field level, and
  shipping a guessed signature would force a breaking change later.

- **`schedule_logical_backup` tool.** Schedules a recurring `pg_dump`
  via `pg_cron` + `COPY TO PROGRAM`: the cron job runs `pg_dump` on
  the database host's filesystem and writes the dump to a caller-
  supplied destination. Supports `plain` / `custom` / `tar` formats,
  `schema_only`, optional `gzip` compression, and an explicit
  `port` (default `5432`). `database` is required — `pg_dump`
  invoked through `COPY TO PROGRAM` does not inherit the connection's
  database and falls back to the OS user name without `-d`.
  `destination` and `pg_dump_path` are matched against a tight
  `[A-Za-z0-9_./-]` allowlist; `database` is matched against a
  slightly looser allowlist that admits the hyphen common in real
  database names (`app-prod`) but still rejects shell
  metacharacters; `port` is bounded to `1..65535`. `COPY TO
  PROGRAM` is PostgreSQL-superuser-only, so the connected role
  must be superuser for the scheduled job to succeed at runtime.
  WRITE-gated; requires `pg_cron` installed.

## [0.6.0] - 2026-06-05

### Added

- **`recommend_index_drops` tool.** Sibling of `recommend_indexes`
  for what to drop — walks `pg_stat_user_indexes` +
  `pg_stat_user_tables` and flags existing indexes that look like
  pure cost (large on disk, never or barely scanned). Three reason
  codes, descending strength: `never_used` (idx_scan = 0; safe
  drop), `scan_no_fetch` (planner picks it but it returns no rows
  — usually an existence-check pattern that a partial index would
  serve more cheaply), `rarely_used` (scan rate below
  `low_scan_ratio` — default 1% — of the table's total scan
  activity). Primary-key, unique, and exclusion-constraint indexes
  are excluded (dropping those would be a schema change, not a
  performance win); indexes below `min_index_size_bytes`
  (default 1 MB) are skipped so the report focuses on candidates
  worth an operator's attention. Each result carries a
  ready-to-run `DROP INDEX CONCURRENTLY` statement; results are
  sorted by reason strength then size descending so the highest-
  confidence, highest-impact drops come first. Read-only advisor
  — execution is on the operator. Lives in `mcpg.indexing`.

### Docs

- **Living-doc refresh.** Reconciled `docs/tools.md`,
  `docs/user-guide.md`, `docs/security.md`, `docs/installation.md`,
  `docs/architecture.md`, and `docs/PROGRESS.md` with the post-v0.5.0
  work that had landed in code but not in docs:
  - HTTP transport gates table in `docs/tools.md` now covers the
    IP allowlist, TLS / mTLS, cloud secrets backends,
    OpenTelemetry, slow-call logging, and HSTS / body-cap / CORS
    settings.
  - `docs/tools.md` tool index gains the missing rows for
    `recommend_index_drops`, `monitor_index_build`,
    `list_unapplied_migration_scripts`, and the pgvector-analytics
    family (`cross_table_similarity`, `cluster_vectors`,
    `detect_vector_outliers`, `monitor_embedding_drift`,
    `migrate_vector_to_halfvec`, `analyze_distance_metric`,
    `import_vectors`); reference section added for
    `recommend_index_drops`.
  - `docs/security.md` T6 covers IP allowlist + in-process TLS /
    mTLS; new T9a / T9b threats document the cloud secrets
    backends and the deliberately-narrow OpenTelemetry span
    payload (argument values never attached so exporters can't
    become side channels for credentials / PII).
  - `docs/installation.md` adds rows to **Common scenarios** for
    IP allowlist, in-process TLS, mTLS, the three secrets
    backends, OpenTelemetry tracing, and slow-call logging, plus
    an **HTTP transport TLS / mTLS** section. Stale "all 38
    `MCPG_*` variables" claim corrected.
  - `docs/architecture.md` module map gains `mcpg.secrets` and
    `mcpg.otel_tracing` rows; `mcpg.http_runtime` row expanded to
    cover IP allowlist and TLS termination.
  - `docs/user-guide.md` adds a `recommend_index_drops` bullet
    next to `recommend_indexes`, plus an OpenTelemetry tracing
    section explaining the `mcpg[otel]` extra and the deliberate
    no-argument-values policy.
  - `docs/PROGRESS.md` top-of-file metadata refreshed (date
    2026-05-27 → 2026-06-05, tool count 114 → 141) and the
    post-v0.5.0 wave summary added; **Next action** block
    refreshed.
- **Tool count sync.** `docs/tour.md`, `docs/user-guide.md`, and
  `docs/tools.md` now report **141 tools** (was 124) — reconciled
  from `grep -c '@server.tool' src/mcpg/tools.py` per the
  parallel-roadmap §6 process. Added the `recommend_index_drops`
  line to `docs/tour.md`'s health section.

- **TLS / mTLS for the HTTP transports
  (`MCPG_HTTP_TLS_CERTFILE` / `MCPG_HTTP_TLS_KEYFILE` /
  `MCPG_HTTP_TLS_CA_CERTS` / `MCPG_HTTP_TLS_CLIENT_CERT_REQUIRED`).**
  When `certfile` + `keyfile` are set, `run_http` instructs uvicorn
  to terminate TLS itself. Adding `ca_certs` plus flipping
  `client_cert_required=true` upgrades the listener to full mutual
  TLS — connections without a client cert signed by a CA in the
  bundle are refused at the handshake layer, before any ASGI
  middleware sees the request. Settings are cross-validated at
  boot: `certfile` and `keyfile` must both be set (or both be
  unset), `client_cert_required` requires `ca_certs` (otherwise
  the listener would either reject everyone or accept any self-
  signed cert depending on the SSL backend), and every path must
  exist on disk so a typo fails `load_settings` instead of the
  first uvicorn startup. Lives in `mcpg.http_runtime`; disabled by
  default — operators behind a reverse proxy continue to terminate
  TLS at the proxy as before.

- **IP allowlist for the HTTP transports (`MCPG_HTTP_IP_ALLOWLIST`).**
  When set, every request to the HTTP transports (streamable-http /
  sse) is matched against a comma-separated list of IP addresses
  and / or CIDR ranges before any other middleware runs; non-matching
  clients receive a minimal 403 with no body specifics so a scanner
  can't fingerprint the allowlist. Entries are validated at boot
  (a malformed entry fails `load_settings` instead of the first
  request). The matching IP is the immediate connecting peer
  (`scope["client"][0]`); `X-Forwarded-For` is deliberately not
  honoured because trusting a forwarded header without a verified
  upstream is a well-known spoofing vector — operators behind a
  reverse proxy should enforce the allowlist at the proxy layer
  where TLS terminates. Disabled (empty) by default; the
  middleware is only added to the stack when an allowlist is
  configured. Lives in `mcpg.http_runtime`.

- **Cloud secrets backends — Vault / AWS / GCP
  (`MCPG_SECRETS_BACKEND=vault|aws|gcp`).** Three new optional
  providers join the existing `env` + `file` ones, each behind its
  own extra so a deployment doesn't pay for every cloud SDK when
  it only uses one:
  - `vault` (`mcpg[vault]`, via the `hvac` SDK) — HashiCorp Vault
    KV v2. Configured with `MCPG_VAULT_ADDR` + `MCPG_VAULT_TOKEN`,
    plus optional `MCPG_VAULT_NAMESPACE` and
    `MCPG_VAULT_PATH_PREFIX` (default `secret/mcpg`). Looked-up
    names split on the last `/` so callers can address sub-paths
    (`foo/bar` → read the `bar` field at `<prefix>/foo`); a bare
    name reads the `value` field by convention.
  - `aws` (`mcpg[aws]`, via `boto3`) — AWS Secrets Manager.
    Authentication uses the standard AWS env / IAM-role chain;
    the optional `MCPG_AWS_SECRETS_PREFIX` is prepended to every
    name on lookup. `SecretString` payloads are auto-detected as
    JSON (per-field) or single-value strings.
  - `gcp` (`mcpg[gcp]`, via `google-cloud-secret-manager`) — GCP
    Secret Manager. `MCPG_GCP_PROJECT_ID` is required; the
    optional `MCPG_GCP_SECRETS_PREFIX` joins it to form the full
    resource path `projects/{project}/secrets/{prefix+name}/versions/latest`.

  Every provider preserves the `file`-backend semantics: a name
  present in the backend wins, anything absent falls back to the
  process environment, so partial backends and vendor-conventional
  API-key env vars keep working. Each cloud provider caches
  lookups in-process for the lifetime of the server (the latency +
  per-call cost of a real secrets manager makes re-fetching on
  every config touch impractical — restart to pick up rotated
  values), lazily imports its SDK so the install error only fires
  on first lookup (with a clear `install mcpg[xxx]` hint), and
  distinguishes auth / permission failures (raised as
  `SecretsError` so operators see the real problem) from
  resource-not-found (silent env fallback).

- **Inline usage examples in MCP tool descriptions.** Wrapped the
  descriptions of ~25 high-traffic tools (introspection — `list_schemas`,
  `list_tables`, `describe_table`, `list_indexes`, `list_constraints`,
  `list_foreign_keys`; query — `run_select`, `explain_query`,
  `analyze_query_plan`, `translate_nl_to_sql`; composite —
  `summarize_table`, `why_is_this_slow`; health —
  `check_database_health`, `analyze_workload`, `recommend_indexes`;
  search — `vector_search`, `mmr_search`, `hybrid_search`,
  `full_text_search`, `fuzzy_search`; diagrams —
  `generate_schema_diagram`, `generate_schema_docs`; schema-diff —
  `compare_schemas`; vector analytics — `cluster_vectors`,
  `monitor_embedding_drift`; migrations — `prepare_migration`; data
  movement — `export_query`) with a canonical pseudo-Python
  invocation example so agents have a concrete starting point for
  tools whose argument shape isn't obvious from the name. The
  `_with_example(description, example)` helper in `mcpg.tools` is
  the contract for new tools; the rendered format ends every
  wrapped description with ``Example: `tool(...)```.

- **`list_unapplied_migration_scripts` tool
  (`MCPG_MIGRATION_SCRIPTS_ROOTS`).** Pairs the on-disk migration
  scripts (the source of truth for what *should* run) with the
  database's history table (what *has* run) and reports the delta.
  Walks `scripts_dir` (one level deep) for framework-specific
  files: Flyway `V<version>__<desc>.sql`, Alembic
  `<revision>_<slug>.py`, Liquibase `<changeset>.sql`. Extracts
  each script's identifier and cross-references against
  `flyway_schema_history` / `alembic_version` /
  `databasechangelog`. Returns the pending list (with a one-line
  first-comment preview per script), the applied identifiers, and
  `available=false` distinctly from `pending_count=0` for the
  greenfield case (no history table yet → every on-disk script
  surfaces as pending so a from-scratch plan is still possible).
  Filesystem access is gated — operators opt in by setting
  `MCPG_MIGRATION_SCRIPTS_ROOTS` to a colon-separated list of
  absolute directory prefixes; by default the tool refuses every
  path. `scripts_dir` is canonicalised (symlinks dereferenced,
  `..` resolved) before the prefix check, so traversal escapes are
  caught at the allowlist gate. DDL-gated alongside the rest of
  the migration family. Lives in `mcpg.migration_ingestion`.

- **OpenTelemetry tracing — one span per `call_tool`
  (`MCPG_OTEL_ENABLED`).** Optional via the `mcpg[otel]` extra.
  Wraps every MCP tool invocation in a span on the `mcpg.tools`
  tracer with `mcp.tool.name`, `mcp.tool.argument_count`,
  `mcp.tool.status`, and `error.type` / `error.message` on
  failure (message truncated at 200 chars). Span status is set
  to OK / ERROR so backends that surface that field light up
  failure cases without parsing attribute text. Raw argument
  *values* are deliberately not attached because tool arguments
  can carry secrets / PII. Standard `OTEL_*` env vars (collector
  endpoint, headers, resource attributes, sampler) take
  precedence; `MCPG_OTEL_SERVICE_NAME` is the only project-
  specific knob and only applies when
  `OTEL_RESOURCE_ATTRIBUTES` doesn't already set `service.name`.
  Lives in `mcpg.otel_tracing`. Disabled by default.

- **`monitor_embedding_drift` tool (pgvector).** Compare two time
  windows of an embedding column and flag distributional drift.
  Samples up to `sample_size` (default 5000) non-NULL embeddings
  from each window (filtered by `timestamp_column`), computes the
  centroid (per-dimension mean vector) and L2-norm distribution of
  each, and reports the cosine distance between the two centroids
  (the main drift signal), the relative change in mean / std of the
  L2-norm distribution, and a boolean `drift_detected` that flips
  when cosine distance exceeds `drift_threshold` (default 0.05).
  Each window is a half-open `[start, end)` interval — using the
  same instant as one window's end and the next window's start
  doesn't double-count rows. `insufficient_data=true` is returned
  distinctly from `drift_detected=false` when either window is
  empty. Read-only; `available=false` without pgvector. Lives in
  `mcpg.vector_ops`.

- **`migrate_vector_to_halfvec` tool (pgvector).** Read-only DDL
  planner that converts a `vector(N)` column to `halfvec(N)`
  (halving per-element storage: 4 → 2 bytes, with negligible recall
  impact at d ≥ 768). Reads the column's type, dimension, row count,
  and every index touching the column from the catalog, and emits an
  ordered `migration_sql` plan: DROP each affected index, ALTER
  COLUMN to halfvec(N) via a `USING col::halfvec(N)` cast, then
  recreate each index with its `halfvec_*_ops` sibling
  (`vector_l2_ops` → `halfvec_l2_ops`, same for cosine / ip / l1).
  Also emits a mirror `rollback_sql` that restores the original
  vector(N) type plus each index's original definition. Returns
  `already_halfvec=true` (empty plan) when the column is already at
  the target type, and refuses any ANN index whose opclass has no
  halfvec sibling rather than rewriting it incorrectly. Nothing is
  executed — the caller is expected to validate via the shadow-
  migration workflow before applying. Lives in `mcpg.vector_tuning`.

- **`detect_vector_outliers` tool (pgvector).** Flags rows whose
  embedding sits far from any cluster centroid. Samples up to
  `sample_size` (default 5000) non-NULL rows, clusters them with the
  same k-means engine as `cluster_vectors`, then per cluster
  computes a z-score on the distance from each row to its centroid
  and flags rows whose z-score exceeds `zscore_threshold` (default
  3.0). Per-cluster scoring catches rows that are
  weird-for-their-group rather than weird-overall, which is usually
  what users mean by "outlier". Singleton clusters (k-means' way of
  saying "this row didn't fit anywhere") have their lone member
  flagged automatically with infinite z-score. Returns `outliers`
  sorted by z-score descending (capped at `max_results`),
  `total_outliers` (the unclipped count), and `cluster_stats` (per-
  cluster mean / std of within-cluster distances). Read-only;
  `available=false` without pgvector. Lives in `mcpg.vector_ops`.

- **`cluster_vectors` tool (pgvector).** k-means clusters an
  embedding column in-process: samples up to `sample_size` (default
  5000) non-NULL rows of `schema.table.embedding_column`, runs
  Lloyd's algorithm with k-means++ seeding (deterministic via
  `seed`), and returns `centroids` (one per cluster with size) +
  `assignments` (per-row cluster index + distance). When
  `id_column` is set each assignment carries that column's value;
  otherwise the row's positional sample index. `metric` supports
  `l2` (default — squared Euclidean) or `cosine` (vectors
  normalised, centroids re-normalised every iteration so Lloyd
  still converges). Includes empty-cluster re-seeding and a
  centroid-drift convergence check. Read-only; `available=false`
  without pgvector. Lives in `mcpg.vector_ops`.

- **`monitor_index_build` tool.** Surfaces every active `CREATE
  INDEX` operation from `pg_stat_progress_create_index` (PG12+, no
  extension required). One row per build with PID, resolved
  `schema.relation.index_name`, the command, the phase label, raw
  `blocks_done`/`blocks_total` + `tuples_done`/`tuples_total`
  counters, and a computed `progress_pct` (blocks first, tuples as
  fallback, `null` when neither phase reports a denominator).
  Useful next to `list_active_queries` when an HNSW / IVFFlat build
  on a big table is taking longer than expected. Lives in
  `mcpg.liveops`; read-only.

- **`validate_migration_schema` tool.** Verify a candidate migration SQL against a reference schema definition. Clones the target schema (production snapshot) into a transient shadow schema, applies the candidate DDL, and runs `compare_schemas` against the reference schema. Gated under DDL (`unrestricted` access mode + `MCPG_ALLOW_DDL=true`).

- **`seed_table_with_sample_data` tool.** Generate and execute synthetic `INSERT` statements to seed a table with sample data. Values respect column types, NOT NULL, and DEFAULT constraints. Gated under WRITE (`unrestricted` access mode).

- **Zero-Downtime Migration Cookbook.** Added a comprehensive guide under `docs/cookbook.md` outlining recipes for safe, zero-downtime operations in PostgreSQL (such as concurrent indexes, validating constraints/FKs using `NOT VALID` + `VALIDATE CONSTRAINT`, column renames, and type changes).

- **`cross_table_similarity` tool (pgvector).** Locates a specific
  row in `source_schema.source_table` by `source_id_column =
  source_id_value`, reads its embedding from
  `source_embedding_column`, and issues a pgvector k-NN against
  `target_schema.target_table.target_embedding_column`. Both columns
  must be `vector(N)` with matching `N` — checked from the catalog
  up front so a mismatch fails with a clear error rather than a
  pgvector cast error on the inner query. Returns
  `source_embedding_found=false` distinctly from
  "no neighbours". Read-only; `available=false` without pgvector.
  Lives in `mcpg.vector_ops`.

- **`read_migration_history` tool.** Adds a read-only tool to inspect and parse the native migration bookkeeping tables of popular migration frameworks (Alembic, Flyway, Diesel, Django, Prisma, Golang Migrate, Goose, Sequelize). Reports migration history records with full framework-specific metadata fields.

- **`pg_walinspect` integration.** Adds `read_pg_wal_records` and
  `read_pg_wal_stats` tools to analyze Write-Ahead Log (WAL) record details and
  aggregated stats over specified LSN ranges. Degrades gracefully if the extension
  is not installed (`available=false`). Adds `pg_walinspect` to the list of
  programmatically enableable extensions.

- **`pg_buffercache` integration.** Adds `read_pg_buffercache_summary` and
  `read_pg_buffercache_relations` tools to analyze shared buffer cache usage
  at the cluster and relation levels. Degrades gracefully if the extension
  is not installed (`available=false`). Adds `pg_buffercache` to the list of
  programmatically enableable extensions.

- **`analyze_distance_metric` tool (pgvector).** Samples up to
  `sample_size` (default 1000) non-NULL embeddings from
  `schema.table.column`, computes each one's L2 norm, and recommends
  a distance metric from the magnitude distribution: pre-normalised
  vectors (CV < 5%, mean ≈ 1.0) → `inner_product`; nearly-constant
  but off-unit magnitudes → `cosine` (same ranking as L2, safer
  default); variable magnitudes → `cosine` (normalises out
  heterogeneous sources). Returns the metric + a rationale + the
  underlying distribution stats. New `mcpg.vector_ops` module — first
  resident of a vector-analytics namespace separate from search
  (`textsearch`) and storage tuning (`vector_tuning`,
  `vector_tuner_advanced`). Read-only; `available=false` without the
  pgvector extension.

- **`import_vectors` tool (pgvector).** Bulk-load embeddings into a
  pgvector `vector(N)` column from JSON (array of objects) or CSV.
  Reads the column's declared `N` from the catalog up-front and
  validates every row in the payload BEFORE any INSERT runs — a
  dimension mismatch on row 1000 fails the whole call rather than
  leaving 999 partial inserts behind. CSV cells accept bracketed
  pgvector literals or comma-separated numbers; JSON accepts lists or
  literal strings. Optional parallel `id_column` for an
  `INSERT (id, embedding) VALUES (%s, %s::vector)` shape. Errors when
  the target column isn't pgvector. Write-gated (unrestricted mode).

- **Slow-call logging from the MCP layer (`MCPG_SLOW_CALL_THRESHOLD_MS`).** Logs a warning
  to the `mcpg.server` logger when any tool execution duration exceeds the configured threshold.
  Defaults to `1000` ms. A value of `0` or less disables this logging.

- **Structured JSON logging toggle (`MCPG_LOG_FORMAT`).** Adds an opt-in structured
  JSON logging format. When `MCPG_LOG_FORMAT=json` is set, all logging output from the
  `mcpg` server is formatted as a structured JSON object. Standard log messages carry
  `timestamp`, `level`, `logger`, and `message` keys, while `mcpg.audit` tool calls merge
  the audit payload (`tool`, `status`, `arguments`, `error`) directly into the top level.

- **`walk_blocking_chains` tool (deadlock cycle walker).** Walks and reconstructs
  the active lock-wait graph of the database using `pg_blocking_pids`. Identifies
  all simple deadlock cycles, linear blocking paths leading to root blockers or
  cycles, list of root blocker PIDs, and renders a styling-annotated Mermaid
  flowchart representing the lock dependency graph. Read-only.

- **`generate_schema_docs` tool (schema documentation).** Generates a
  comprehensive Markdown catalog reference for a database schema's
  tables, views, foreign tables, custom enums, constraints, indexes,
  and comments. Supports an optional `include_samples` flag to sample
  and display the first few non-null, distinct, truncated values for
  each column. Gated under heavy diagnostics (`MCPG_ENABLE_HEAVY_DIAGNOSTICS`)
  and supports caching.

- **`mmr_search` tool (pgvector).** Diversity-aware vector search:
  fetches `fetch_k` nearest candidates by pgvector distance, then
  re-ranks with Maximal Marginal Relevance to return `k` rows that
  are relevant but not near-duplicates — better LLM context than raw
  top-k. `lambda_mult` (0–1) trades relevance for diversity; both the
  relevance and diversity terms are cosine similarities computed
  in-process over candidate embeddings, so the result is independent
  of the recall-pass `metric`. Each hit carries its `relevance`,
  `mmr_score`, and selection `rank`. Read-only; `available=false`
  without the pgvector extension.

- **Pluggable secrets backend (`MCPG_SECRETS_BACKEND`).** A
  `SecretsProvider` abstraction (`mcpg.secrets`) that the secrets read
  in `load_settings` route through — the NL→SQL provider API
  keys, `MCPG_HTTP_AUTH_TOKEN`, and `MCPG_AUDIT_HMAC_KEY`. Two
  backends ship: `env` (default — unchanged behaviour, zero new
  deps) and `file`, which overlays a JSON (or YAML, when PyYAML is
  importable) `name → value` map from `MCPG_SECRETS_FILE_PATH` on
  top of the environment (a name in the file wins; anything absent
  falls back to its env var). Cloud backends (Vault / AWS / GCP)
  will follow behind optional extras using the same switch.
  `Settings.secrets_backend` records the active choice (values never
  appear in `repr`).

- **`verify_connection_encryption` tool.** Reports whether MCPg's own
  connection to PostgreSQL is TLS-encrypted — negotiated protocol
  version, cipher, and key bits from `pg_stat_ssl` — plus a
  cluster-wide encrypted/unencrypted backend tally. A runtime
  complement to the startup TLS-enforcement check. Read-only;
  available in every access mode.

- **`prune_audit_events` retention tool.** Deletes persisted audit
  events older than `older_than_days` from `mcpg_audit.events`, a
  cron-friendly cap on the otherwise-unbounded audit table. Returns
  the number deleted, the cutoff timestamp, and rows remaining.
  Refuses to run when `MCPG_AUDIT_INTEGRITY` is enabled (pruning
  would break the HMAC signature chain). Write-gated (unrestricted
  mode).

- **Subprocess hardening for the shell-gated PG binaries.**
  `run_pg_binary` now (a) validates the resolved `pg_dump` /
  `pg_restore` / `psql` directory against
  `MCPG_SUBPROCESS_BIN_ALLOWLIST` (empty = trust `PATH`), rejecting a
  PATH shim in an untrusted directory while still allowing distro
  `pg_dump -> pg_wrapper` symlinks; (b) applies `RLIMIT_CPU` /
  `RLIMIT_AS` via a `preexec_fn` when `MCPG_SUBPROCESS_CPU_SECONDS` /
  `MCPG_SUBPROCESS_MEMORY_MB` are set (POSIX only); and (c) spawns in
  a throwaway temp working directory. All opt-in; defaults preserve
  prior behaviour.

- **Opt-in per-request HTTP timeout.**
  `MCPG_HTTP_REQUEST_TIMEOUT_SECONDS` (default `0` = disabled) caps
  wall-clock time per request on the HTTP transports, returning `504`
  on expiry. Disabled by default so long-lived SSE / streamable-http
  streams keep working; intended for plain request/response
  deployments wanting a DoS backstop. Completes the HTTP-hardening
  set started in the security-diagnostics release.

- **Advanced security hardening, lifecycles & diagnostics (#37).**
  HTTP hardening middleware (security headers, request-size limit,
  CORS allowlist); graceful-shutdown draining of in-flight tool calls
  (`MCPG_SHUTDOWN_DRAIN_SECONDS`); audit-log HMAC integrity chain with
  the `verify_audit_chain` tool (`MCPG_AUDIT_INTEGRITY` +
  `MCPG_AUDIT_HMAC_KEY`); a redundant-index advisor; and an
  `analyze_hnsw_recall` pgvector tuner.

- **Adaptive caching, feature flags & related (#36).** See the PR for
  detail.

- **Multi-provider routing for `translate_nl_to_sql`.** MCPg now
  auto-discovers every configured NL→SQL provider from the
  environment at startup (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`,
  `GEMINI_API_KEY` / `GOOGLE_API_KEY`) — each one becomes callable
  through the tool, not just the configured default. The tool gains
  an optional `provider="anthropic"|"openai"|"gemini"` argument so a
  caller can route per-call across configured providers; without it,
  MCPg falls back to `MCPG_NL2SQL_PROVIDER` (the default), then to
  the first available in preference order **anthropic → openai →
  gemini**. `get_server_info` surfaces `nl2sql_default_provider` and
  `nl2sql_available_providers` so agents can introspect.

  Enables the "one MCPg server, many MCP clients" deployment shape:
  set every vendor key on the host, run one MCPg over HTTP, let each
  agent / IDE pick its preferred LLM per call.

### Changed

- **`Settings.nl2sql_api_key` (single value) → `Settings.nl2sql_api_keys`
  (tuple of `(provider, key)` pairs).** Backward-incompatible only
  for code that imports `Settings` directly — the env-var surface
  stays compatible: `MCPG_NL2SQL_PROVIDER` + vendor-conventional env
  vars still work as before, and `MCPG_NL2SQL_API_KEY` (when set)
  still supplies the key for the configured default provider.
  `MCPG_NL2SQL_API_KEY` now requires `MCPG_NL2SQL_PROVIDER` to also
  be set (MCPg can't tell which provider a stray key belongs to);
  startup fails with a clear message if only the key is set.

- **`MCPG_NL2SQL_PROVIDER` is now optional** when at least one
  vendor key is in the env — MCPg auto-picks a default. Setting it
  explicitly still pins the default.

## [0.5.1] - 2026-05-29

Inaugural PyPI release. Three landings since 0.5.0: security
hardening, license switch to MIT, and the packaging surface needed
to publish to PyPI.

### Added

- **`mcpg --version` (`mcpg -V`) flag.** Prints `mcpg <version>` so
  bug reporters can paste the line `SECURITY.md` asks for. Backed
  by `mcpg.__version__`.

- **PyPI publishing pipeline.** New `.github/workflows/publish.yml`
  triggers on `v*.*.*` tag pushes and runs: build → twine check →
  TestPyPI upload → install-smoke against the published TestPyPI
  artifact (deps resolved from real PyPI first, then `mcpg` with
  `--no-deps` from TestPyPI — closes a dependency-confusion vector)
  → reviewer-gated PyPI upload via Trusted Publishing OIDC → cut a
  GitHub Release with notes pulled from `CHANGELOG.md`. The full
  playbook lives at `docs/release-process.md`.

- **`pyproject.toml` packaging metadata.** Adds `authors`,
  `maintainers`, `keywords`, `classifiers`, `[project.urls]`
  (Homepage / Documentation / Repository / Issues / Changelog /
  Release notes / Security), and `[tool.hatch.build.targets.sdist]`
  to keep the sdist tight. Adds `build>=1.2` + `twine>=5.1` to the
  `dev` dep group.

- **"Install from PyPI" section in `docs/installation.md`.**
  Covers both `pip install mcpg` and `uv tool install mcpg`.

- **Per-session `statement_timeout` / `lock_timeout`** (PR #32).
  Every checked-out pool connection has
  `statement_timeout=MCPG_STATEMENT_TIMEOUT_MS` (default 30000) and
  `lock_timeout=MCPG_LOCK_TIMEOUT_MS` (default 5000) applied once
  per connection via a single batched `SET` — runaway queries and
  hanging lock waits self-terminate without operator intervention.
  Applies to the primary pool and every replica pool.

### Changed

- **Hardened multi-stage Docker image** (PR #32). New runtime stage
  drops the build toolchain entirely; runs as a non-root user
  (`uid=10001 / gid=10001`) with a `nologin` shell. Application
  files stay owned by root and read-only to the `mcpg` user so a
  remote-code-execution bug can't modify the application on disk
  to persist. Entrypoint switches from `uv run` to `python -m mcpg`
  for a smaller process tree.

### Security

- **PG TLS enforcement at startup.** `load_settings` now refuses to
  start when `MCPG_DATABASE_URL` (or any entry in
  `MCPG_REPLICA_URLS`) points at a non-loopback host with an
  `sslmode` of `disable` / `allow` / `prefer` (or no `sslmode` set —
  libpq's default falls back to plaintext). Uses
  `psycopg.conninfo.conninfo_to_dict` so the check covers both URI
  DSNs and keyword/value DSNs (e.g. `host=db sslmode=disable`) plus
  failover multi-host URIs (e.g. `postgresql://h1,h2/db`); the
  earlier `urllib.parse`-based path silently bypassed the check on
  both shapes. DSNs with no explicit host are refused too — libpq
  can resolve `PGHOST` to a non-loopback default. Bypassed with the
  explicit opt-out `MCPG_ALLOW_INSECURE_TLS=true`. Loopback hosts
  (`localhost`, `127.0.0.1`, `::1`) are exempt. Replica errors
  identify the offending index (`MCPG_REPLICA_URLS[1]`) for
  diagnostics.

  > **Upgrade note.** This is a default-tightening change. Any
  > deployment already configured with a remote DSN whose `sslmode`
  > is `disable` / `allow` / `prefer` (or unset) will fail to
  > start after upgrade. Either set `sslmode=require` (or
  > `verify-ca` / `verify-full`) in the DSN — strongly recommended —
  > or opt out with `MCPG_ALLOW_INSECURE_TLS=true`.

- **Tool-argument audit redaction upgraded to regex pattern match.**
  `mcpg.audit.redact_arguments` and the persisted audit-trail
  walker (`mcpg.audit_trail._redact`) now share a case-insensitive
  regex matched via `re.search` against argument key names, so
  `password` also masks `PGPASSWORD` / `user_password` /
  `app.password`. Default patterns: `password`, `passwd`, `secret`,
  `token`, `api[_-]?key`, `bearer`, `authorization`, `database_url`,
  `dsn`, `conninfo`. Operators extend the list via
  `MCPG_AUDIT_REDACT_KEYS` (comma-separated regex fragments). Walks
  nested dicts / lists / tuples so credentials buried in result
  payloads are masked too.

- **Supply-chain CI hardening (dependency audit fix).** The
  `security` job in `.github/workflows/ci.yml` was invoking
  `uv audit` — a subcommand `uv` does not provide — so the
  dependency-vulnerability step has been a silent no-op since it
  was added. Replaced with `pip-audit --strict` over the
  `uv export`-resolved runtime requirements; the existing bandit
  SAST step is unchanged. Adds `pip-audit>=2.7` to the `dev`
  dependency group.

- **Vulnerability-reporting policy + hardening roadmap shipped.**
  New `SECURITY.md` at the repo root documents supported versions,
  the reporting address (`devopam@gmail.com`), the 3-business-day
  acknowledgement target, and the 90-day coordinated-disclosure
  window. New `docs/security-hardening.md` is a living checklist
  of robust-security features with status indicators
  (`✅` shipped / `🟡` partial / `⬜` queued) covering what's on
  `main` today plus the queued items (HTTP request limits +
  security headers, audit-log HMAC chain, pluggable secrets
  backend, subprocess hardening, graceful shutdown).

### Changed

- **License: relicensed from AGPL-3.0-or-later to MIT.** New `LICENSE`
  at the repo root carries the standard MIT text. `pyproject.toml`
  `license` field, `NOTICE`, ADR-0001, and the README "License" section
  updated to match. The vendored SQL-safety kernel at
  `src/mcpg/_vendor/sql/` is and remains MIT-licensed; no upstream
  attribution changed. No code surface changed.

### Added

- **Apache AGE graph + Cypher support** (PR #24). Six new tools
  wired into the read / DDL surfaces:
  - `list_graphs()` and `describe_graph(graph_name)` read
    `ag_catalog`, returning the graphs in the database plus per-graph
    label / edge / property statistics. Read-only.
  - `run_cypher(graph_name, cypher_query)` executes arbitrary
    Cypher against a named graph and returns a typed result
    (`columns` / `rows` / `row_count`). The `graph_name` identifier
    is validated (alphanumeric / underscores, not starting with a
    digit). The query is scanned for write keywords (`CREATE` /
    `SET` / `DELETE` / `REMOVE` / `MERGE`) and gated under the
    WRITE capability when any are present — reads stay under READ.
  - `generate_graph_diagram(graph_name, max_labels=50)` emits a
    Mermaid graph of label-to-label relationships — the graph
    equivalent of `generate_schema_diagram`.
  - `create_graph(graph_name)` / `drop_graph(graph_name,
    cascade=true)` are DDL, gated under unrestricted +
    `MCPG_ALLOW_DDL`.
  - Composes with the existing advisor surface — `run_advisors`
    now reports a `recommend_graph_indices` rule when AGE labels
    lack a property-search index that an expected access pattern
    would need.

- **Read-replica routing** (Shortlist 1.6). When `MCPG_REPLICA_URLS`
  is set (comma-separated DSN list), every `force_readonly=True`
  query is round-robin routed to a healthy replica; writes always
  go to the primary. New `mcpg.replicas` module owns per-replica
  pools + degraded-replica state with a 30s retry window; replica
  connection failures at startup are logged + marked degraded
  individually rather than aborting startup. Composes with the
  Phase-1.4 tenancy driver — each replica gets its own
  `TenantSqlDriver`. New `list_replicas` MCP tool reports index /
  password-obfuscated DSN / degraded / last_error /
  seconds_until_retry per replica. Routing decisions land in
  Prometheus metrics under `mcpg_tool_calls_total` with synthetic
  tool name `__replica_route` and statuses `primary` /
  `primary_no_healthy` / `fallback` / `replica_<n>`.

- **OIDC bearer-token validation** (Shortlist 6.5). New
  `MCPG_AUTH_MODE=oidc` swaps the static-token compare for full JWT
  validation against an OIDC issuer's JWKS. New `mcpg.oidc.OIDCVerifier`
  fetches the discovery doc on first use (cached), caches JWKS keys
  via `PyJWKClient` (default 1h), and validates each request's JWT
  against signature + iss + aud + exp + nbf with 30s clock leeway.
  Only asymmetric algorithms (RS256/RS384/RS512 + ES256/ES384/ES512)
  are accepted — HS-family is excluded to preserve the OIDC trust
  model. When `MCPG_OIDC_ROLE_CLAIM` is set the claim's value is
  validated as a safe PG identifier and stashed in the same
  `current_role` ContextVar the X-MCPG-Role middleware uses, so the
  tenanted driver issues `SET LOCAL ROLE "<role>"` for the request.
  Adds `pyjwt[crypto]` as a runtime dependency. The static
  `MCPG_HTTP_AUTH_TOKEN` path is unchanged when `MCPG_AUTH_MODE=static`
  (the default).

- **Docs refresh** — `docs/tour.md` tool count 90 → 108 + new
  sections for cursors / linting / RLS / replicas / NL→SQL.
  `docs/cookbook.md` adds two new recipes (replica routing,
  OIDC). README headline updated.

## [0.5.0] - 2026-05-27

Thirty-three new MCP tools and four major runtime features, closing
the full `docs/feature-shortlist.md` (**Tier A + Tier B + Tier C**)
plus an NL→SQL helper. Brings the total MCP tool surface from **74
to 107** and adds: HTTP transport bearer-token auth, Prometheus
`/metrics`, TimescaleDB wrappers, hybrid (vector + FTS) search,
per-request `SET ROLE` multi-tenancy, server-side cursors, RLS
testing, synthetic test-data generation, FK cascade graphs, and a
natural-language → SQL helper.

### Headline features

- **Per-request multi-tenancy.** `MCPG_DEFAULT_ROLE` + `X-MCPG-Role`
  header drive a `TenantSqlDriver` that wraps every query in
  `BEGIN ... SET LOCAL ROLE "<role>" ...` so one MCPg process can
  serve N tenants from a single connection pool. Role names
  validated, allowlist via `MCPG_ALLOWED_ROLES`.
- **HTTP transport bearer-token auth + Prometheus `/metrics`.**
  `MCPG_HTTP_AUTH_TOKEN` gates the streamable-http / sse surface;
  `/metrics`, `/healthz`, `/readyz` are exempt so a Prometheus
  scraper doesn't hold the MCP credential.
- **NL→SQL.** `translate_nl_to_sql` sends a schema brief to a
  pluggable LLM provider (Anthropic / OpenAI / Gemini), parses the
  JSON response, and optionally executes the generated SQL through
  the existing `SafeSqlDriver` allowlist.
- **Server-side cursors** via a `CursorManager` holding dedicated
  per-cursor connections — pageable reads through millions of rows
  without starving the main pool.

### Added

- **Tier-A milestone closed** — three picks from
  `docs/feature-shortlist.md` shipped together. Tool surface 84 → 90.
  - **HTTP transport bearer-token auth** (shortlist 1.1). New
    `mcpg.http_runtime` module wraps FastMCP's `streamable_http_app()`
    / `sse_app()` with an ASGI `_BearerAuthMiddleware`. When
    `MCPG_HTTP_AUTH_TOKEN` is set, every request needs
    `Authorization: Bearer <token>` (constant-time compared via
    `hmac.compare_digest`); missing / wrong tokens get a 401 with
    `WWW-Authenticate: Bearer realm="mcpg"`. `/metrics`, `/healthz`,
    and `/readyz` are exempt so a Prometheus scraper / load-balancer
    probe doesn't need the MCP token. New settings field
    `Settings.http_auth_token`. The `stdio` transport is unaffected
    (no HTTP surface). The runtime logs a WARNING when an HTTP
    transport starts without a token.
  - **Prometheus `/metrics` endpoint + `get_metrics_exposition` tool**
    (shortlist 2.1). New `mcpg.observability` module records every
    `call_tool` invocation in an in-process `Metrics` store and
    renders the standard text-exposition format (v0.0.4) — zero
    runtime dependency. Three series: `mcpg_tool_calls_total{tool,
    status}` (counter), `mcpg_tool_duration_seconds_bucket{tool,le}`
    (histogram with default Prometheus buckets + 30s/60s overflow),
    `mcpg_tool_duration_seconds_sum/_count{tool}`. `AuditedFastMCP`
    times every tool call and records (`ok` | `error`) +
    wall-clock seconds. The new `get_metrics_exposition` MCP tool
    returns the same payload over the MCP protocol for stdio
    transports where `/metrics` isn't reachable.
  - **TimescaleDB hypertable wrappers** (shortlist 4.2). New
    `mcpg.timescaledb` module adds five tools — two read-only
    (`list_hypertables`, `list_chunks`) plus three DDL-gated writes
    (`create_hypertable`, `add_compression_policy`,
    `add_retention_policy`). Every interval / identifier is
    allowlist-validated before being inlined into SQL (TimescaleDB's
    management functions take interval expressions as positional
    args, not bound params). Each tool degrades to
    `available=False` when the `timescaledb` extension is missing —
    same pattern as the existing pg_trgm / pgvector / postgis
    integrations.

- **Tier-B milestone closed** — four picks from the feature shortlist
  shipped together. Tool surface 90 → 93 plus the runtime tenancy
  feature.
  - **`find_sensitive_columns`** (6.2). Scans `pg_attribute` for
    columns whose names or types look like they hold PII / secrets:
    seven categories (credential, financial, contact, identifier,
    health, government_id, location) with high / medium / low
    confidence. Pure heuristic — no row sampling. Lives in
    `mcpg.advisors`.
  - **`detect_n_plus_one`** (8.4). Walks `pg_stat_statements` for
    the classic N+1 shape: query templates called hundreds-to-
    thousands of times, each returning ≤ `max_rows_per_call` rows
    and accumulating ≥ `min_total_ms` of wall-clock time. Sorted
    by total time desc; degrades to `available=false` on databases
    without `pg_stat_statements`.
  - **`validate_migration`** (9.2). Applies `candidate_sql` to a
    TRANSIENT shadow of `target_schema` pre-populated with up to
    `sample_rows_per_table` rows from each base table. Catches
    failure modes a structural diff misses: NOT NULL added to a
    column with NULLs, CHECK constraints violated by live rows,
    type narrowings that fail. Always drops the shadow before
    returning. Gated under MIGRATE.
  - **Per-request `SET ROLE` multi-tenancy** (1.4). New
    `mcpg.tenancy.TenantSqlDriver` subclasses the vendored driver
    and wraps every query in an explicit transaction with
    `SET LOCAL ROLE "<role>"`. Role resolved per-request from the
    `X-MCPG-Role` header (HTTP only) or falls back to
    `MCPG_DEFAULT_ROLE`. Role names validated against
    `[A-Za-z_][A-Za-z0-9_]*`; `MCPG_ALLOWED_ROLES` configures an
    allowlist enforced both at startup (default must be in it) and
    per request (403 if not in it). `SET LOCAL` auto-resets at txn
    end — no state leak into the pool. `_TenantRoleMiddleware` sits
    above bearer auth so unauthenticated requests can't reach the
    role parser.

- **Tier-C milestone closed** — every remaining pick from the
  shortlist. Tool surface 93 → 106 (13 new tools), plus a small
  follow-up fix.
  - **Catalog readers** — `list_generated_columns` (4.7) reads
    `pg_attribute.attgenerated` for stored-generated columns;
    `list_locks` + `find_blocking_chains` (4.5, new module
    `mcpg.locks`) join `pg_locks` / `pg_blocking_pids` with
    `pg_stat_activity`; `read_pg_stat_io` (4.3, new module
    `mcpg.io_stats`) wraps the PG16+ I/O stats view (degrades on
    14/15).
  - **`lint_naming_conventions`** (8.1, new module `mcpg.naming`).
    Detects the majority case style per schema and per table
    (snake_case / camelCase / PascalCase / SCREAMING_SNAKE), flags
    outliers, plus an index-prefix rule.
  - **`generate_fk_cascade_graph`** (8.5). Mermaid `graph LR` of
    foreign-key cascade chains; only CASCADE / SET NULL / SET
    DEFAULT FKs by default. Cross-schema targets get their schema
    prefix preserved.
  - **`run_select_parallel`** (3.4). Up to `parallel_limit`
    concurrent SELECTs via `asyncio.gather`; each goes through the
    same safety allowlist as `run_select`; one bad query doesn't
    abort the others.
  - **Server-side cursors** (3.1, new module `mcpg.cursors`). Four
    tools — `open_cursor`, `fetch_cursor`, `close_cursor`,
    `list_cursors`. Each cursor holds a DEDICATED psycopg
    connection (not a pool checkout) inside a `READ ONLY`
    transaction, with a per-cursor `asyncio.Lock` so concurrent
    fetch / close on the same cursor can't corrupt the wire
    protocol. Hard cap of 16 concurrent cursors; 5-min idle TTL
    with lazy sweep.
  - **`test_rls_for_role`** (4.8, new module `mcpg.rls`). Runs a
    SELECT as a target role inside `READ ONLY` + `SET LOCAL ROLE`,
    reports applicable policies, visible row count, and a bounded
    sample. Identifier-validated.
  - **`generate_test_data`** (10.3, new module `mcpg.test_data`).
    Produces synthetic INSERT statements honouring column type,
    NOT NULL, DEFAULT. Deterministic with a seed; covers numeric /
    text / boolean / date / timestamp / json / uuid types.
    Unsupported types (geometry, hstore, vector, ...) listed in
    `skipped_columns`. Does NOT execute — returns SQL for review.

- **NL → SQL helper** (shortlist 10.2). New `mcpg.nl2sql` module
  with a pluggable `LLMProvider` (Anthropic / OpenAI / Gemini)
  speaking each vendor's HTTPS API via `httpx` — no SDK dependency.
  `translate_nl_to_sql(question, schema, execute=False, ...)`
  gathers a compact schema brief (tables, columns, FKs), asks the
  configured model to emit JSON with `sql` + `explanation`, and —
  when `execute=true` — passes the generated SQL through
  `SafeSqlDriver` before running. Writes / DDL / multi-statement
  input rejected even if the model produced them. New settings:
  `MCPG_NL2SQL_PROVIDER` / `MCPG_NL2SQL_API_KEY` (with vendor-env
  fallbacks) / `MCPG_NL2SQL_MODEL` / `MCPG_NL2SQL_BASE_URL` /
  `MCPG_NL2SQL_MAX_TOKENS` (hard cap 16384). API key never appears
  in `repr(Settings)`.

- **Agent cookbook** (`docs/cookbook.md`). Practical recipes for
  common workflows: schema discovery, slow-query diagnosis,
  migration safety, cursor streaming, multi-tenancy, NL→SQL,
  observability scraping, RLS testing, data import / export,
  ORM model emission, TimescaleDB inspection. Linked from the
  README and the docs index.

- Three new agent-UX-focused tools (more Tier-A picks). Tool surface
  81 → 84. All read-only.
  - **`summarize_table`** — one-stop snapshot of a table: columns,
    primary key, foreign keys, every other constraint, indexes,
    storage / row-count / last-vacuum/analyze stats, and an optional
    short row sample. Replaces what would otherwise be 4-5
    individual tool calls. Lives in new module `mcpg.composite`.
  - **`why_is_this_slow`** — one-call diagnosis: runs
    `EXPLAIN (FORMAT JSON)` (does NOT execute the query), walks the
    plan tree, snapshots concurrent active queries and blocking
    lock pairs, reads the cluster-wide cache hit ratio, and
    produces categorised suggestions (plan / contention / cache /
    maintenance). Safe to run on a statement the agent doesn't
    want to materialise yet. Lives in `mcpg.composite`.
  - **`find_unused_objects`** — scans `pg_stat_user_tables` and
    `pg_stat_user_indexes` for tables/indexes with zero scans since
    stats were last reset. Tables also need zero writes (the row
    never moved) to qualify; indexes backing PRIMARY KEY / UNIQUE
    constraints are excluded since PG needs them for enforcement.
    Returns context (scan + write counts, size, definition) so the
    agent can decide whether the object is safe to drop. Documented
    as a SIGNAL not a verdict — recent stats resets produce false
    positives. Lives in `mcpg.advisors` alongside `run_advisors`.

- Three new pgvector tools (Tier-A picks from the feature shortlist).
  Tool surface 78 → 81. All read-only; all extend `mcpg.textsearch`
  alongside the existing `vector_search` / `recommend_vector_index`
  family.
  - **`hybrid_search`** — fuses vector and full-text ranking via
    reciprocal-rank fusion (RRF). Pulls `candidate_pool` candidates
    from each source (vector k-NN on `vector_column`, FTS via
    `websearch_to_tsquery` on `text_column`), then merges them with
    `score = Σ 1/(rrf_k + rank)`. Each match carries `vector_rank`,
    `fts_rank`, the fused `rrf_score`, and the original distance +
    ts_rank values. Tunables: `metric`, `text_config`,
    `candidate_pool` (default 50), `rrf_k` (default 60), `limit`.
    Closes the biggest unmet need in agentic RAG: pure vector
    misses keyword/identifier matches, pure FTS misses semantic
    synonyms.
  - **`vector_range_search`** — finds every row within
    `max_distance` of a query vector (not top-k). Useful for
    de-duplication, similarity gating, clustering pre-passes.
    Results still ordered by distance and capped at `limit` so a
    too-loose threshold cannot pull the whole table.
  - **`recommend_vector_quantization`** — scans a schema for
    `vector(N)` columns whose storage could shrink by switching to
    pgvector v0.7+'s `halfvec(N)` (16-bit float). Returns
    per-column current vs suggested bytes, the savings ratio, and a
    rationale. Skips columns that are already non-`vector` and
    small tables where the absolute saving wouldn't justify the
    migration. Catalog query uses `pg_attribute.atttypmod` + a
    `t.typname IN ('vector','halfvec','sparsevec')` filter so PG's
    built-in `bit(N)` doesn't false-positive.

- Four more catalog → DSL exporters under the same Batch G umbrella.
  Tool surface 74 → 78. All read-only, no new capability or env-var
  gates. Coverage matches the existing exporters (Prisma / Drizzle /
  SQLAlchemy 2.0 / sqlc): base tables, columns, primary keys, single-
  column intra-schema foreign keys, enums. Cross-schema FKs and
  composite FKs are documented v1 gaps.
  - `generate_diesel_schema` — emits a Diesel ORM (Rust) `schema.rs`
    with one `table!` macro per table, `Nullable<T>` wrappers for
    nullable columns, `joinable!` lines for intra-schema FKs, and an
    `allow_tables_to_appear_in_same_query!` macro so multi-table
    joins type-check. Enum types are emitted as Text-backed wrapper
    enums in a `pg_enum` module so the output works without
    `diesel_derive_enum`.
  - `generate_jooq_config` — emits a `jooq-codegen` configuration
    XML pointing at the database. Unlike the other exporters, jOOQ
    generates Java code itself from the live database at build
    time; the artefact here is the XML the user feeds to
    `mvn jooq-codegen:generate`. Includes an explicit `<includes>`
    regex naming every base table, an `<excludes>` covering MCPg's
    bookkeeping schemas, and a `<forcedType>` for every json / jsonb
    column so they map to `org.jooq.JSON` / `org.jooq.JSONB`.
  - `generate_ent_schemas` — emits Ent (Go) Schema struct files,
    one `.go` per table. Each struct lists `field.X(...)` calls,
    `edge.To(...)` lines for single-column FKs, and
    `field.Enum().Values()` for enum-typed columns. Returns a
    `{filename: source}` dict.
  - `generate_ecto_schemas` — emits Ecto (Elixir) schema modules,
    one `.ex` per table named after the singularised table
    (matching the Phoenix `lib/my_app/<singular>.ex` convention).
    Each module uses `use Ecto.Schema`, declares `@primary_key`,
    `field` for each column, `belongs_to` for single-column FKs,
    and `timestamps()` when both `inserted_at` + `updated_at`
    exist. The Elixir top-level module is configurable via the
    `app_module` arg (default `MyApp`).

## [0.4.0] - 2026-05-26

Twenty-nine new MCP tools, closing **Batches D / E / F / G** of the
post-0.3.0 roadmap (`PLAN.md` §11). Brings the total MCP tool surface
from **45 to 74** and ships the long-planned cross-cutting features:
the data-movement family, the LISTEN/NOTIFY bridge, the agent-driven
migration shadow workflow, and three new ORM-DSL exporters
(Drizzle / SQLAlchemy 2.0 / sqlc) alongside the existing Prisma one.

### Headline features

- **Batch D — data movement (5 tools).** `dump_database` /
  `restore_database` round-trip a database through `pg_dump` /
  `psql` / `pg_restore` via the ADR-0004 subprocess gate.
  `copy_table_between_databases` pipes one database's table into
  another in one shell pipeline. `import_csv` /
  `import_json` bulk-load via in-process `COPY ... FROM STDIN`
  and parametrised `executemany` — no subprocess gate needed.
- **Batch E — LISTEN/NOTIFY bridge (4 tools), ADR-0005.**
  `subscribe_channel` / `poll_notifications` /
  `unsubscribe_channel` / `list_notification_subscriptions`
  let an agent react to PostgreSQL events through a polled,
  per-subscription bounded queue. New `Capability.LISTEN` +
  `MCPG_ALLOW_LISTEN` opt-in.
- **Batch F — staged-migration workflow (4 tools), ADR-0006.**
  `prepare_migration` clones a target schema's structure into a
  shadow schema via introspection, applies a candidate SQL there,
  and runs `compare_schemas` so the agent reviews the structural
  delta. `complete_migration` lands it on the target.
  `cancel_migration` / `list_pending_migrations` round out the
  workflow. Same-database shadow (no full-DB clone). New
  `Capability.MIGRATE` reuses the existing `MCPG_ALLOW_DDL` opt-in.
- **Batch G — catalog → DSL exporters (3 new tools).**
  `generate_drizzle_schema` (Drizzle ORM TypeScript),
  `generate_sqlalchemy_models` (SQLAlchemy 2.0 declarative Python),
  `generate_sqlc_schema` (replayable plain DDL for sqlc). All
  read-only — drop into any agentic project as a starting point.

### Fixed

- PR #17 code-review findings (10 fixes across the Batches D / E / F / G
  surfaces):
  1. `restore_database` for custom/tar formats now passes
     `--dbname=postgresql:///` so pg_restore actually connects (it
     previously fell into "convert to SQL script" mode without `-d`).
  2. `ListenManager` recovers from a dead listener connection — the
     reader-loop clears `_conn` and sets `_needs_resubscribe`, the next
     subscribe opens a fresh conn and re-issues LISTEN for every active
     channel (previously the manager silently stopped delivering after
     any PG restart).
  3. Migration DDL replay only rewrites schema references on
     `foreign_key` constraints, not on every constraint type — a CHECK
     constraint whose literal happens to contain the target schema
     name (e.g. `CHECK (path LIKE 'public.%')`) is no longer corrupted.
  4. `mcpg.sqlc` enum labels are now apostrophe-escaped (PG-standard
     `''` doubling) so labels like `O'Brien` don't break the DDL.
  5. `mcpg.sqlalchemy_export` enum generator falls back to the
     functional `enum.Enum("Name", {...})` form when any label isn't a
     valid Python identifier (`in-progress`, `1st`, `class`, ...),
     keeping the generated file importable.
  6. `mcpg.drizzle` default rendering now translates PG escape rules to
     JS escape rules in the right order: `''` → `'`, backslash → `\\`,
     `"` → `\"`. Previously `'it''s'` became `"it''s"` and `'a\nb'`
     silently injected a newline.
  7. Shadow schema names are capped to fit PostgreSQL's 63-byte
     NAMEDATALEN limit, preventing silent truncation that would leak
     shadow schemas the workflow couldn't clean up.
  8. The migration shadow-workflow now refuses candidate SQL containing
     statements PG won't run inside a transaction block (CREATE INDEX
     CONCURRENTLY, VACUUM, ALTER SYSTEM, ...) with a clear error
     pointing the user at `run_ddl` instead.
  9. `mcpg.shell._write_stdin` always closes the child's stdin in a
     `finally` block — a non-`BrokenPipeError` from `write`/`drain`
     no longer leaks the pipe and wedges the child.
  10. `ListenManager.close()` bounds the `conn.close()` await at 2s so
      a libpq close hanging on a half-open socket can't wedge server
      shutdown.

- PR #17 code-review findings (10 fixes across the Batches D / E / F / G
  surfaces):
  1. `restore_database` for custom/tar formats now passes
     `--dbname=postgresql:///` so pg_restore actually connects (it
     previously fell into "convert to SQL script" mode without `-d`).
  2. `ListenManager` recovers from a dead listener connection — the
     reader-loop clears `_conn` and sets `_needs_resubscribe`, the next
     subscribe opens a fresh conn and re-issues LISTEN for every active
     channel (previously the manager silently stopped delivering after
     any PG restart).
  3. Migration DDL replay only rewrites schema references on
     `foreign_key` constraints, not on every constraint type — a CHECK
     constraint whose literal happens to contain the target schema
     name (e.g. `CHECK (path LIKE 'public.%')`) is no longer corrupted.
  4. `mcpg.sqlc` enum labels are now apostrophe-escaped (PG-standard
     `''` doubling) so labels like `O'Brien` don't break the DDL.
  5. `mcpg.sqlalchemy_export` enum generator falls back to the
     functional `enum.Enum("Name", {...})` form when any label isn't a
     valid Python identifier (`in-progress`, `1st`, `class`, ...),
     keeping the generated file importable.
  6. `mcpg.drizzle` default rendering now translates PG escape rules to
     JS escape rules in the right order: `''` → `'`, backslash → `\\`,
     `"` → `\"`. Previously `'it''s'` became `"it''s"` and `'a\nb'`
     silently injected a newline.
  7. Shadow schema names are capped to fit PostgreSQL's 63-byte
     NAMEDATALEN limit, preventing silent truncation that would leak
     shadow schemas the workflow couldn't clean up.
  8. The migration shadow-workflow now refuses candidate SQL containing
     statements PG won't run inside a transaction block (CREATE INDEX
     CONCURRENTLY, VACUUM, ALTER SYSTEM, ...) with a clear error
     pointing the user at `run_ddl` instead.
  9. `mcpg.shell._write_stdin` always closes the child's stdin in a
     `finally` block — a non-`BrokenPipeError` from `write`/`drain`
     no longer leaks the pipe and wedges the child.
  10. `ListenManager.close()` bounds the `conn.close()` await at 2s so
      a libpq close hanging on a half-open socket can't wedge server
      shutdown.

### Added

- ORM-bridge exporters — Batch G follow-ons (Phase 28b/c/d). Three
  new MCP tools sit alongside the existing `generate_prisma_schema`
  under the schema→DSL umbrella:
  - `generate_drizzle_schema` — emit a Drizzle ORM TypeScript schema
    (`drizzle-orm/pg-core`) covering tables, columns with PG-native
    types (incl. `serial`/`bigserial` from `nextval` defaults, length
    on varchar, `withTimezone` on timestamptz), single-column FKs as
    column-level `.references(() => ...)`, primary/unique/check
    constraints, indexes, defaults, and enums via `pgEnum`. The
    helper-import line is computed from what was actually emitted, so
    unused helpers don't clutter the output.
  - `generate_sqlalchemy_models` — emit a SQLAlchemy 2.0 declarative
    models file (`DeclarativeBase` + `Mapped[T]` + `mapped_column`)
    with PG types from both `sqlalchemy` core and
    `sqlalchemy.dialects.postgresql` (jsonb), single-column FKs via
    `ForeignKey("schema.table.col")`, composite uniques in
    `__table_args__`, enum types emitted as Python `enum.Enum`
    classes, and `server_default=text(...)` / `func.now()` for
    defaults. Composite FKs are a documented v1 gap.
  - `generate_sqlc_schema` — emit a sqlc-friendly `schema.sql` (plain
    DDL) ordered for clean replay: `CREATE SCHEMA` → `CREATE TYPE`
    enums → `CREATE TABLE` (columns only) → `ALTER TABLE ADD
    CONSTRAINT` (PK / unique / check / FK in that order) → `CREATE
    INDEX` for non-constraint indexes. In-process — no
    `MCPG_ALLOW_SHELL` needed.
  All three are read-only; gated by the standard READ capability.

- Staged-migration workflow — Batch F (Phase 27), per ADR-0006. New
  `mcpg.migrations` module implements Neon-style "branch the schema,
  test the migration, merge" with same-database shadow schemas (no
  `pg_dump` shell-out, no cross-batch dependency on Batch D). Four
  new MCP tools:
  - `prepare_migration(name, target_schema, candidate_sql,
    ttl_minutes=60)` clones the target schema's structure into a
    fresh `mcpg_shadow_<id>` schema via introspection-driven DDL
    replay (tables + columns, PK / UNIQUE / CHECK / FK constraints,
    indexes), applies `candidate_sql` against the shadow with
    `SET LOCAL search_path` so unqualified identifiers resolve there,
    runs `compare_schemas(target, shadow)`, and persists the staged
    row in `mcpg_migrations.staged`. Returns the migration id +
    shadow schema name + TTL + structural diff for review.
  - `complete_migration(id)` applies the candidate SQL to the
    target schema and drops the shadow. Refuses if status is not
    `prepared` or TTL has expired.
  - `cancel_migration(id)` drops the shadow and marks the row
    `cancelled`. Idempotent.
  - `list_pending_migrations()` lists prepared migrations newest
    first; sweeps any expired prepared rows before listing.
  Intra-schema FK references are rewritten to point at the shadow;
  cross-schema FKs are left pointing at the original and surface in
  the diff as removed (documented limitation per ADR-0006).
- New `Capability.MIGRATE` enum entry; the migration tools register
  under unrestricted mode + the existing `MCPG_ALLOW_DDL` opt-in
  (the underlying ops are DDL).
- New `mcpg_migrations` schema + `staged` table created idempotently
  on first migration call. State columns: `id`, `prepared_at`,
  `target_schema`, `shadow_schema`, `candidate_sql`, `status`
  (`prepared` / `completed` / `cancelled` / `expired`),
  `ttl_expires_at`, `completed_at`.

- LISTEN/NOTIFY bridge — Batch E first slice, per ADR-0005. New
  `mcpg.listen` module owns the server-lifetime subscription state.
  Four new MCP tools:
  - `subscribe_channel(channel)` opens a PostgreSQL `LISTEN` on the
    given channel (validated against the standard plain-identifier
    allowlist) and returns a subscription id. Notifications buffer
    in a per-subscription bounded queue.
  - `poll_notifications(subscription_id, timeout_ms, max_messages)`
    drains up to `max_messages` from the queue, waiting at most
    `timeout_ms` for the first one when the queue is empty. Each
    `{channel, payload, delivered_at, dropped_count}` notification
    surfaces drop count only on the first message after an overflow
    so the caller is informed exactly once.
  - `unsubscribe_channel(subscription_id)` removes a subscription;
    `UNLISTEN` fires when the last subscription on a channel is gone.
  - `list_notification_subscriptions()` reports the active
    `{subscription_id, channel}` pairs for visibility.
  A single dedicated PostgreSQL connection (separate from the request
  pool) holds every active LISTEN, opened lazily on first subscribe.
  A background `asyncio.Task` drains psycopg's notifies generator
  with a short polling timeout so subscribe/unsubscribe `execute()`
  calls can land between iterations (the psycopg connection lock
  would otherwise deadlock concurrent admin commands). Queue overflow
  drops the oldest message and surfaces `dropped_count` on the next
  poll.
- New `Capability.LISTEN` enum entry. Two new env vars:
  `MCPG_ALLOW_LISTEN` (bool, default `false`) toggling the
  subscription tool surface; `MCPG_LISTEN_QUEUE_MAX` (default 1000)
  capping per-subscription buffer size.
- `AppContext.listen_manager` exposes the manager to every tool;
  `create_server` accepts an optional `listen_manager` keyword arg so
  tests can inject a fake connection factory.

- `copy_table_between_databases` tool — copy a single table from one
  database to another by piping `pg_dump --format=custom --table=...`
  (source) into `pg_restore --format=custom --single-transaction
  --exit-on-error` (destination). Both legs run through the ADR-0004
  shell runner with separate libpq env dicts derived from the source
  and destination URLs; credentials never appear on argv. `include_schema`
  and `include_data` flags are required (no implicit default) so the
  caller can't accidentally copy the wrong half. If the captured
  pg_dump archive exceeds `MCPG_SHELL_MAX_OUTPUT_BYTES`, the tool
  raises before invoking pg_restore — a truncated custom-format archive
  would either fail obscurely or partially restore. A failed pg_dump
  short-circuits the same way, returning the dump stderr_tail with
  `restore_exit_code=-1` as a sentinel. Gated under unrestricted mode
  + `MCPG_ALLOW_SHELL`.

- `import_csv` tool — bulk-load CSV content into `schema.table` via
  `COPY ... FROM STDIN`. CSV text is sent verbatim; `header` toggles
  header-row skipping; optional `columns` restricts loading to named
  columns (each validated against the plain-identifier allowlist).
  Delimiter is restricted to a single non-newline, non-quote character
  so it cannot terminate the COPY options list early. Returns the
  server-reported row count. Gated under unrestricted mode (WRITE
  capability) — no subprocess, no `MCPG_ALLOW_SHELL` needed.
- `import_json` tool — bulk-load a JSON array of objects into
  `schema.table` via parametrised `INSERT ... executemany`. Columns
  are derived from the first row's keys (or supplied explicitly);
  nested `dict`/`list` values are JSON-serialised so they round-trip
  into `jsonb` columns; missing keys in later rows bind as `NULL`.
  Values are bound — never spliced into SQL — so they cannot inject
  statements. Gated under unrestricted mode (WRITE capability).
- `Database.copy_from_stdin` and `Database.execute_many` helpers —
  in-process plumbing for COPY FROM STDIN and `executemany`, used by
  the new import tools. The vendored `SqlDriver` exposes neither, so
  imports go through the `Database` wrapper for raw connection access.

- `restore_database` tool — restore a dump into the connected database
  via the ADR-0004 subprocess gate. `format='plain'` pipes SQL text
  through `psql --single-transaction --set=ON_ERROR_STOP=on` so a
  syntax error rolls back the whole restore; `format='custom'`/`'tar'`
  base64-decode the payload and pipe the binary archive into
  `pg_restore --single-transaction --exit-on-error`. Credentials reach
  the binary via libpq env vars; the dump bytes flow through stdin and
  are never interpolated into argv. Gated on unrestricted mode +
  `MCPG_ALLOW_SHELL`.

### Fixed

- `mcpg.shell.run_pg_binary` now writes the optional `stdin` payload
  concurrently with the stdout/stderr drain. The previous "write
  stdin after wait()" ordering would have deadlocked any subprocess
  that consumes stdin (`pg_restore`, `psql -f -`); no shipped tool
  used stdin yet, but the bug blocked `restore_database` from working.

- `dump_database` tool — wraps `pg_dump` to capture the connected
  database's schema (and optionally data) as a plain-SQL string or
  base64-encoded binary archive. Implements the ADR-0004 subprocess
  policy: argv-only invocation, allowlisted binaries, hard timeout,
  output cap with truncation flag, credentials passed via libpq env
  vars (never on the command line). Gated behind a new
  `Capability.SHELL` + `MCPG_ALLOW_SHELL` opt-in on top of
  unrestricted access mode.
- New `MCPG_ALLOW_SHELL` env var (bool, default `false`) toggling the
  whole subprocess-tool surface. Two companion knobs:
  `MCPG_SHELL_TIMEOUT_SEC` (default 60) and `MCPG_SHELL_MAX_OUTPUT_BYTES`
  (default 64 MiB).
- `Capability.SHELL` added to the policy table; required for any tool
  that invokes an external binary.
- `export_query` tool — run a read-only SQL query and serialise the
  rows to CSV or JSON. Reuses the safety checks of `run_select` and
  truncates at the supplied row limit with a `truncated` flag in the
  result so callers can paginate.
- `export_table` tool — serialise every row in a `schema.table` (up
  to the supplied limit) to CSV or JSON. Identifier names must match
  the plain SQL allowlist; anything that needs delimited-identifier
  quoting is rejected.
- `list_audit_events` tool — read recent rows from `mcpg_audit.events`
  (newest first). Returns an empty list when `MCPG_AUDIT_PERSIST` has
  never been turned on (no audit table yet). Optional tool-name filter.
- New `MCPG_AUDIT_PERSIST` env var (bool, default `false`). When on,
  every `run_write` / `run_ddl` call appends one row to
  `mcpg_audit.events` containing redacted arguments, status, error, and
  result. Persistence failures are swallowed so audit logging never
  masks the real write outcome.
- `run_ddl` gains optional `schema` / `table` hints. When both are
  supplied, the call snapshots the table's columns before and after the
  DDL and attaches the structured before/after lists to the result as a
  `SchemaDiffSnapshot`. The snapshot is also stored in the persisted
  audit row when `MCPG_AUDIT_PERSIST` is on.
- PostgreSQL 18 added to the CI test matrix (was 14–17; now 14–18). The
  integration suite runs against every supported version on every PR.
- `run_advisors` tool — runs a set of codified, catalog-driven lint
  rules against a schema and returns a typed report of findings. First
  cut covers: `missing_primary_key`, `unindexed_foreign_key` (leading-
  column heuristic), `duplicate_indexes` (same column-keys + access
  method), and `nullable_timestamp_without_tz`. Each finding carries a
  rule id, severity (`warning`/`info`), a qualified object name, and a
  human-readable message. Advisory only — no writes.
- `generate_prisma_schema` tool — read a PostgreSQL schema and emit a
  valid Prisma `.prisma` schema string, mirroring `prisma db pull` but
  driven by MCPg. Covers tables, columns, primary/foreign keys
  (including composite), unique constraints, secondary indexes, and
  enums; standard defaults (`nextval(...)` → `autoincrement()`, `now()`
  → `now()`, `gen_random_uuid()` → `uuid()`, literals) and array types
  are mapped; unmappable types (vectors, custom domains) fall back to
  `Unsupported("...")` exactly like `prisma db pull`. Views, foreign
  tables, partitions, triggers, functions, policies, and composite
  types are out of scope for v1. **First USP-tier tool — no other PG
  MCP server bridges to an ORM schema DSL.**
- `tune_vector_index` tool — recommends an `ivfflat` or `hnsw`
  configuration for a pgvector column. Reads the live row count
  (`pg_class.reltuples`) and column dimension, applies the standard
  pgvector heuristics (lists ≈ rows/1000 or sqrt for ivfflat; m
  scales with size, ef_construction with size for hnsw), and returns
  the parameters plus a ready-to-run `CREATE INDEX` statement.
- `vector_recall_at_k` tool — measures recall@k of an existing
  pgvector index by comparing its top-k results against a brute-force
  ground truth for the same query vectors. Uses pgvector's distance
  functions (`l2_distance` / `cosine_distance` / `inner_product`) as
  the non-indexed baseline; the operator form (`<->`, `<=>`, `<#>`)
  triggers the ANN index.
- `list_cron_jobs` tool — read pg_cron's `cron.job` catalog. Returns an
  empty list when pg_cron is not installed (graceful degradation).
- `schedule_cron_job` and `unschedule_cron_job` tools (write-gated) —
  thin wrappers over `cron.schedule()` / `cron.unschedule()`. Raise
  `CronError` when pg_cron is not installed.
- `partman_create_parent`, `partman_run_maintenance`,
  `partman_drop_partition` tools (write-gated) — pg_partman
  partition-set creation, periodic maintenance (forward partitions +
  retention drops), and explicit retention-based drops (time- or
  id-controlled). `partition_type` is allowlisted to
  range/list/native. Raise `PartmanError` when pg_partman is not
  installed.
- `pg_cron` and `pg_partman` added to `ENABLEABLE_EXTENSIONS` — agents
  can request enabling them (still gated on unrestricted mode +
  `MCPG_ALLOW_DDL`; pg_cron also requires server-side
  `shared_preload_libraries`).

## [0.3.0] - 2026-05-23

Twelve new MCP tools, closing Batch A of the post-0.2.0 roadmap
(`PLAN.md` §11): catalog completeness (Phase 16), schema visualisation
(Phase 17), and structural schema diff (Phase 18). Brings the total
MCP tool surface from 33 to 45 and lays the structural foundation for
Phase 27 shadow migrations.

### Added

- `list_foreign_keys` tool — every foreign key in a schema, resolved to
  its from-columns, referenced schema, referenced table, and
  to-columns. The two column arrays are aligned by ordinal position.
- `generate_schema_diagram` tool — renders a Mermaid ER diagram for a
  schema (entities with PK/FK column markers, edges parent → child).
  Views and foreign tables are excluded; partitions are excluded by
  default and can be included with ``include_partitions=true``.
- `compare_schemas` tool — structural diff between two schemas. Reports
  tables / columns / indexes / constraints / foreign keys as added,
  removed, or changed; column changes include the list of differing
  ColumnInfo fields. Object identity is by name; renames surface as a
  paired add + remove. Foundation for the Phase-27 shadow-migration
  workflow.
- `list_constraints` tool — a table's primary-key, foreign-key, unique,
  check, and exclusion constraints.
- `list_views` tool — the views and materialized views in a schema, with
  their definitions.
- `list_functions` tool — the functions and procedures in a schema, with
  kind, arguments, return type, and language.
- `list_triggers` tool — the user-defined triggers on a table.
- `list_sequences` tool — the sequences in a schema, with each sequence's
  data type, range, increment, cycle flag, and last value.
- `list_partitions` tool — how a table is partitioned (range, list, or
  hash) and its partitions, each with its bound expression.
- `list_policies` tool — the Row-Level-Security policies on a table, with
  each policy's command, permissive flag, roles, and predicates, plus
  whether row security is enabled on the table.
- `list_roles` tool — the database roles and their attributes (superuser,
  create-role/db, login, replication, bypass-RLS, connection limit, and
  role membership).
- `list_grants` tool — the privileges granted on a table, with each
  grant's grantee, privilege, grantable flag, and grantor.
- `list_active_queries` tool — the queries currently running on the
  server, each with its wait event, duration, and blocking PIDs.
- `check_database_health` gains two checks — replication lag (how far
  connected standbys trail) and table bloat (tables far larger than their
  estimated minimum size).
- `run_maintenance` tool — runs `VACUUM` or `ANALYZE` against one table;
  requires unrestricted mode. Runs on an autocommit connection, since
  `VACUUM` cannot run inside a transaction.
- `cancel_query` and `terminate_backend` tools — signal a backend PID to
  cancel its current query or close its connection; require unrestricted
  mode.
- `list_enums`, `list_domains`, `list_composite_types` tools — the
  user-defined types in a schema. Composite types report each attribute
  with its rendered type; the catalog's implicit table row-types are
  excluded.
- `list_foreign_data_wrappers`, `list_foreign_servers`,
  `list_foreign_tables`, `list_user_mappings` tools — the FDW catalog,
  with each entry's options array parsed into a typed dict.
- `list_publications` and `list_subscriptions` tools — read-only view of
  logical-replication publications (with the tables and operations they
  cover) and subscriptions; reading subscriptions requires superuser, by
  PostgreSQL design.
- `postgres_fdw` added to `ENABLEABLE_EXTENSIONS` — agents can now
  enable the wrapper they can already introspect (gated on unrestricted
  mode + `MCPG_ALLOW_DDL`).

### Changed

- `list_tables` now flags each table with `partitioned` (a partitioned
  parent) and `is_partition` (itself a partition).
- `list_indexes` now flags each index with `partitioned` (a
  partitioned-index template).
- `recommend_indexes` now rolls a flagged partition up to its partitioned
  parent — summing scan and row counts and setting a `partitioned` flag —
  since an index created on the parent propagates to every partition.
- The "every introspection tool is callable" check moved from the unit
  suite (fakes-only) to the integration suite — it now runs against the
  real catalog across the PG 14–17 CI matrix, closing a trust gap the
  unit-level fake driver couldn't reach.

## [0.2.0] - 2026-05-21

Extension support: index-method intelligence, extension management, and
similarity-search tools (trigram, full-text, pgvector, PostGIS) — six new
tools, each degrading gracefully when its extension is absent.

### Added

- `list_available_extensions` tool — lists every extension available to the
  database with its installed-vs-available status.
- `enable_extension` tool — enables an allowlisted PostgreSQL extension;
  requires unrestricted mode and `MCPG_ALLOW_DDL`.
- `fuzzy_search` tool — ranks a text column by `pg_trgm` trigram similarity
  to a search term, with a `word` mode (fragment matching, the default) and
  a `full` mode (whole-string comparison).
- `full_text_search` tool — ranks documents with PostgreSQL's built-in
  `tsvector`/`tsquery` full-text search.
- `vector_search` tool — finds the rows nearest to a query vector by
  `pgvector` distance (`l2`, `cosine`, or `inner_product`).
- `geo_search` tool — finds the rows nearest to a lon/lat point by PostGIS
  distance.

### Changed

- `list_indexes` now reports each index's access method (`btree`, `gin`,
  `gist`, `brin`, `hash`, `spgist`).
- `recommend_indexes` now suggests per-column index types from column data
  types — GIN for `jsonb`/array columns, trigram GIN for text columns.
- `describe_table` now reads the catalog directly and reports the
  `pgvector` dimension for `vector(N)` columns.
- Documentation reorganised into living guides: `docs/installation.md`,
  `docs/user-guide.md`, and `docs/architecture.md` (replacing `docs/usage.md`).

## [0.1.0] - 2026-05-21

First release: a production-grade PostgreSQL MCP server with 14 tools across
introspection, querying, writes, and tuning — read-only by default, every
statement validated, every tool call audited.

### Added

- Project plan, phased roadmap, and session-resume protocol (`PLAN.md`,
  `docs/PROGRESS.md`).
- ADR-0001 (build approach: hard-fork) and ADR-0002 (technology stack).
- Vendored the self-contained `sql/` SQL-safety kernel from
  `crystaldba/postgres-mcp` @ `07eb329` (MIT) into `src/mcpg/_vendor/sql/`,
  with the upstream unit tests that port cleanly.
- Project scaffold: `pyproject.toml`, packaging, `ruff`/`mypy`/`pytest`/
  coverage configuration, `NOTICE`.
- GitHub Actions CI (`.github/workflows/ci.yml`): lint, format, type-check,
  and test jobs.
- `CONTRIBUTING.md`, local `pre-commit` hooks, and GitHub issue/PR templates.
- Env-driven configuration (`mcpg.config`): `Settings`, `AccessMode`,
  `Transport`, and `load_settings`. Read-only is the default access mode and
  the settings repr redacts database credentials.
- Database connection lifecycle (`mcpg.database`): `Database` wraps the pool
  with connect/close, async-context-manager support, and a typed
  `DatabaseError`.
- MCP server bootstrap (`mcpg.server`): `create_server` builds a configured
  `FastMCP` whose lifespan owns the settings and database (no global state);
  `run` serves over the stdio, streamable-HTTP, or SSE transport.
- First MCP tool, `get_server_info` (`mcpg.tools`): reports the server
  version, access mode, transport, and database connection status.
- Console entry point: `mcpg` (and `python -m mcpg`) loads configuration
  and runs the server.
- CI now enforces the test-coverage gate (90% of authored code).
- Integration-test harness (`tests/integration/`) running against a live
  PostgreSQL; CI exercises the suite against PostgreSQL 14, 15, 16, and 17.
- Schema-introspection tools (`mcpg.introspection`): `list_schemas`,
  `list_tables`, `describe_table`, `list_indexes`, and `list_extensions`,
  using parameterised read-only catalog queries.
- Safe query execution (`mcpg.query`): the `run_select` tool validates
  agent-supplied SQL against an allowlist and runs it read-only, returning a
  typed result; unsafe statements are rejected.
- The `explain_query` tool returns a query's `EXPLAIN (FORMAT JSON)`
  execution plan without running the query.
- `run_select` caps results at a configurable `max_rows` (default 1000) and
  reports whether the result was `truncated`.
- Access-mode policy engine (`mcpg.policy`): tool registration is gated by
  capability, so the available tools depend on the configured access mode.
- Adversarial SQL-safety regression suite covering statement stacking,
  comment and transaction-control escapes, DDL/DML, `COPY`, and `DO` blocks.
- Audit logging (`mcpg.audit`): every tool invocation is logged to the
  `mcpg.audit` logger with its outcome and arguments, with secrets masked.
- Security documentation (`docs/security.md`): threat model, trust
  boundaries, mitigations, and operator responsibilities.
- Write execution (`mcpg.write`): the `run_write` tool executes a single
  validated INSERT/UPDATE/DELETE statement, available only in unrestricted
  access mode; statement stacking is rejected.
- The `run_ddl` tool executes a single validated DDL statement; it requires
  unrestricted access mode and the `MCPG_ALLOW_DDL` opt-in.
- Database health checks (`mcpg.health`): the `check_database_health` tool
  reports connection utilisation, buffer cache hit ratio, tables needing
  vacuum, and invalid indexes.
- Workload analysis (`mcpg.workload`): the `analyze_workload` tool reports
  the slowest queries via `pg_stat_statements`, degrading gracefully when
  the extension is not installed.
- Index recommendations (`mcpg.indexing`): the `recommend_indexes` tool
  flags large tables read mostly by sequential scan.
- Query plan analysis (`mcpg.query`): the `analyze_query_plan` tool
  summarises a query's execution plan — total cost, estimated rows, node
  types, and sequentially-scanned tables.
- Configurable connection-pool sizing via `MCPG_POOL_MIN_SIZE` and
  `MCPG_POOL_MAX_SIZE` (defaults 1 and 5).
- Multi-tenancy / Row-Level Security guidance in `docs/security.md`.
- Scaling documentation (`docs/scaling.md`) and a benchmark harness
  (`benchmarks/bench.py`).
- Usage guide (`docs/usage.md`), tool reference (`docs/tools.md`), and a
  `uv`-based `Dockerfile`.
