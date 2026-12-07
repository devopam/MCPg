# MCPg Tool Reference

The tools MCPg exposes over MCP, grouped by category. Availability depends on
the configured access mode (see the [User Guide](user-guide.md)).

## Capability gates at a glance

| Capability | Default access mode | Extra opt-in | What it unlocks |
|---|---|---|---|
| READ | every mode | — | catalog introspection, query, search, health, advisors, ORM exporters, NL→SQL (generate only), cursors, AGE reads |
| WRITE | `restricted` / `unrestricted` | — | `run_write`, `run_maintenance`, `cancel_query`, `terminate_backend`, `import_csv`, `import_json`, `pg_cron` writes |
| DDL | unrestricted | `MCPG_ALLOW_DDL=true` | `run_ddl`, `enable_extension`, `pg_partman` writes, TimescaleDB writes (`create_hypertable`, compression/retention policies), AGE writes (`create_graph`, `drop_graph`), **migration tools** (`MIGRATE` capability piggybacks on this gate) |
| SHELL | unrestricted | `MCPG_ALLOW_SHELL=true` | `dump_database`, `restore_database`, `copy_table_between_databases` |
| LISTEN | unrestricted | `MCPG_ALLOW_LISTEN=true` | `subscribe_channel`, `poll_notifications`, `unsubscribe_channel`, `list_notification_subscriptions` |

## HTTP transport gates

Independent of the capability gates above (which protect the tool
surface), the HTTP transport has its own authn / multi-tenancy
plumbing:

| Setting | Purpose |
|---|---|
| `MCPG_HTTP_AUTH_TOKEN` | Static bearer token for the streamable-http / sse transports. `/metrics` / `/healthz` / `/readyz` are exempt. |
| `MCPG_AUTH_MODE` | `static` (default) or `oidc`. In OIDC mode, swap the static-token compare for full JWT validation. |
| `MCPG_OIDC_ISSUER` / `MCPG_OIDC_AUDIENCE` / `MCPG_OIDC_JWKS_URL` | OIDC provider config (issuer + audience required when `auth_mode=oidc`; JWKS URL optional override). |
| `MCPG_OIDC_ROLE_CLAIM` | Optional. Maps a named JWT claim to the per-request PG role (composes with multi-tenancy). |
| `MCPG_DEFAULT_ROLE` / `MCPG_ALLOWED_ROLES` | Static default + allowlist for `SET LOCAL ROLE`-driven multi-tenancy. In static-auth mode, per-request override via `X-MCPG-Role` header. |
| `MCPG_REPLICA_URLS` | Comma-separated read-replica DSNs. When set, `force_readonly` queries round-robin across healthy replicas; writes always go to the primary. |
| `MCPG_HTTP_IP_ALLOWLIST` | Comma-separated IPv4/IPv6/CIDR allowlist applied to the HTTP transport before auth. Matched against the immediate connecting peer; `X-Forwarded-For` is deliberately not honoured (spoofing-vector), so deployments behind a reverse proxy must enforce the allowlist at the proxy layer. |
| `MCPG_HTTP_TLS_CERTFILE` / `MCPG_HTTP_TLS_KEYFILE` | PEM cert + key for terminating TLS at the HTTP transport (both required or both unset). |
| `MCPG_HTTP_TLS_CA_CERTS` / `MCPG_HTTP_TLS_CLIENT_CERT_REQUIRED` | Optional CA bundle + flag to require client certificates (mutual TLS). Setting the flag without `CA_CERTS` is rejected at startup. |
| `MCPG_HTTP_HSTS_MAX_AGE` / `MCPG_HTTP_MAX_BODY_BYTES` / `MCPG_HTTP_ALLOWED_ORIGINS` | HSTS header lifetime, request body cap, CORS allowlist for the HTTP transport. |
| `MCPG_SECRETS_BACKEND` | `env` (default), `vault`, `aws`, or `gcp`. Resolves credential settings through HashiCorp Vault, AWS Secrets Manager, or GCP Secret Manager instead of plain env vars. Per-provider config: `MCPG_VAULT_*`, `MCPG_AWS_*`, `MCPG_GCP_*`. |
| `MCPG_OTEL_ENABLED` / `MCPG_OTEL_SERVICE_NAME` | Emit one OpenTelemetry span per `call_tool` (tool name, argument count, status — never argument values). Requires the `mcpg[otel]` extra. |
| `MCPG_SLOW_CALL_THRESHOLD_MS` / `MCPG_LOG_FORMAT` | Log a structured "slow call" record when a tool exceeds the threshold; switch the logger between `text` and `json` formats. |
| `MCPG_NL2SQL_PROVIDER` / `MCPG_NL2SQL_API_KEY` / `MCPG_NL2SQL_MODEL` / `MCPG_NL2SQL_BASE_URL` / `MCPG_NL2SQL_MAX_TOKENS` | `translate_nl_to_sql` provider config — 22 built-in providers + custom (`MCPG_NL2SQL_CUSTOM_PROVIDERS`). |

<!-- BEGIN generated: tool-index (python tools/generate_doc_tables.py --tools) -->
## Tool index (296 tools)

