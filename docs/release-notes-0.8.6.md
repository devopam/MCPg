# MCPg v0.8.6 — release notes

**Released:** 2026-12-07
**Tool surface:** **294** tools with every `MCPG_ALLOW_*` gate on (was 292); 296 with `MCPG_DYNAMIC_SESSION_INTENT` also enabled. The default read-only surface grows from 201 to **203**.
**Tests:** 3473 passed, 3 skipped (`tests/unit` + `tests/contract`); `ruff`, `mypy`, `bandit`, `pip-audit` and `uv audit` clean. The new extension suites also pass against real pg_textsearch 1.6.0 and pg_turbovec 2.16.4 on PostgreSQL 19.0 (they skip where the extension is absent, as in CI).
**Runtime:** Python 3.12–3.14 (`requires-python >=3.12`)

A **0.8.5 → 0.8.6** follow-up. It finishes the pg_textsearch and pg_turbovec work started in 0.8.5 (#381, #382), and was verified against the real extensions (pg_textsearch 1.6.0, pg_turbovec 2.16.4, PostgreSQL 19.0). No tool was removed or renamed.

## Highlights

- **`hybrid_textsearch_vector_search`.** Fuses a pg_textsearch BM25 ranking with a pgvector ranking by Reciprocal Rank Fusion, with each row's rank in each leg.
- **`turbovec_recall_at_k`.** Measures a turbovec index against an exact scan with the tuning you pass, so you can check what `oversample` and friends buy you on your own data. It warns when the planner did not use an index (a recall of 1.0 would then prove nothing).
- **`audit_database` now covers pg_textsearch and pg_turbovec.** pg_textsearch: preload state, INVALID indexes, indexes needing compaction (the first 20 BM25 indexes only). pg_turbovec: INVALID indexes. If a pg_textsearch check cannot run, the category says so (`pg_textsearch:checks_skipped`); if the pg_turbovec index-list probe cannot run, the category is omitted, which looks the same as the extension being absent.

## Behaviour change to know about

`get_textsearch_index_stats` and `get_turbovec_index_health` are now **refused on the primary database when `MCPG_DEFAULT_ROLE`, `MCPG_ALLOWED_ROLES` or `MCPG_OIDC_ROLE_CLAIM` is set.** Their figures come from the extension and include rows that row-level security hides, with no per-role variant, so they would show a tenant counts it should not see. Deployments that use tenant roles and call these two tools will now get an error; the other pg_textsearch and pg_turbovec read tools are unaffected. A configured secondary database is not refused either: secondaries apply no tenant roles to any tool, so a deployment that must keep tenants away from a secondary's data should not expose that secondary to them at all. The same guard now also covers an OIDC role claim for the two `create_*_index` tools.

## Other changes

- `Database.is_secondary()` is the single check for "is this id a configured secondary".
- CI: `Tests (PG 19)` is a required check; the PostgreSQL apt key download now times out and retries; the OSS Scanner image is pinned by digest (code-scanning alerts closed) and tracked by Dependabot.

## Known follow-ups

- `get_turboquant_heap_stats` may have the same whole-index-count exposure under tenant roles; it is not yet verified on a real pg_turboquant (#393).
- Not built on purpose: expression and partial index creation through `create_textsearch_index` (use `run_ddl`); a turbovec path in `vector_search` / `vector_recall_at_k` (use `turbovec_search` / `turbovec_recall_at_k`).

Full details: [CHANGELOG](../CHANGELOG.md).
