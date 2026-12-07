# pg_textsearch (Tiger Data BM25) — verified capabilities and MCPg tools

[pg_textsearch](https://github.com/timescale/pg_textsearch) adds a BM25 ranking
index (`USING bm25`) and the `<@>` ranking operator to PostgreSQL. MCPg exposes it
through `mcpg.pg_textsearch` (the module is *not* named `textsearch`: that module
already holds the built-in fuzzy / full-text / vector / geo tools).

This page records what was **observed** against a real server, not what the
README of any project says. Anything not observed is listed under
[Not verified](#not-verified).

## How this was verified

| | |
|---|---|
| Extension | pg_textsearch **1.6.0**, built from the upstream `v1.6.0` tag |
| Server | PostgreSQL **19.0** (Debian, official `postgres:19` image) |
| Date | 2026-12-07 |
| Method | Hand-run SQL in a throwaway container, then the facts marked **[test]** below re-asserted by `tests/integration/test_pg_textsearch_integration.py` (the others are manual observations) |
| Data | 5 hand-written rows for semantics; 100,001 random rows (12 words each, 20-word vocabulary) for planner and timing |

Reproduce it (the extension source is built inside the container only). Save this as `Dockerfile`:

```dockerfile
FROM postgres:19
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential git ca-certificates postgresql-server-dev-19 \
 && git clone --depth 1 --branch v1.6.0 https://github.com/timescale/pg_textsearch /src \
 && cd /src && make && make install
```

then build, start with the library preloaded, and run the tests. Name the file `Dockerfile.pgts` and build with
`-f Dockerfile.pgts` so it cannot overwrite the repository's own `Dockerfile`:

```bash
docker build -f Dockerfile.pgts -t pgts-try .
docker run -d --name pgts -e POSTGRES_PASSWORD=pw -p 55441:5432 pgts-try -c shared_preload_libraries=pg_textsearch
MCPG_TEST_DATABASE_URL=postgresql://postgres:pw@localhost:55441/postgres \
  uv run pytest tests/integration/test_pg_textsearch_integration.py -v
```

Start a second container **without** `-c shared_preload_libraries=...` to see the
"library not loaded" behaviour (the integration tests skip cleanly there).

## Setup: it must be preloaded

`CREATE EXTENSION pg_textsearch` **fails** unless the library is already in
`shared_preload_libraries` (server restart required):

```
ERROR:  pg_textsearch library not loaded. Add pg_textsearch to shared_preload_libraries and restart.
```

The extension also checks that the loaded library version equals the extension
version and tells you to restart after an upgrade. `get_textsearch_status` reports
all three states (not available / available but not preloaded / installed) and the
version mismatch.

The extension is licensed under the PostgreSQL License (Tiger Data) and its control
file marks it `relocatable = false`.

`pg_textsearch` and `pg_search` (ParadeDB) both register an access method named
`bm25`, so a database can hold only one of them. MCPg's tools check for the
extension by name, never by the presence of a `bm25` index.

## What the extension exposes

* **Access method:** `bm25`. **Operator classes:** `text_bm25_ops` (`text`) and
  `text_array_bm25_ops` (`text[]`). A `text[]` column indexes and ranks correctly.
* **Operator `<@>`**, four overloads: `text <@> bm25query`, `text <@> text`,
  `text[] <@> bm25query`, `text[] <@> text`.
* **`to_bm25query(text)`** and **`to_bm25query(text, index_name text)`**.
* **Functions** (observed in `pg_proc`): `bm25_summarize_index(text)`,
  `bm25_level_counts(regclass)`, `bm25_needs_compaction(regclass)`,
  `bm25_compact(regclass)`, `bm25_compact_step(regclass)`, `bm25_force_merge(text)`,
  `bm25_spill_index(text)`, plus cache and debug helpers. The `bm25_test_*` and
  `bm25_debug_*` functions are internal test hooks; MCPg does not call them.
* **Settings** (19 `pg_textsearch.*` GUCs), see [Settings](#settings).

## Creating an index

```sql
CREATE INDEX docs_bm25 ON docs USING bm25 (body) WITH (text_config = 'english');
```

| Observation | Result |
|---|---|
| `text_config` omitted **[test]** | **Error:** `text_config parameter is required for bm25 indexes` |
| `text_config` unknown (`'nope'`) | Error: `text search configuration "nope" does not exist` |
| `k1` **[test]** | Default 1.2. **Valid 0.1 to 10.0**; `0` and `1000` are rejected |
| `b` **[test]** | Default 0.75. **Valid 0.0 to 1.0**; `-1` and `2` are rejected |
| Unknown option (`nonsense=1`) **[test]** | Error: `unrecognized parameter "nonsense"` |
| `text_config` / `k1` / `b` in `pg_class.reloptions` | Only options you set appear (`{text_config=english,k1=1.5,b=0.5}`); defaults are not stored |
| `text[]` column | Works (default operator class) |
| Explicit `text_bm25_ops` | Works |
| `CREATE INDEX CONCURRENTLY` **[test]** | Works |
| Multi-column `(body, title)` **[test]** | **Not supported:** `access method "bm25" does not support multicolumn indexes` |
| Expression index `((body \|\| ' ' \|\| title))` | Works |
| Partial index `WHERE id > 2` | Works |
| Parallel build | Used on the 100k-row table (`launched 1 of 1 requested workers`) |

`create_textsearch_index` mirrors these rules: `text_config` is required, `k1` is
bounded to 0.1 to 10, `b` to 0 to 1, one plain column only, `CONCURRENTLY` on
autocommit by default. Expression and partial indexes are deliberately left to
`run_ddl`, so the helper never accepts raw SQL fragments.

## Querying

### Score sign and unmatched rows

`<@>` returns a **negative distance**: more negative means a better match
(`-13.96` for a rare term, `-0.889` for a common one). MCPg reports
`score = -distance`, so larger is better.

Whether non-matching rows appear depends on the plan:

* **Index scan** (any realistic table): only documents that match are returned.
  On 100,001 rows, `LIMIT 100000` for a term in 45,856 documents returned exactly
  45,856 rows.
* **Seq scan + sort** (tiny tables): *every* row is returned, non-matches with
  distance `0`.

`textsearch_run` therefore drops hits whose distance is not negative.

* **Raw SQL:** an empty query (`to_bm25query('', ...)`) or a stop-word-only query
  (`'the'`) scores `0` for every row and raises no error.
* **The MCPg tool:** rejects an empty or whitespace-only `query` with an error
  before running anything; a stop-word-only query returns no hits.
* **NULL documents:** a row whose indexed column is `NULL` gets a `NULL` distance
  (not `0`), and the index does **not count it**: 5 rows with one `NULL` gave
  `total_docs: 4` **[test]**. The tool skips `NULL` distances.

### Naming the index

The second argument of `to_bm25query` is a **text** index name and must resolve:

| Call | Result |
|---|---|
| `to_bm25query('q', 'i_en')` with the index outside `search_path` | `ERROR: index "i_en" does not exist` |
| `to_bm25query('q', 't.i_en')` | Works |
| `to_bm25query('q', 't.nope')` | `ERROR: index "t.nope" does not exist` |
| `to_bm25query('q')` or `col <@> 'q'` with one index on the column | Works |
| ... with several BM25 indexes on the column | Works, plus `WARNING: multiple BM25 indexes exist on the same column`; pass the name |
| Index built on a different column | `ERROR: index "i_en" is not on column "title"` |

The extension parses the name as a possibly-quoted qualified name and **folds
unquoted parts to lower case**: for an index created as `"Docs_BM25"`,
`to_bm25query('q', 'q.Docs_BM25')` fails (`index "q.Docs_BM25" does not exist`),
while `q."Docs_BM25"` and `"q"."Docs_BM25"` work. `bm25_force_merge('q.Docs_BM25')`
likewise looked for `q.docs_bm25`. MCPg therefore always passes both parts quoted
(`"schema"."index"`) **[test]**.

### Calling the extension safely (`search_path`)

The tool calls the extension's objects **schema-qualified**
(`"<ext schema>".to_bm25query(...)`, `OPERATOR("<ext schema>".<@>)`), with the schema
read from `pg_extension`. This matters: with a malicious schema first on
`search_path`, an unqualified `bm25_level_counts('t.idx'::regclass)` returned
`{666}` from the attacker's same-named function, while the qualified call returned
the real counts. The qualified `OPERATOR(...)` form produced the **same plan**
(`Index Scan` with `Index Cond` and `Order By`) and the same rows as the plain
operator on the 100k-row table.

### Filters

A `tsquery` filter is combined with ranking in one statement:

```sql
SELECT id FROM docs
WHERE body @@ to_tsquery('english', 'jaundice & neonatal')
ORDER BY body <@> to_bm25query('jaundice', 'public.docs_bm25')
LIMIT 10;
```

The forms tested all parsed and returned correct results: `&`, negation
(`!jaundice`), a phrase operator (`jaundice <-> in`), prefix (`jaund:*`), and
`websearch_to_tsquery` with a quoted phrase and `-term` (`"liver disease" -fox`). A plain `@@` filter with no ranking also uses the
BM25 index.

### The planner rule that matters

On the 100k-row table:

| Query | Plan |
|---|---|
| rank only | `Index Scan using big_bm25` with `Order By: (body <@> ...)` |
| `@@` filter whose config **equals the index `text_config`** | `Index Scan` with `Index Cond: (body @@ ...)` **and** `Order By` |
| `@@` filter whose config **differs** (`simple` against an `english` index) | **`Seq Scan` + `Sort`**, no index |

So a filter only uses the index when its text-search config matches the index's
`text_config`. `textsearch_run` defaults the filter config to the index's own
`text_config` (read from the catalog); pass `text_config` to override it **[test]**.

One consequence to know: in `text_column @@ tsquery` the *document* is tokenized
with the **session's** `default_text_search_config`, not the index's. When a plan
uses the index this does not matter; if the planner falls back to a sequential
scan (small tables) and the session config differs from the index config, matches
can be missed. `textsearch_run` returns a `warnings` entry when the two differ.

### `LIMIT`

`LIMIT 10`, `1000`, `1001`, `5000` and `OFFSET` all returned the requested rows.
A query with no `LIMIT` returned all 45,856 matches, more than the
`pg_textsearch.default_limit` of 1000, so in this test that setting did not
truncate results.

### Rows, MVCC, DML

Rows inserted in a transaction are visible to that transaction's ranking and
vanish on rollback. After `UPDATE`, `INSERT` and `DELETE` the ranking reflected the
change immediately, `VACUUM` ran cleanly, and `REINDEX` rebuilt the index with the
same results. Scores shift slightly as the corpus changes (`-13.96` became
`-13.32` after one more document), as BM25 statistics are corpus-wide.

### Row-level security (manual observation; not covered by the integration test)

The index covers all rows regardless of the querying role: on a 2,000-row table with
a policy hiding half, the index reported `total_docs: 2000` while the role saw 1,000
rows. **BM25 statistics (and so scores) include rows the role cannot see.** Hidden
rows are never returned. Because of this, `get_textsearch_index_stats` is refused when
`MCPG_DEFAULT_ROLE` / `MCPG_ALLOWED_ROLES` is set. The `pg_textsearch.allow_rls` setting defaults to `on`
("Allow BM25 indexes on row-level security tables"); toggling it did not change the
query result in this test.

To reproduce:

```sql
CREATE ROLE rls_user LOGIN;
CREATE TABLE s.secret (id serial PRIMARY KEY, owner text, body text);
INSERT INTO s.secret(owner, body)
  SELECT CASE WHEN g % 2 = 0 THEN 'alice' ELSE 'bob' END, 'secret zymurgy ' || g FROM generate_series(1, 2000) g;
CREATE INDEX secret_bm25 ON s.secret USING bm25 (body) WITH (text_config = 'english');
ALTER TABLE s.secret ENABLE ROW LEVEL SECURITY;
CREATE POLICY p ON s.secret USING (owner = 'alice');
GRANT USAGE ON SCHEMA s TO rls_user; GRANT SELECT ON s.secret TO rls_user;
SET ROLE rls_user;
SELECT count(*) FROM s.secret;                                   -- 1000 visible rows
SELECT bm25_summarize_index('"s"."secret_bm25"');                -- total_docs: 2000
```

The extension function returns that same whole-index summary to any role that can call it,
so its counts are index-wide, not per-role. For that reason the MCP tool
`get_textsearch_index_stats` is **refused on the primary database** when
`MCPG_DEFAULT_ROLE`, `MCPG_ALLOWED_ROLES` or `MCPG_OIDC_ROLE_CLAIM` is set (a configured
secondary applies no tenant roles, so it is not refused there). The extension offers no
per-role variant of these figures, so there is no tenant-safe substitute to offer; use the
other read tools, which run as the tenant role.

## Measured performance (indicative only)

100,001 rows, about 12 words each, 20-word vocabulary, one Docker container on a
laptop, `\timing`, 2 to 3 runs each. Not a benchmark.

| | |
|---|---|
| Heap / BM25 index size | 12 MB / 3.8 MB |
| Top-10, two common terms (about 45k matching rows) | 2 to 5 ms |
| Top-10, same, with `@@ ... & ...` filter | 5 to 9 ms |
| Top-10, rare term (1 matching row) | 0.3 ms |
| Same top-10 with `ts_rank` over a GIN index | about 190 to 200 ms |

## Maintenance and statistics

| Function | Observed |
|---|---|
| `bm25_summarize_index('schema.idx')` | Text report: corpus stats (`total_docs`, `avg_doc_len`), `k1`/`b`, memtable, segments, on-disk size |
| `bm25_level_counts(regclass)` | `integer[]` of segment counts per level, e.g. `{1,0,0,0,0,0,0,0}` |
| `bm25_needs_compaction(regclass)` | `boolean` |
| `bm25_spill_index('schema.idx')` | Flushes the memtable to a segment; returned `4`; level counts went from `{1,0,0,0,0,0,0,0}` to `{0,1,0,0,0,0,0,0}` |
| `bm25_compact(regclass)`, `bm25_force_merge('schema.idx')` | Run cleanly (`void`) |

`get_textsearch_index_stats` wraps the read-only ones; `maintain_textsearch_index`
runs `compact`, `merge` or `spill` after confirming the relation is a `bm25` index.

## Settings

All visible after `CREATE EXTENSION`; defaults observed on 1.6.0.

| Setting | Default | Description (from `pg_settings`) |
|---|---|---|
| `pg_textsearch.library_version` | `1.6.0` | Version of the loaded library |
| `pg_textsearch.default_limit` | `1000` | Default limit when no LIMIT is detected (1 to 100000) |
| `pg_textsearch.allow_rls` | `on` | Allow BM25 indexes on RLS tables |
| `pg_textsearch.memtable_cache_enabled` | `on` | In-memory memtable cache for queries |
| `pg_textsearch.memory_limit` | `2097152` | Approximate shared-memory budget for the memtable cache |
| `pg_textsearch.memtable_pages_threshold` | `64` | Chain pages that trigger a spill |
| `pg_textsearch.bulk_load_threshold` | `100000` | Terms per transaction that trigger a spill |
| `pg_textsearch.segments_per_level` | `8` | Segments per level before compaction (2 to 64) |
| `pg_textsearch.max_segment_size` | `4095` | Maximum conservative merged segment size |
| `pg_textsearch.compress_segments` | `on` | Compress new segment blocks |
| `pg_textsearch.background_compaction_schedule` | `*/5 * * * *` | Default schedule for managed background compaction |
| `pg_textsearch.filtered_seed`, `filtered_seed_margin` | `on`, `3` | Seed the top-K from estimated filter selectivity |
| `pg_textsearch.log_scores`, `log_bmw_stats`, `log_cache_state` | `off` | Diagnostics logging |
| `pg_textsearch.debug_segment_graph_snapshot_*` | `0` | Test hooks; ignore |

## MCPg tools

| Tool | Tier | What it does |
|---|---|---|
| `get_textsearch_status` | read | Available / installed / loaded, versions, preload, default config, index count, notes on what is missing |
| `list_textsearch_indexes` | read | Every BM25 index with `text_config`, `k1`, `b`, size, partial flag, definition |
| `get_textsearch_index_metadata` | read | One index (`schema.index`) |
| `get_textsearch_index_stats` | read | Doc count, average length, `k1`/`b`, size, level counts, `needs_compaction`, raw summary |
| `textsearch_run` | read | Rank by BM25, optional tsquery filter; the index must cover the given `table` and `column`; returns the effective tsquery, the config used, and `warnings` |
| `hybrid_textsearch_vector_search` | read | BM25 leg (`<@>` + `to_bm25query`, matching rows only) fused with a pgvector leg by Reciprocal Rank Fusion; returns `{id, score, bm25_rank, vector_rank}`; needs pgvector; defaults `k=60`, equal weights, `per_leg_limit=20` |
| `maintain_textsearch_index` | write | `compact` / `merge` / `spill` on a verified bm25 index; primary only (no `database` argument); probes and level counts run on the primary, and the before/after counts are best-effort |
| `create_textsearch_index` | DDL (`unrestricted` + `MCPG_ALLOW_DDL`) | `CREATE INDEX [CONCURRENTLY] ... USING bm25` over one column; **refused when `MCPG_DEFAULT_ROLE` / `MCPG_ALLOWED_ROLES` is set** (it runs as the connection login); a failed concurrent build can leave an `INVALID` index and the error says how to drop it |

`enable_extension('pg_textsearch')` works once the library is preloaded.

## Deliberately out of scope here

* **Expression and partial indexes** are not built by `create_textsearch_index`
  (they work in PostgreSQL, see above): accepting raw SQL fragments in a DDL helper
  would widen the injection surface. Use `run_ddl`.
* **`hybrid_bm25_vector_search`** still targets `pg_search` only; the pg_textsearch
  equivalent is the separate tool `hybrid_textsearch_vector_search` (the two backends
  use different operators and cannot share one SQL template).
* **`describe_self`** does not surface pg_textsearch's preload state;
  `get_textsearch_status` does. `audit_database` has a "pg_textsearch BM25 Indexes"
  category (preload, INVALID indexes, indexes needing compaction).

## Not verified

* Behaviour on PostgreSQL 17 and 18 (the extension supports them; only 19.0 was run).
* Other text-search configurations than `english` and `simple`.
* Concurrency under heavy write load, background compaction behaviour, and the
  effect of `pg_textsearch.*` tuning settings on performance.
* The exact effect of `pg_textsearch.allow_rls = off` (the setting exists; the
  query result did not change in the one test run).
* Hybrid retrieval quality: `hybrid_textsearch_vector_search` was checked for correct
  fusion on a five-row table, not for relevance on a real corpus.
* Windows builds of the extension.