Grouped by feature area. The **Gate** column shows the capability
each tool needs — plain `read` tools are available in every access
mode; **WRITE** needs `restricted`+; **DDL** / **SHELL** / **LISTEN**
need `unrestricted` **plus** the matching `MCPG_ALLOW_*` opt-in (see
[capability gates](#capability-gates-at-a-glance) above).

| Category | Gate | Tools |
|---|---|---|
| **Server & self-description** | read | `get_server_info`, `describe_self`, `describe_tool`, `get_metrics_exposition` |
| **Dynamic session intent** | read | `list_session_intents`, `enable_session_intent` |
| **Catalog — schemas / tables / columns** | read | `list_schemas`, `list_tables`, `describe_table`, `list_indexes`, `list_constraints`, `list_foreign_keys`, `list_views`, `list_functions`, `list_triggers`, `list_partitions`, `list_roles`, `list_grants`, `list_policies`, `list_sequences`, `list_enums`, `list_domains`, `list_composite_types`, `list_foreign_data_wrappers`, `list_foreign_servers`, `list_foreign_tables`, `list_user_mappings`, `list_publications`, `list_subscriptions`, `list_extensions`, `list_available_extensions`, `list_generated_columns` |
| **Catalog — compact** | read | `get_compact_schema` |
| **Visualisation & structural diff** | read | `generate_schema_diagram`, `generate_fk_cascade_graph`, `generate_schema_docs`, `compare_schemas` |
| **Query & cursors** | read | `run_select`, `run_select_tuned`, `run_select_parallel`, `open_cursor`, `fetch_cursor`, `close_cursor`, `list_cursors`, `explain_query`, `analyze_query_plan`, `translate_nl_to_sql`, `run_analytical_query` |
| **Health, tuning & advisors** | read | `check_database_health`, `analyze_table_bloat`, `list_databases`, `audit_database`, `analyze_workload`, `detect_n_plus_one`, `read_autovacuum_priority`, `recommend_indexes`, `recommend_index_drops`, `run_advisors`, `find_unused_objects`, `find_sensitive_columns`, `lint_naming_conventions`, `test_rls_for_role`, `analyze_session_cost`, `recommend_headline_tools`, `audit_sequences`, `audit_settings`, `recommend_postgres_conf`, `optimize_query`, `summarize_table`, `why_is_this_slow` |
| **Configuration (GUC)** | read / **unrestricted** + `MCPG_ALLOW_ALTER_SYSTEM` (writes) | `inspect_guc`, `alter_system`, `alter_system_reset_all`, `reload_config` |
| **Search** | read | `fuzzy_search`, `full_text_search`, `vector_search`, `vector_range_search`, `mmr_search`, `hybrid_search`, `geo_search` |
| **Test-data factory** | read / **WRITE** (`seed_table_with_sample_data`) | `generate_test_data`, `generate_test_row_for`, `seed_table_with_sample_data` |
| **Locks & blocking chains** | read | `list_locks`, `find_blocking_chains`, `walk_blocking_chains`, `read_pg_stat_lock`, `analyze_lock_hotspots` |
| **I/O, buffercache & WAL** | read | `read_pg_stat_io`, `read_pg_buffercache_summary`, `read_pg_buffercache_relations`, `read_pg_wal_records`, `read_pg_wal_stats`, `get_wal_archive_status`, `get_aio_status`, `recommend_io_method` |
| **PITR & read-your-writes** | read / **WRITE** (`wait_for_lsn`) | `check_pitr_readiness`, `read_pg_stat_recovery`, `get_wait_for_lsn_status`, `get_current_wal_lsn`, `recommend_read_your_writes`, `wait_for_lsn` |
| **Vector tuning & analytics (pgvector)** | read / **WRITE** (`import_vectors`) | `tune_vector_index`, `vector_recall_at_k`, `migrate_vector_to_halfvec`, `analyze_hnsw_recall`, `recommend_hnsw_ef_search`, `recommend_ivfflat_probes`, `analyze_distance_metric`, `cross_table_similarity`, `retrieve_with_context`, `cluster_vectors`, `detect_vector_outliers`, `monitor_embedding_drift`, `recommend_vector_quantization`, `analyze_vector_search_efficiency`, `import_vectors` |
| **RAG rerank analytics** | read | `analyze_reranker_lift`, `analyze_topk_stability`, `analyze_rerank_score_distribution`, `analyze_rerank_ndcg`, `recommend_rerank_strategy` |
| **RAG telemetry** | read / **WRITE** / **DDL** | `recommend_efficiency_thresholds`, `log_rerank_event`, `record_efficiency_observation`, `setup_rag_telemetry`, `setup_efficiency_observations` |
| **pg_turboquant** | read / **WRITE** / **DDL** | `list_turboquant_indexes`, `get_turboquant_index_metadata`, `get_turboquant_heap_stats`, `get_turboquant_last_scan_stats`, `recommend_turboquant_maintenance`, `turboquant_approx_candidates`, `turboquant_rerank_candidates`, `recommend_turboquant_query_knobs`, `maintain_turboquant_index`, `create_turboquant_index`, `reindex_turboquant_index` |
| **pg_search (ParadeDB BM25)** | read / **DDL** | `list_pg_search_indexes`, `get_pg_search_index_metadata`, `recommend_pg_search_maintenance`, `pg_search_run`, `pg_search_more_like_this`, `pg_search_parse_query`, `hybrid_bm25_vector_search`, `create_pg_search_index`, `reindex_pg_search_index` |
| **pg_textsearch (Tiger Data BM25)** | read / **WRITE** / **DDL** | `get_textsearch_status`, `list_textsearch_indexes`, `get_textsearch_index_metadata`, `get_textsearch_index_stats`, `textsearch_run`, `hybrid_textsearch_vector_search`, `maintain_textsearch_index`, `create_textsearch_index` |
| **pg_turbovec (quantized vector index)** | read / **DDL** | `get_turbovec_status`, `list_turbovec_indexes`, `get_turbovec_index_metadata`, `get_turbovec_index_health`, `turbovec_search`, `turbovec_recall_at_k`, `create_turbovec_index` |
| **Apache AGE graph + Cypher** | read / **DDL** (`create_graph`, `drop_graph`) | `list_graphs`, `describe_graph`, `run_cypher`, `generate_graph_diagram`, `create_graph`, `drop_graph`, `generate_graph_projection` |
| **SQL/PGQ property graphs** | read / **DDL** | `get_pgq_status`, `list_property_graphs`, `describe_property_graph`, `run_pgq`, `create_property_graph`, `drop_property_graph` |
| **Redis FDW cache** | read / **DDL** | `list_redis_foreign_servers`, `describe_redis_cache_table`, `get_redis_cache_stats`, `recommend_redis_cache_targets`, `enable_redis_fdw`, `create_redis_cache_server`, `create_redis_user_mapping`, `create_redis_cache_table` |
| **Live ops** | read | `list_active_queries`, `verify_connection_encryption`, `monitor_index_build`, `list_replicas`, `list_cron_jobs` |
| **Audit trail** | read / **WRITE** (`prune_audit_events`) | `list_audit_events`, `verify_audit_chain`, `prune_audit_events` |
| **Data movement** | read / **WRITE** / **SHELL** | `export_query`, `export_table`, `import_csv`, `import_json`, `dump_database`, `restore_database`, `copy_table_between_databases` |
| **LISTEN/NOTIFY bridge** | **LISTEN** | `subscribe_channel`, `poll_notifications`, `unsubscribe_channel`, `list_notification_subscriptions` |
| **Staged migrations** | **DDL** (`list_pending_migrations` is read) | `prepare_migration`, `validate_migration`, `validate_migration_schema`, `complete_migration`, `cancel_migration`, `list_unapplied_migration_scripts`, `list_pending_migrations` |
| **Migration history** | read | `read_migration_history` |
| **ORM-DSL exporters** | read | `generate_prisma_schema`, `generate_drizzle_schema`, `generate_diesel_schema`, `generate_jooq_config`, `generate_ent_schemas`, `generate_ecto_schemas`, `generate_sqlalchemy_models`, `generate_sqlc_schema` |
| **TimescaleDB hypertables** | read / **DDL** writes | `list_hypertables`, `list_chunks`, `create_hypertable`, `add_compression_policy`, `add_retention_policy` |
| **TimescaleDB — stats, jobs & telemetry** | read | `get_hypertable_stats`, `list_timescale_jobs`, `list_continuous_aggregates`, `get_timescaledb_telemetry_report` |
| **TimescaleDB — dimensions & policies** | **DDL** | `add_dimension`, `set_chunk_time_interval`, `add_continuous_aggregate_policy`, `add_reorder_policy`, `remove_retention_policy`, `remove_compression_policy`, `remove_continuous_aggregate_policy`, `remove_reorder_policy` |
| **TimescaleDB — chunk & job admin** | **DDL** + `MCPG_ALLOW_TIMESCALEDB_ADMIN` | `drop_chunks`, `compress_chunk`, `decompress_chunk`, `reorder_chunk`, `merge_chunks`, `refresh_continuous_aggregate`, `run_job`, `alter_job`, `delete_job` |
| **pg_partman** | **DDL** | `partman_create_parent`, `partman_run_maintenance`, `partman_drop_partition` |
| **pg_prewarm** | read / **WRITE** | `get_prewarm_extension_status`, `list_prewarmed_relations`, `recommend_prewarm_targets`, `list_autowarm_jobs`, `prewarm_relation`, `prewarm_recommended`, `schedule_autowarm`, `unschedule_autowarm` |
| **pg_repack** | read / **WRITE** (`repack_table`) | `get_repack_status`, `repack_table` |
| **pg_cron scheduling** | **WRITE** | `schedule_cron_job`, `unschedule_cron_job`, `schedule_logical_backup` |
| **PG 19 — data checksums & logical replication toggles** | read / **WRITE** | `get_data_checksums_status`, `get_logical_replication_status`, `enable_data_checksums`, `disable_data_checksums`, `enable_logical_replication_on_demand` |
| **PG 19 — DDL introspection & constraints** | read / **WRITE** (`validate_check_constraint`) | `get_pg19_ddl_status`, `get_role_ddl`, `get_database_ddl`, `get_tablespace_ddl`, `validate_check_constraint` |
| **PG 19 — skip scan** | read | `get_skip_scan_status`, `recommend_skip_scan_indexes` |
| **PG 19 — partition merge / split** | read / **DDL** writes | `get_pg19_partitions_status`, `merge_partitions`, `split_partition` |
| **PG 19 — stats status** | read | `get_pg19_stats_status` |
| **WarehousePG (MPP)** | read | `get_warehousepg_status`, `list_distribution_policies`, `check_segment_health`, `describe_ao_table`, `list_resource_groups`, `analyze_mpp_query_plan`, `recommend_redistribute` |
| **Logical replication pub/sub** | **DDL** | `create_publication`, `drop_publication`, `create_subscription`, `drop_subscription` |
| **Write & DDL core** | **WRITE** / **DDL** | `run_write`, `run_maintenance`, `clear_cache`, `cancel_query`, `terminate_backend`, `run_ddl`, `enable_extension`, `dry_run_ddl` |
<!-- END generated: tool-index -->

> The reference sections below describe the v0.4.0-era tools in
> depth. For everything added since, see
> [`docs/cookbook.md`](cookbook.md) (task-oriented recipes) and the
> module docstrings (`mcpg.composite`, `mcpg.advisors`, `mcpg.locks`,
> `mcpg.io_stats`, `mcpg.naming`, `mcpg.cursors`, `mcpg.replicas`,
> `mcpg.oidc`, `mcpg.nl2sql`, `mcpg.test_data`, `mcpg.rls`,
> `mcpg.timescaledb`, `mcpg.graph`, `mcpg.graph_mgmt`,
> `mcpg.graph_diagram`).

## Server

### `get_server_info`
Returns the MCPg version, access mode, transport, and database connection
status. *Available in every mode.*

## Introspection (read)

### `list_schemas`
Lists database schemas. Parameter: `include_system` (bool, default `false`) —
include PostgreSQL's own schemas.

### `list_tables`
Lists the tables and views in a schema. Each entry carries a `partitioned`
flag (the table is a partitioned parent) and an `is_partition` flag (the
table is itself a partition). Parameter: `schema` (string).

### `describe_table`
Describes a table's columns in ordinal order — name, data type, nullability,
default, and (for `pgvector` `vector(N)` columns) the vector dimension.
Parameters: `schema`, `table` (strings).

### `list_indexes`
Lists the indexes on a table, each with its access method — a built-in one
(`btree`, `gin`, `gist`, `brin`, `hash`, `spgist`) or an extension's (e.g.
`hnsw`/`ivfflat` from `pgvector`) — and a `partitioned` flag (a
partitioned-index template propagated to each partition). Parameters:
`schema`, `table` (strings).

### `list_constraints`
Lists a table's constraints — each with its `type` (`primary_key`,
`foreign_key`, `unique`, `check`, `exclusion`, or `other`) and definition.
Parameters: `schema`, `table` (strings).

