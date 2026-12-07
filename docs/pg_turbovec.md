# pg_turbovec — verified capabilities and MCPg tools

[pg_turbovec](https://codeberg.org/gregburd/pg_turbovec) is a Rust (pgrx) extension that adds a quantized
vector index (`USING turbovec`) and its own types and operators. MCPg exposes it through `mcpg.pg_turbovec`.
It is a different extension from `pg_turboquant` (see `docs/plans/pg_turboquant-integration.md`) and from pgvector,
with a different API, so the TurboQuant tools do not work with it.

This page records what was **observed** against a real server, not what any README says. Anything not
observed is listed under [Not verified](#not-verified), and the places where a measurement disagreed with the
extension's own message are called out.

## How this was verified

| | |
|---|---|
| Extension | pg_turbovec **2.16.4**, built from the upstream `v2.16.4` tag with cargo-pgrx 0.19.4 |
| Server | PostgreSQL **19.0** (Debian, official `postgres:19` image); pgvector installed from the pgdg package for the cast tests |
| Date | 2026-12-07 |
| Method | Hand-run SQL in a throwaway container, then the facts marked **[test]** below re-asserted by `tests/integration/test_pg_turbovec_integration.py` (the others are manual observations) |
| Data | 20,000 uniform random 64-d vectors and 100,000 clustered 64-d vectors (100 cluster centres plus noise) for recall; 300 8-d vectors in the integration test |
| License / metadata | Apache-2.0, read from the source; the control file sets `schema = 'turbovec'`, `relocatable = false`, `superuser = false` |

Reproduce it (the source is built inside the container only). Save this as `Dockerfile.pgtv` (not `Dockerfile`: the
repository root already has one) and build with `-f`:

```dockerfile
FROM postgres:19
ENV DEBIAN_FRONTEND=noninteractive CARGO_HOME=/root/.cargo RUSTUP_HOME=/root/.rustup PATH=/root/.cargo/bin:$PATH
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential git ca-certificates curl pkg-config libssl-dev \
      clang libclang-dev libreadline-dev zlib1g-dev bison flex postgresql-server-dev-19 postgresql-19-pgvector \
 && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL https://sh.rustup.rs | sh -s -- -y --profile minimal --default-toolchain stable
RUN git clone --depth 1 --branch v2.16.4 https://codeberg.org/gregburd/pg_turbovec /src
RUN PGRX=$(grep -E '^pgrx *=' /src/Cargo.toml | head -1 | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1) \
 && cargo install cargo-pgrx --version "=${PGRX}" --locked
RUN cargo pgrx init --pg19=/usr/lib/postgresql/19/bin/pg_config
RUN cd /src && cargo pgrx install --release --pg-config /usr/lib/postgresql/19/bin/pg_config
```

```bash
docker build -f Dockerfile.pgtv -t pgtv-try .   # about 3 minutes on a laptop
docker run -d --name pgtv -e POSTGRES_PASSWORD=pw -p 55450:5432 pgtv-try
MCPG_TEST_DATABASE_URL=postgresql://postgres:pw@localhost:55450/postgres \
  uv run pytest tests/integration/test_pg_turbovec_integration.py -v
```

## Setup

* **No `shared_preload_libraries` entry is needed.** `CREATE EXTENSION pg_turbovec` worked on a server with it
  unset, and index scans worked in a fresh session.
* The `turbovec.*` settings are **not visible until the library is loaded** in the session (`LOAD 'pg_turbovec'`).
  `get_turbovec_status` reports the ones it can see and says when none are visible.
* The extension installs into the fixed schema `turbovec` and is not relocatable. MCPg reads the schema from
  `pg_extension` rather than assuming it.

## What the extension exposes

* **Types:** `turbovec.vector`, `halfvec`, `sparsevec`, `bitvec` (all in schema `turbovec`).
  `turbovec.vector` takes **no type modifier**: `turbovec.vector(64)` is an error (`type modifier is not allowed`)
  **[test]**, and one column may hold vectors of different dimensions.
* **Operators**, each defined for `vector`, `halfvec` and `sparsevec`: `<->` (L2), `<#>` (negative inner product),
  `<=>` (cosine distance), `<+>` (L1); and for `bitvec`: `<%>` and `<~>`.
* **Operator classes** (access method `turbovec`): `vec_ip_ops` (default), `vec_cosine_ops`, `vec_l2_ops`,
  `vec_l1_ops` on `turbovec.vector`, and `vec_colbert_ops` on `turbovec.vector[]`.
* **Functions** (about 90): the usual distance and arithmetic set, casts such as `array_to_vec`, plus
  `knn(rel, id_col, vec_col, query, k, bit_width, allowed)`, `colbert_search`, `nearest_partitions`,
  `refresh_partition_summary`, `rrf_score`, `index_degradation(oid)`, `index_is_degraded(oid)`,
  `turbovec_check(oid)` and `turbovec_version()`.
* **Settings:** 22 `turbovec.*` settings, listed under [Settings](#settings).

## Creating an index

```sql
CREATE INDEX items_emb_ip ON items USING turbovec (emb turbovec.vec_ip_ops) WITH (bit_width = 4);
```

| Observation | Result |
|---|---|
| No options at all | Works; default operator class `vec_ip_ops`, `bit_width` 4, flat index |
| `bit_width` | **1 to 4**. `0` and `5` are rejected **[test]**. Size on 20k x 64-d: 1 bit 336 kB, 2 bits 568 kB, 3 bits 720 kB, 4 bits 880 kB |
| `bit_width = 4.5` | Accepted and stored as the text `4.5` (an upstream quirk); MCPg only offers integers 1 to 4 |
| `lists` | **0 to 1,000,000** (0 = flat). `-1` is rejected **[test]**. `lists = 316` on 100k rows: 5.4 MB, `scan_fraction` 0.20 |
| `dim` | `0` (auto) or a **multiple of 8**; `12` is rejected **[test]**; a value that differs from the data fails with `dim mismatch` **[test]**; `70000` is out of bounds **[test]** |
| **Vector dimensionality** | **Must be a multiple of 8 to build an index**: 5 and 12 dimensions fail with `dim must be a multiple of 8`, 16 works **[test]** |
| `assign_dups` | `2` accepted with `lists`; `0` and `99` rejected (the upper bound was not found) |
| `graph = true` | Builds, with `WARNING: ... WITH (graph = true) is deprecated ... slower and less accurate than the default flat index`. **MCPg does not offer it** |
| Unknown option | Error: `unrecognized parameter "nonsense"` **[test]** |
| Multi-column | **Not supported:** `access method "turbovec" does not support multicolumn indexes` **[test]** |
| `CREATE INDEX CONCURRENTLY` | Works |
| Each of the four operator classes | Works |
| **pgvector `vector(64)` / `halfvec(64)` column** | Works through an expression index: `USING turbovec (((col::real[])::turbovec.vector) turbovec.vec_ip_ops)` **[test]** |

A flat build prints `NOTICE: turbovec: built a FLAT (exact) index ... recall@10 = 1.000` and suggests
`lists ~ sqrt(rows)`. **I could not reproduce that recall claim** with the default settings; see
[Recall](#recall-measured).

## Querying

* The index is used **only for the operator that matches its operator class**. With a `vec_ip_ops` index,
  `ORDER BY emb OPERATOR(turbovec.<#>) q LIMIT k` is an `Index Scan`; ordering by `<=>` is `Sort` over a `Seq Scan`.
* `<#>` returns the **negative** inner product (smaller is closer): `-19.52` for a close match.
  `turbovec.knn(...)` returns `(id, score)` where a higher `score` is closer (the self match scored `0.99999999`);
  the index normalises vectors on insert (`turbovec.normalize_on_insert` is on), so its scores are not the raw
  `<#>` values. MCPg does not wrap `knn`.
* A **NULL vector** has a NULL distance and is not indexed (`n_vectors` was 300 for 301 rows) **[test]**; MCPg drops
  those rows. Inserting the **literal** `NULL` (or `NULL::turbovec.vector`) into a `turbovec.vector` column is rejected
  with `NULL is not a valid vector value`; leaving the column out of the `INSERT` stores SQL NULL **[test]**.
* With pgvector installed, `ORDER BY (e::real[]::turbovec.vector) OPERATOR(turbovec.<#>) q` uses the expression index.
  The **unqualified** `<#>` fails (`operator does not exist: turbovec.vector <#> turbovec.vector`) when `turbovec` is
  not on `search_path`, so MCPg always writes `OPERATOR("turbovec".<#>)`.
* Calling an extension object **schema-qualified** matters for safety, as for pg_textsearch: the qualified
  `OPERATOR(...)` form produced the same plan as the plain operator.

## Recall (measured)

Recall@10 against the exact top-10 (a sequential scan with the same operator), 30 to 50 queries.

**Clustered data (100,001 x 64-d, 100 clusters), `bit_width = 4`:**

| Setting | Flat index | IVF `lists = 316` |
|---|---|---|
| defaults | 0.267 | 0.277 |
| `turbovec.rerank_multiplier = 256` | 0.267 | |
| `turbovec.probes = 64` or `316` (all cells) | | 0.277 |
| `turbovec.oversample = 20` and `rerank_multiplier = 256` | 0.967 | 0.970 |
| plus `turbovec.search_k = 1000` | **1.000** | |

Takeaways, for this dataset only:

* **`turbovec.oversample` is the knob that moved recall** (0.27 to 0.97). `probes` and `rerank_multiplier` alone did not.
* The defaults are far from the upstream notice's "recall@10 = 1.000" for a flat index. That notice describes an exact
  scan over the *quantized* codes; the default settings still returned only about a quarter of the true neighbours here,
  because the 1000 or so points inside one cluster are nearly tied and 4-bit quantization reorders them.
* Uniform random 64-d vectors (nearly equidistant) gave an even lower, noisier recall (0.46 at defaults against exact
  cosine), which says more about the data than the index. **Measure recall on your own embeddings** before relying on it.

Lower `bit_width` costs recall on the uniform data (cosine reference): 4 bits 0.456, 2 bits 0.342, 1 bit 0.290.

## Tuning from MCPg

Because the defaults can return poor results without any error, `turbovec_search` takes the four settings that
mattered as arguments, and the server can carry defaults for them.

| Setting | Per call (tool argument) | Server default (env) | Range |
|---|---|---|---|
| `turbovec.oversample` | `oversample` | `MCPG_TURBOVEC_OVERSAMPLE` | 1 to 100 |
| `turbovec.rerank_multiplier` | `rerank_multiplier` | `MCPG_TURBOVEC_RERANK_MULTIPLIER` | 1 to 1024 |
| `turbovec.search_k` | `search_k` | `MCPG_TURBOVEC_SEARCH_K` | 1 to 100000 |
| `turbovec.probes` | `probes` | `MCPG_TURBOVEC_PROBES` | 1 to 65536 (IVF indexes only) |

* **Precedence:** the per-call argument, then the `MCPG_TURBOVEC_*` default, then whatever the session already has
  (a database- or role-level setting, or the extension's own default). Ranges are the extension's own; an
  out-of-range value is rejected before any SQL runs, at startup for the env defaults.
* **How it is applied:** the search is sent as `SET LOCAL turbovec.oversample = 20.0; SELECT ...` in one call, inside
  that query's own read-only transaction. Verified on 2.16.4 through MCPg's driver **[test]**: the value is visible in the
  same call, **does not leak** to the next call on the pooled connection (which still saw the default), and changed the
  result (for one query: 3 of the true top 10 at defaults, 10 of 10 with `oversample = 20`, `rerank_multiplier = 256`).
  A multi-statement call cannot take bound parameters, so in this form the query vector (validated finite numbers) and the
  limit (a validated integer) are written into the statement; without tuning they remain bound parameters.
  (A `%` inside a quoted identifier is doubled in the bound form, otherwise psycopg reads it as a placeholder; verified
  with a table named `t%x` **[test]**.)
* **The result says what happened:** `settings_applied` lists the values set for that query, and `warnings` carries a
  reminder whenever `oversample` is effectively 1, because that is the case that recalled about 27%. The value is read
  in the same statement as the search (same connection, after any `SET LOCAL`). If the search returns **no rows** there is
  nothing to read it from, so the warning falls back to what was requested for that call (and warns when nothing was).
* **Operator-level alternative** (such a setting also appears in `get_turbovec_status` before the library is loaded;
  `library_loaded` is derived from `pg_settings`, which lists no `turbovec.*` rows until it is): set it for every client instead, with
  `ALTER DATABASE mydb SET turbovec.oversample = 20` or `ALTER ROLE app IN DATABASE mydb SET turbovec.oversample = 20`.
  Verified that such a setting is visible in a **fresh** session before the library is loaded and survives `LOAD`;
  the warning is not shown when the session already has a value above 1.
* **Cost:** a larger `search_k` is slower (a single rough timing of `search_k = 1000` looked far slower, but that harness
  was unreliable, so no number is claimed). Measure recall and latency on your own data before settling on values.

## Latency (indicative only)

* **The first query on each new connection is slow** (about 180 to 250 ms on the 100k x 64-d IVF index) because the
  index is materialised into a backend-local cache (`turbovec.cache_size_mb`, default 256; `turbovec.warn_on_rebuild`
  emits a NOTICE). The next queries took about 1 ms. For a pooled server this means each pooled connection pays the cost once.
* I did **not** obtain reliable warm flat-index or exact-scan timings (my first timing harness reused a cached plan),
  so none are claimed.

## Maintenance and health

| Function | Observed |
|---|---|
| `index_degradation(oid)` | `(degraded, lists, n_vectors, scan_fraction, est_slowdown, recovery)`, e.g. `(f, 316, 100000, 0.2025, 1, NULL)` |
| `turbovec_check(oid)` | `(wire_version, kind, n_vectors, slot_count, count_matches, duplicate_id, is_corrupt, tombstone_density, reason)`, e.g. `(8, single, 20000, 20000, t, NULL, f, 0, NULL)` |
| After `DELETE` of a third of the rows | **Not** reported degraded (`est_slowdown` 1.00, tombstone density 0); `n_vectors` stayed 5000 |
| `REINDEX` | Rebuilt the index; `n_vectors` and `slot_count` dropped to the live row count (3434) |

## Settings

Visible after `LOAD 'pg_turbovec'`; defaults observed on 2.16.4.

| Setting | Default | Range | Description (from `pg_settings`) |
|---|---|---|---|
| `turbovec.oversample` | `1` | 1 to 100 | Quantized-candidate oversampling multiplier (tunable recall) |
| `turbovec.rerank_multiplier` | `16` | 1 to 1024 | Exact-rerank window as a multiple of the requested k |
| `turbovec.search_k` | `32` | 1 to 100000 | Max candidates fetched from the index per scan |
| `turbovec.probes` | `16` | 1 to 65536 | IVF cells scanned per query (ignored by flat indexes) |
| `turbovec.max_probes` | `64` | 1 to 65536 | IVF iterative-scan cap on probe widening |
| `turbovec.max_scan_tuples` | `20000` | 1 to 10000000 | Max candidates per iterative scan |
| `turbovec.iterative_scan` | `off` | `off` / `relaxed_order` | Iterative index scan mode |
| `turbovec.bit_width_default` | `4` | 2 to 4 | Default bit width for new indexes |
| `turbovec.normalize_on_insert` | `on` | bool | Unit-normalise vectors before adding them to an index |
| `turbovec.cache_size_mb` | `256` | 0 to 65536 | Backend-local cache for materialised indexes |
| `turbovec.scan_parallelism` | `0` | 0 to 128 | Threads one scan may use (0 = auto) |
| `turbovec.build_parallelism` | `0` | 0 to 128 | Threads for `CREATE INDEX` / `REINDEX` |
| `turbovec.warn_on_rebuild` | `on` | bool | NOTICE when an index is materialised from the heap |
| `turbovec.allowlist` | empty | CSV of bigints | Per-query allowlist of heap TIDs |
| `turbovec.coarse_graph`, `hi_dim_rerank`, `out_of_core` | `auto` | enum | Coarse-cell graph, rerank widening, out-of-core serving |
| `turbovec.graph_ef`, `graph_build_partitions`, `ivf_*` | | | Graph and IVF training/append tuning |

## MCPg tools

| Tool | Tier | What it does |
|---|---|---|
| `get_turbovec_status` | read | Available / installed / loaded, version, index count, the tuning settings in effect, notes |
| `list_turbovec_indexes` | read | Every index with operator class, metric, `bit_width`, `lists`, `dim`, size, expression flag, definition |
| `get_turbovec_index_metadata` | read | One index (`schema.index`) |
| `get_turbovec_index_health` | read | `index_degradation` + `turbovec_check` for one index |
| `turbovec_search` | read | Nearest neighbours by `inner_product` / `cosine` / `l2` / `l1`; optional `oversample`, `rerank_multiplier`, `search_k`, `probes` per call (server defaults via `MCPG_TURBOVEC_*`); warns when no index can serve the metric or `oversample` is left at 1 |
| `turbovec_recall_at_k` | read | Mean recall@k of the index against an exact sequential scan (index and bitmap scans disabled), over sampled rows, with the same per-call tuning; costs `2 x sample_size` queries, one a full scan; rows with no vector are left out of both scans; warns when no index serves the metric or the planner did not use one (recall is then trivially 1.0), and when `oversample` (as the queries actually ran) is 1. The index and exact scans are separate statements, so writes between them can lower the figure slightly; it is a diagnostic sample, not a transactional guarantee |
| `create_turbovec_index` | DDL (`unrestricted` + `MCPG_ALLOW_DDL`) | Native column, or a pgvector `vector` / `halfvec` column through the fixed cast expression; **refused when `MCPG_DEFAULT_ROLE` / `MCPG_ALLOWED_ROLES` is set**; a failed concurrent build says how to drop the leftover `INVALID` index |

Column types are recognised by the **extension that owns them**, not by name: only pg_turbovec's `vector` is indexed directly
and only pgvector's `vector` / `halfvec` are cast through `real[]`. A user-defined type that merely shares those names is
refused, because casting it would run its cast function with the pool's privileges **[test]**. When checking whether a search
can use an index, an `INVALID` index, one still being built, and a partial index (whose predicate the search does not imply)
are not counted **[test]**, and a quoted column name is matched the way PostgreSQL renders it.

`enable_extension('pg_turbovec')` works (no preload step). The tools call every extension object schema-qualified,
validate and quote every identifier, and run reads in a read-only transaction. The query vector is a bound parameter
when no tuning is applied; with tuning it is written into the statement as validated finite numbers (see above).

## Not verified

* PostgreSQL 14 to 18 (only 19.0 was run), Windows builds, and pg_turbovec 2.17.0 (a newer tag exists).
* `knn`, `colbert_search` (and the `vec_colbert_ops` operator class), `nearest_partitions`,
  `refresh_partition_summary`, `rrf_score`, `halfvec` / `sparsevec` / `bitvec` as *indexed* types, `turbovec.iterative_scan`,
  and the `turbovec.allowlist` setting. They exist; MCPg does not wrap them.
* Warm-latency comparisons between flat, IVF and exact scans, behaviour under concurrent writes, and recall on real
  embedding models or at scales above 100k rows.
* The upper bound of `assign_dups`.
* `vector_search`, `vector_recall_at_k` and `hybrid_bm25_vector_search` target pgvector (the `vector` type and
  its casts) and do not accept a `turbovec.vector` column. This is deliberate: `turbovec_search` and
  `turbovec_recall_at_k` are the turbovec equivalents, and the pgvector tools' descriptions point to them.
  `hybrid_textsearch_vector_search` fuses a BM25 leg with a *pgvector* leg only.

## Tenant roles

`get_turbovec_index_health` reports whole-index figures from the extension, which include vectors that a tenant role
cannot see under row-level security. It is therefore refused on the primary database when `MCPG_DEFAULT_ROLE`,
`MCPG_ALLOWED_ROLES` or `MCPG_OIDC_ROLE_CLAIM` is set, like `create_turbovec_index`. A configured secondary database
applies no tenant roles and is not refused. The extension offers no per-role variant of these figures.
