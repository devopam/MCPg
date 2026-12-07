# MCPg v0.8.5 — release notes

**Released:** 2026-12-07
**Tool surface:** **292** tools with every `MCPG_ALLOW_*` gate on (was 279); 294 with `MCPG_DYNAMIC_SESSION_INTENT` also enabled. The default read-only surface grows from 191 to **201**.
**Tests:** 3428 passed, 3 skipped (`tests/unit` + `tests/contract`); `ruff check`, `ruff format --check` and `mypy src/mcpg` clean; `bandit`, `pip-audit` and `uv audit` report nothing. The new extension suites also pass against real pg_textsearch 1.6.0 and pg_turbovec 2.16.4 on PostgreSQL 19.0 (they skip where the extension is absent, as in CI). CI on the merged changes passed on PG 14–19, WarehousePG and TimescaleDB.
**Runtime:** Python 3.12–3.14 (`requires-python >=3.12`)

A **0.8.4 → 0.8.5** release. No tool was removed or renamed. One default does change behaviour: `MCPG_POOL_CHECK_CONNECTIONS` defaults to `true`, which adds one lightweight round-trip when a connection is taken from the pool (set it to `false` to skip it). Every other new setting is opt-in or preserves the previous behaviour. It adds two extension surfaces, verified against the real extensions rather than their READMEs.

## Highlights

- **pg_turbovec** (6 tools, #381). Introspection, health, search and index creation for the quantized vector index, including pgvector `vector` / `halfvec` columns through a fixed cast expression. Built and exercised against a real 2.16.4 on PostgreSQL 19.0; [docs/pg_turbovec.md](pg_turbovec.md) records what was observed and what was not.
- **pg_textsearch** (7 tools, #382). BM25 introspection, ranking with an optional tsquery filter, statistics, maintenance and index creation. Verified against a real 1.6.0; [docs/pg_textsearch.md](pg_textsearch.md).
- **`MCPG_ALLOWED_FUNCTIONS`** (#380). Let `run_select` call trusted user-defined functions, schema-qualified, with system and dangerous functions never grantable.
- **Pool health check on checkout** (`MCPG_POOL_CHECK_CONNECTIONS`, #373 and #379) and a **pool race fix** (#377).

## Things worth knowing before you use the new tools

Both extensions behaved differently from what their issues and READMEs suggested. The findings are in the docs above; the ones that affect you most:

- **`turbovec_search` can return poor results with no error at the extension's defaults.** On clustered 100k x 64-d test data `oversample = 1` recalled only about 27% of the true top 10, and `oversample = 20` (with `rerank_multiplier = 256` on a flat index) about 97%. This was one synthetic dataset: treat it as a warning, not a promise, and measure recall on your own data. `turbovec_search` takes `oversample`, `rerank_multiplier`, `search_k` and `probes` per call, and you can set server defaults with `MCPG_TURBOVEC_OVERSAMPLE` / `_RERANK_MULTIPLIER` / `_SEARCH_K` / `_PROBES`. A result warns when `oversample` is left at 1.
- pg_turbovec indexes only vectors whose dimensionality is a **multiple of 8**, and the first query on each new connection is slow (the index is materialised into a backend-local cache).
- pg_textsearch cannot be created unless it is in **`shared_preload_libraries`**; `text_config` is required; a filter's text-search config must equal the index's `text_config` for the planner to use the index (`textsearch_run` defaults to it); BM25 statistics include rows hidden by row-level security.
- pg_textsearch and pg_search both register an access method named `bm25`, so only one can be installed per database.
- `get_textsearch_index_stats` and `get_turbovec_index_health` report whole-index figures from the extension, which include rows a tenant role cannot see under row-level security. Treat them as operator tools in multi-tenant deployments.
- Index creation for both is **refused when `MCPG_DEFAULT_ROLE` / `MCPG_ALLOWED_ROLES` is set**, because it runs as the connection login.

## Security

- OpenTelemetry 1.45.1 → 1.46.1 (GHSA-mf5v-w3w3-f6cg: quadratic-time `traceparent` parsing).
- `psycopg-pool` ≥ 3.3.2 (3.3.1 swallowed task cancellation during the checkout health check).
- Dev-only: `filelock` 4.2.4 → 4.3.3 (30 advisories).

## Changed

- CI runs PostgreSQL 19 as a regular lane on the GA image (`pgvector/pgvector:pg19` plus PostGIS); the beta scaffold is gone.
- `pglast` 8.5 → 8.9 (the SQL-safety kernel only parses and walks the AST; its adversarial and fuzz suites pass unchanged).

## Fixed

- A SQL error no longer makes later calls fail with `the pool 'pool-N' is closed` (#377).
- Unknown `database` id errors list the valid ids (#367).
- CI uses a PostgreSQL client matching the server, so `SET transaction_timeout` no longer breaks PG 14–16 dumps.

## Removed

- Smithery publishing (Smithery now rejects server updates).

## Not in this release

- A pg_textsearch leg for `hybrid_bm25_vector_search`, `audit_database` wiring for the pg_textsearch preload state, and expression/partial index creation through `create_textsearch_index` (#382 stays open).
- `vector_search` / `vector_recall_at_k` accepting a turbovec index (#381 stays open).

Full details: [CHANGELOG](../CHANGELOG.md).