### `list_views`
Lists the views and materialized views in a schema — each with a
`materialized` flag and its definition. Parameter: `schema` (string).

### `list_functions`
Lists the functions and procedures in a schema — each with its `kind`
(`function`, `procedure`, `aggregate`, `window`, `other`), arguments, return
type, and language. Parameter: `schema` (string).

### `list_triggers`
Lists the user-defined triggers on a table — each with the function it calls
and its definition. Internal (constraint-enforcement) triggers are excluded.
Parameters: `schema`, `table` (strings).

### `list_partitions`
Describes how a table is partitioned and lists its partitions. Returns
`partitioned` (bool), `strategy` (`range`, `list`, `hash`, or `null`), and
`partitions` — each with its `name` and `bounds` expression. Parameters:
`schema`, `table` (strings).

### `list_roles`
Lists the database roles and their attributes — `superuser`, `create_role`,
`create_db`, `can_login`, `replication`, `bypass_rls`, `connection_limit`,
and `member_of` (roles each role belongs to). Parameter: `include_system`
(bool, default `false`) — include PostgreSQL's own `pg_*` roles.

### `list_grants`
Lists the privileges granted on a table — each with its `grantee`,
`privilege` (`SELECT`, `INSERT`, `UPDATE`, ...), `grantable` flag (`WITH
GRANT OPTION`), and `grantor`. Parameters: `schema`, `table` (strings).

### `list_policies`
Lists the Row-Level-Security policies on a table. Returns `rls_enabled`
(bool — policies are inert while off) and `policies` — each with its
`command`, `permissive` flag, `roles`, and `using`/`check` expressions.
Parameters: `schema`, `table` (strings).

### `list_sequences`
Lists the sequences defined in a schema — each with its data type, start
value, range (`min_value`/`max_value`), increment, `cycle` flag, and
`last_value` (`null` if unused or not readable). Parameter: `schema` (string).

### `list_enums`
Lists the enum types in a schema, each with its labels in sort order.
Parameter: `schema` (string).

### `list_domains`
Lists the domain types in a schema — each with its base type, nullable
flag, default expression, and the rendered `CHECK` constraint
definitions attached to the domain. Parameter: `schema` (string).

### `list_composite_types`
Lists the standalone composite types in a schema with their attributes
(name + rendered type). The catalog's implicit table row-types are
excluded. Parameter: `schema` (string).

### `list_foreign_keys`
Lists every foreign key in a schema, resolved to its `from_columns`,
referenced `to_schema`/`to_table`, and `to_columns`. The two column
arrays are aligned by ordinal position. Parameter: `schema` (string).

### `list_foreign_data_wrappers`
Lists the foreign-data wrappers installed in the database — name,
handler/validator (qualified function names or `null`), and options dict.

### `list_foreign_servers`
Lists the foreign servers defined in the database — name, wrapper, type,
version, and options dict.

### `list_foreign_tables`
Lists the foreign tables in a schema — name, server, and options dict.
Parameter: `schema` (string).

### `list_user_mappings`
Lists role-to-foreign-server mappings. The catch-all `PUBLIC` mapping
surfaces as `user="public"`.

### `list_publications`
Lists the logical-replication publications in the database — owner, the
`all_tables` flag, per-publication operations (`publishes_insert`,
`publishes_update`, `publishes_delete`, `publishes_truncate`), and the
qualified table names included (empty when `all_tables` is true).

### `list_subscriptions`
Lists the logical-replication subscriptions in the database — name,
owner, enabled flag, connection string, and the publications it
consumes. Reading `pg_subscription` requires superuser; non-privileged
roles get an empty list.

### `list_extensions`
Lists the extensions installed in the database.

### `list_available_extensions`
Lists every extension available to the database — name, default version,
installed version, and whether it is `installed`.

## Visualisation & diff (read)

### `generate_schema_diagram`
Renders a Mermaid ER diagram for a schema as a single string the agent
can paste into any Mermaid-aware renderer. Entities carry PK/FK column
markers; edges point from referenced parent to referencing child. Views
and foreign tables are excluded; partitions are excluded by default.
Parameters: `schema` (string), `include_partitions` (bool, default
`false`).

### `generate_schema_docs`
Generates a detailed Markdown catalog documentation reference for a schema, listing base tables, columns, constraints, indexes, views, foreign tables, and custom enums. Normalizes multiline comments and escapes pipes for clean Markdown table rendering. Supports an optional `include_samples` flag to fetch up to 3 distinct, non-null, truncated sample values for each column. Parameters: `schema` (string), `include_samples` (bool, default `false`).

### `compare_schemas`
Returns the structural diff between two schemas. Reports tables added /
removed, and per-changed-table the same trichotomy for columns, indexes,
constraints, and foreign keys (`columns_changed` entries carry a
`fields_changed` list of differing `ColumnInfo` field names). Base
tables only; views and custom types are not compared. Identity is by
name — renames surface as a paired add + remove. Parameters:
`left_schema` and `right_schema` (strings).

## Query (read)

### `run_select`
Validates and runs a read-only SQL query. The statement is parsed and checked
against a safety allowlist; writes, DDL, and statement stacking are rejected.
Parameters: `sql` (string), `max_rows` (int, default 1000). Returns columns,
rows, `row_count`, and `truncated`.

### `explain_query`
Returns a query's `EXPLAIN (FORMAT JSON)` execution plan without running it.
Parameter: `sql` (string).

### `analyze_query_plan`
Summarises a query's execution plan — total cost, estimated rows, node types,
and sequentially-scanned tables. Parameter: `sql` (string).

## Health & tuning (read)

### `check_database_health`
Runs health checks: connection utilisation, buffer cache hit ratio, tables
needing vacuum, invalid indexes, replication lag (how far connected
standbys trail), and table bloat (tables far larger than their estimated
minimum size). Returns an overall `status` plus per-check results.

### `analyze_workload`
Returns the slowest queries by mean execution time, via the
`pg_stat_statements` extension. Parameter: `limit` (int, default 10). Reports
`available: false` if the extension is not installed.

### `recommend_indexes`
Flags large tables read mostly by sequential scan, and for each suggests
per-column index types from the column's data type — GIN for `jsonb` and
array columns, trigram GIN for text columns. A flagged partition is rolled
up to its partitioned parent (where the index belongs), with scan and row
counts summed across partitions and a `partitioned` flag set. Parameter:
`min_live_tuples` (int, default 10000).

### `recommend_index_drops`
Sibling of `recommend_indexes` for indexes to **remove**. Walks
`pg_stat_user_indexes` + `pg_stat_user_tables` and flags existing
indexes that look like pure cost — large on disk but never (or
barely) scanned. Three reason codes, descending strength:
`never_used` (no recorded `idx_scan`s since the last stats reset —
candidate for drop, but verify before removal), `scan_no_fetch`
(planner picks it but it returns no rows — usually an existence-
check pattern), `rarely_used` (scan rate below `low_scan_ratio` of
the table's total scan activity). Primary-key / unique / exclusion-
constraint indexes are excluded (dropping those would be a schema
change, not a performance win); indexes below `min_index_size_bytes`
are skipped too. Returns a ready-to-run `DROP INDEX CONCURRENTLY`
statement per candidate (with embedded `"` in identifiers escaped per
the standard delimited-identifier convention). Read-only advisor —
execution is on the operator. Parameters: `schema` (optional),
`min_index_size_bytes` (int, default 1_000_000), `low_scan_ratio`
(float, default 0.01).

### `fuzzy_search`
Ranks a text column's values by `pg_trgm` trigram similarity to a search
term. Parameters: `schema`, `table`, `column`, `term` (strings), `mode`
(`word` — default — matches fragments within longer text; `full` compares
whole strings), `limit` (int, default 10), `threshold` (float, default 0.3).
Reports `available: false` if `pg_trgm` is not installed.

### `full_text_search`
Ranks a text column's documents against a full-text query using PostgreSQL's
built-in `tsvector`/`tsquery` (no extension required). The query accepts
web-search syntax (quoted phrases, `or`, `-` exclusion). Parameters:
`schema`, `table`, `column`, `search_query` (strings), `config` (string,
default `english`), `limit` (int, default 10).

### `vector_search`
Finds the rows nearest to a query vector by `pgvector` distance. Parameters:
`schema`, `table`, `column` (strings), `query_vector` (array of numbers),
`metric` (`l2`, `cosine`, or `inner_product`; default `l2`), `limit` (int,
default 10). Each match is the row (excluding the embedding column) plus its
`distance`. Reports `available: false` if `pgvector` is not installed.

### `geo_search`
Finds the rows nearest to a lon/lat point by PostGIS distance. Parameters:
`schema`, `table`, `column` (strings), `longitude`, `latitude` (numbers),
`limit` (int, default 10). Each match is the row (excluding the geometry
column) plus its `distance`. Reports `available: false` if `postgis` is not
installed.

## Live operations (read)

### `list_active_queries`
Lists the queries currently running on the server, from `pg_stat_activity`.
Each entry carries the backend `pid`, `username`, `application`, `state`,
`wait_event` (`type:event` when waiting), `duration_seconds`, `query`, and
`blocked_by` — the PIDs holding locks it waits on. Idle connections,
PostgreSQL's background processes, and MCPg's own backend are excluded.

## Write (`restricted` or `unrestricted` mode)

These data-write (DML) tools need the `WRITE` capability — available in
`restricted` mode and up.

### `run_write`
Executes a single `INSERT`, `UPDATE`, or `DELETE` in a read-write transaction
committed on success. Multiple statements and non-DML are rejected. Add a
`RETURNING` clause to receive affected rows. Parameter: `sql` (string).

### `run_maintenance`
Runs `VACUUM` or `ANALYZE` against one table. Parameters: `operation`
(`vacuum`, `analyze`, or `vacuum_analyze`), `schema`, `table` (strings).
Requires `restricted` mode or higher. The schema and table are quoted
identifiers, not parameters; both are escaped before reaching SQL.

### `cancel_query`
Cancels the query running on a backend PID (`pg_cancel_backend`); the
connection stays open. Parameter: `pid` (int). Returns `succeeded` —
`false` if no such backend exists. Requires `restricted` mode or higher.

### `terminate_backend`
Terminates a backend PID (`pg_terminate_backend`), closing its connection.
Parameter: `pid` (int). Returns `succeeded` — `false` if no such backend
exists. Requires `restricted` mode or higher.

### `run_ddl`
Executes a single DDL statement (`CREATE`/`ALTER`/`DROP` and related).
Requires `unrestricted` mode **and** `MCPG_ALLOW_DDL=true`. Parameter: `sql`
(string).

### `enable_extension`
Enables a known PostgreSQL extension (`CREATE EXTENSION IF NOT EXISTS`). Only
allowlisted extensions (`pg_trgm`, `vector`, `citext`, `postgis`, ...) may be
enabled. Requires `unrestricted` mode **and** `MCPG_ALLOW_DDL=true`.
Parameter: `name` (string).

## Data movement — read

### `export_query`
Runs a read-only SQL query through `run_select`'s safety checks and
serialises the rows to CSV or JSON. Truncates at `limit` (default 10 000)
with a `truncated` flag so callers can paginate via their own
`LIMIT`/`OFFSET`. Parameters: `sql`, `format` (`csv`/`json`), `limit`.

### `export_table`
Like `export_query` but takes `schema` + `table` directly. Names are
validated against the plain-identifier allowlist; anything that would
need delimited-identifier quoting is rejected.

## Data movement — write (`restricted` or `unrestricted`)

### `import_csv`
Bulk-loads CSV `content` into `schema.table` via `COPY ... FROM STDIN`.
The text is sent verbatim; the caller is responsible for correctness
(matching column count, proper quoting). Parameters: `header` (skip the
first row), `delimiter` (single non-newline, non-quote character),
optional `columns` (explicit column list — each validated).

### `import_json`
Parses a JSON array of objects, derives the column list from the first
row (or an explicit `columns` arg), and runs a parametrised
`INSERT ... executemany`. Nested dict/list values are JSON-serialised
so they round-trip into `jsonb` columns; missing keys in later rows
bind as `NULL`.

## Data movement — subprocess (`unrestricted` + `MCPG_ALLOW_SHELL=true`)

These tools shell out to PostgreSQL binaries (`pg_dump`, `pg_restore`,
`psql`) through `mcpg.shell.run_pg_binary`, which enforces the
ADR-0004 policy: allowlisted binaries only, `asyncio.create_subprocess_exec`
(no shell), argv-only invocation, hard timeout, output cap with
truncation flag, libpq env-var credentials (never on argv).

### `dump_database`
Runs `pg_dump` against the configured database. `format='plain'`
returns SQL text; `'custom'` / `'tar'` return base64-encoded bytes.
`schema_only` toggles `--schema-only`. Result carries `exit_code`,
`output_bytes`, `output_truncated`, `timed_out`, and `stderr_tail`.

### `restore_database`
Pipes a dump into the configured database. `format='plain'` pipes the
SQL through `psql --single-transaction --set=ON_ERROR_STOP=on`;
`custom` / `tar` base64-decode `content` and pipe it through
`pg_restore --single-transaction --exit-on-error --no-owner
--no-privileges`. pg_restore is invoked with `--dbname=postgresql:///`
so libpq fills in the connection params from the `PG*` env vars —
credentials never appear on argv.

### `copy_table_between_databases`
Pipes `pg_dump --format=custom --table=schema.table` (source URL) into
`pg_restore --format=custom` (destination URL) with separate libpq
env dicts per leg. `include_schema` and `include_data` are required
(no defaults). A truncated dump raises before pg_restore runs; a
failed dump returns the dump stderr_tail with `restore_exit_code=-1`.

## LISTEN/NOTIFY bridge (`unrestricted` + `MCPG_ALLOW_LISTEN=true`)

Per ADR-0005, MCPg uses the tool-poll model — a dedicated PG
connection (separate from the request pool, opened lazily on first
subscribe) drains `notifies()` into per-subscription bounded queues.
Overflow drops oldest and surfaces `dropped_count` on the next poll's
first message. `MCPG_LISTEN_QUEUE_MAX` (default 1000) caps the queue.

### `subscribe_channel`
Opens `LISTEN "channel"` (idempotent per channel) and returns a
subscription id. Channel name must match `[A-Za-z_][A-Za-z0-9_]*`.

### `poll_notifications`
Drains up to `max_messages` (default 100) notifications from the
queue, waiting at most `timeout_ms` (default 0) for the first one
when the queue is empty. Each notification carries `channel`,
`payload`, `delivered_at`, `dropped_count`.

### `unsubscribe_channel`
Removes a subscription. `UNLISTEN` fires when the last subscriber on
the channel goes away. Returns `removed: true` if the subscription
existed.

### `list_notification_subscriptions`
Lists active `{subscription_id, channel}` pairs for visibility.

## Staged migrations (`unrestricted` + `MCPG_ALLOW_DDL=true`)

Per ADR-0006, MCPg uses a **same-database shadow schema** strategy.
`prepare_migration` clones the target schema's structure into
`mcpg_shadow_<id>` via introspection (no `pg_dump` shell-out), applies
the candidate SQL there, then runs `compare_schemas(target, shadow)`
so the agent reviews the structural diff before completion. State
lives in `mcpg_migrations.staged` (auto-created on first call).

### `prepare_migration`
Clones the target schema into a shadow, applies `candidate_sql` with
`SET LOCAL search_path` so unqualified identifiers resolve there, runs
`compare_schemas`, and persists the staged row. Returns the migration
id, shadow schema name, TTL, and structural diff. Candidate SQL that
needs to run outside a transaction (CREATE INDEX CONCURRENTLY, VACUUM,
ALTER SYSTEM) is refused with a clear error pointing at `run_ddl`.

### `complete_migration`
Applies the original candidate SQL to the target schema (same SET LOCAL
treatment) and drops the shadow. Refuses if the migration isn't in
`prepared` status or has expired.

### `cancel_migration`
Drops the shadow without applying. Idempotent — returns
`shadow_dropped=false` when the migration row doesn't exist.

### `list_pending_migrations`
Lists migrations in `prepared` status, newest first. Sweeps expired
entries (drops their shadows, flips status to `expired`) before
listing.

### `read_migration_history`
Query and summarize historical migrations applied to the database by popular migration frameworks (Alembic, Flyway, Diesel, Django, Prisma, Golang Migrate, Goose, Sequelize). Since it is read-only, it does not require DDL privileges or unrestricted mode. Optional `schema` filter.

## Audit trail

### `list_audit_events`
Lists rows from `mcpg_audit.events` (newest first). Returns `[]` when
`MCPG_AUDIT_PERSIST` has never been turned on. Optional `tool` filter.

## ORM-DSL exporters

Every exporter is **read-only**. They share a common coverage boundary:
base tables, columns with PG-native types, primary keys, single-column
intra-schema foreign keys, and enum types. Cross-schema FKs and
composite FKs are documented v1 gaps for all of them. Views, foreign
tables, partitions, triggers, functions, and composite types are out
of scope.

### `generate_prisma_schema`
Emits a Prisma `.prisma` schema (mirrors `prisma db pull`). Default-
mapped types include `Int`, `BigInt`, `String`, `Boolean`, `Json`,
`DateTime`, `Decimal`, `Bytes`; unmapped types fall back to
`Unsupported("...")`.

### `generate_drizzle_schema`
Emits a Drizzle ORM TypeScript schema (`drizzle-orm/pg-core`).
`pgTable` consts with PG-native helpers (`integer`, `bigint`, `varchar`
with length, `timestamp` with `withTimezone: true`, `jsonb`, ...),
single-column FK chains via `.references(() => target.col)`, `pgEnum`
consts for enum types, `serial` / `bigserial` detected from `nextval`
defaults. The helper-import line is computed from what's actually
emitted — unused helpers don't clutter the output.

### `generate_sqlalchemy_models`
Emits a SQLAlchemy 2.0 declarative file (`DeclarativeBase` +
`Mapped[T]` + `mapped_column`). Core types from `sqlalchemy` and
PG-dialect types (`JSONB`) from `sqlalchemy.dialects.postgresql`.
Single-column FKs land inline via `ForeignKey("schema.table.col")`;
composite uniques go in `__table_args__` as `UniqueConstraint`. PG
enums become Python `enum.Enum` classes via the class-body form when
all labels are valid identifiers, or the functional
`enum.Enum("Name", {...})` form when any label needs sanitising
(hyphens, spaces, leading digits, keywords).

### `generate_sqlc_schema`
Emits a sqlc-friendly `schema.sql` — plain DDL ordered for clean
replay against an empty database: `CREATE SCHEMA` → `CREATE TYPE`
enums → `CREATE TABLE` (columns only) → `ALTER TABLE ADD CONSTRAINT`
(PK / unique / check / FK) → `CREATE INDEX`. In-process, no
`MCPG_ALLOW_SHELL` needed.

### `generate_diesel_schema`
Emits a Diesel ORM (Rust) `schema.rs` with one `table!` macro per
table (column → Diesel SQL type, `Nullable<T>` for nullable columns),
`joinable!` for single-column intra-schema FKs, and
`allow_tables_to_appear_in_same_query!` so multi-table joins
type-check. Enum types emit as `Text`-backed wrapper enums in a
`pg_enum` module — output works without `diesel_derive_enum`.

### `generate_jooq_config`
Emits a `jooq-codegen` `<configuration>` XML pointing at the live
database. Unlike the other exporters, jOOQ generates Java code itself
at build time — the artefact here is the config file the user feeds
to `mvn jooq-codegen:generate`. Explicit `<includes>` regex names
every base table; `<excludes>` covers MCPg's bookkeeping schemas;
`<forcedType>` entries map every `json` / `jsonb` column to
`org.jooq.JSON` / `org.jooq.JSONB`. Parameters: `target_package`,
`target_directory`.

### `generate_ent_schemas`
Emits Ent (Go) Schema struct files — returns `{filename: source}`.
Each file has the PascalCase struct, `Fields()` with `field.X(...)`
calls (`field.Int`, `field.Text`, `field.Bool`, `field.Time`,
`field.JSON`, `field.UUID`, `field.Enum`, ...), `Edges()` with
`edge.To(...)` for single-column FKs, and `field.Enum().Values(...)`
for enum-typed columns.

### `generate_ecto_schemas`
Emits Ecto (Elixir) schema modules — returns `{filename: source}`.
Files are named after the singularised table (`users` → `user.ex`,
per the Phoenix convention). Each module has `use Ecto.Schema`,
`@primary_key`, `field` declarations, `belongs_to` for single-column
FKs (stripping the `_id` suffix for the association name), and
`timestamps()` when both `inserted_at` and `updated_at` are present.
The Elixir top-level module is configurable via the `app_module`
arg (default `MyApp`).

## pg_cron writes (`unrestricted`)

### `pg_cron.schedule`
Schedules a SQL command via `cron.schedule(name, schedule, command)`.
Returns the job id. Requires the `pg_cron` extension enabled.

### `pg_cron.unschedule`
Removes a scheduled job by id or name.

### `pg_cron.update`
Updates a scheduled job's command or schedule.

## pg_partman writes (`unrestricted` + `MCPG_ALLOW_DDL=true`)

### `partman.create_parent`
Configures a table as a pg_partman-managed parent partition.

### `partman.run_maintenance`
Runs `partman.run_maintenance()` to create/retire partitions.

### `partman.drop_partition_time`
Drops time-based partitions older than the cutoff.

## Errors

Tools reject unsafe or invalid input before it reaches the database. Rejected
calls return an MCP error result; the message explains the cause (unsafe
statement, parse failure, non-positive `max_rows`, etc.). Every call —
success or failure — is recorded to the `mcpg.audit` logger. With
`MCPG_AUDIT_PERSIST=true`, every `run_write` / `run_ddl` is also written to
`mcpg_audit.events` with redacted arguments + result; query the table via
`list_audit_events`.
