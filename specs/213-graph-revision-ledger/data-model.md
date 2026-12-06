<!-- markdownlint-disable MD013 -->

# Data Model: Immutable Graph Revision Ledger

Phase 1 output. Entities from spec.md Key Entities, mapped to the storage
decided in research.md R2. Field types are logical; ObjectScript and Python
representations are noted where they differ.

## Storage overview

| Store                                                                                             | Kind              | Purpose                                                           |
| ------------------------------------------------------------------------------------------------- | ----------------- | ----------------------------------------------------------------- |
| `^IVG.Ledger(...)`                                                                                | Global (new)      | Head, records, statements, tuple index, idempotency, stage buffer |
| `Graph_KG.ledger_revisions`                                                                       | Table (new class) | One row per revision; history filters and paging                  |
| `Graph_KG.ledger_stats`                                                                           | Table (new class) | One row per ledger; counters (FR-051)                             |
| `Graph_KG.nodes`, `rdf_labels`, `rdf_props`, `rdf_edges`, `rdf_reifications`, `kg_NodeEmbeddings` | Existing tables   | Canonical structural graph, unchanged schema                      |
| `^KG("out"/"in"/"deg"/"degp")`, `^NKG`                                                            | Existing globals  | Derived adjacency, maintained inside the commit transaction       |

All writes to the first three rows and to the existing tables and adjacency
globals for one commit occur inside a single `TSTART`/`TCOMMIT`.

## Entities

### Ledger

One per namespace-aware graph store (FR-048). Stored under `^IVG.Ledger("meta")`.

| Field       | Type                                | Notes                                                 |
| ----------- | ----------------------------------- | ----------------------------------------------------- |
| state       | enum never-enabled/enabled/disabled | `^IVG.Ledger("meta","state")`; absent = never-enabled |
| strict      | boolean                             | `^IVG.Ledger("meta","strict")`, default 0             |
| max_ops     | integer                             | default 50,000 (FR-013)                               |
| recon_bound | integer                             | default 250,000 entities (FR-036)                     |
| head_seq    | integer                             | `^IVG.Ledger("head")`; 0 = no genesis yet             |
| stmt_next   | integer                             | `^IVG.Ledger("stmtNext")`; next statement identity    |
| lock        | –                                   | `^IVG.Ledger("head")` is the LOCK target (R5)         |

State transitions: never-enabled → enabled (creates genesis, seq 1);
enabled → disabled (no revision); disabled → enabled (adoption revision if the
canonical graph changed, else none). Enable and disable are idempotent.

### Revision

Immutable after commit (FR-023). Persistent class `Graph.KG.LedgerRevision`,
`SqlTableName = ledger_revisions`, `Final`, `DdlAllowed`.

| Column          | Type          | Constraints / notes                                     |
| --------------- | ------------- | ------------------------------------------------------- |
| seq             | integer       | IDKEY; contiguous from 1 (FR-004)                       |
| revision_id     | varchar(32)   | unique index; 32 hex chars (R4)                         |
| parent_id       | varchar(32)   | null only for seq 1 (genesis)                           |
| kind            | enum          | `genesis`, `adoption`, `changeset`                      |
| actor           | varchar(256)  | caller-asserted (FR-022a); indexed                      |
| actor_type      | varchar(32)   | `human`, `agent`, `system`, `ingest`, or other; indexed |
| conn_user       | varchar(128)  | `$USERNAME` at serialization (FR-022a)                  |
| committed_ms    | bigint        | UTC epoch ms (Q14); indexed                             |
| message         | varchar(4000) | optional                                                |
| source          | varchar(4000) | optional JSON (provenance)                              |
| correlation_id  | varchar(256)  | optional                                                |
| idempotency_key | varchar(256)  | optional; present iff supplied                          |
| op_count        | integer       | number of mutation records                              |
| stmt_first      | integer       | first statement identity allocated (or null)            |
| stmt_last       | integer       | last statement identity allocated (or null)             |

No UPDATE or DELETE path exists in the library. Immutability is enforced in
storage (FR-023): `Trigger RejectUpdate [ Event = UPDATE ]` and
`Trigger RejectDelete [ Event = DELETE ]` set `%ok = 0`, and `%OnBeforeSave`
returns an error when `..%Id() '= ""`, so both SQL and object paths refuse
changes after insert. Mutation records in `^IVG.Ledger("rec")` are written
only by `Commit`; the library exposes no writer.

### Mutation Record

`^IVG.Ledger("rec", seq, ordinal) = $LB(op, entity_kind, entity_id, attr, prior, new, graph, flags)`

| Field       | Type          | Values                                                                                                                                                      |
| ----------- | ------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- |
| seq         | integer       | revision sequence                                                                                                                                           |
| ordinal     | integer       | 1-based order of application within the revision                                                                                                            |
| op          | enum          | `create_node`, `delete_node`, `add_label`, `remove_label`, `set_prop`, `remove_prop`, `create_rel`, `delete_rel`, `set_qual`, `remove_qual`                 |
| entity_kind | enum          | `node`, `rel`                                                                                                                                               |
| entity_id   | string        | node identifier, or statement identity (decimal string)                                                                                                     |
| attr        | string        | label name, property key, qualifier key, or `""`                                                                                                            |
| prior       | string / null | exact stored representation (FR-014a); `$LB` null for none                                                                                                  |
| new         | string / null | exact stored representation; for `create_rel` the canonical tuple JSON                                                                                      |
| graph       | string / null | named graph for relationship ops                                                                                                                            |
| flags       | string        | comma list: `cascade` (detach-generated), `assigned_stmt` (identity assigned on first touch), `genesis`, `adoption`, `upsert_noop` never stored (no record) |

Upsert and replace-all operations are recorded as the primitive records they
resolve to (`set_prop`, `remove_qual`, …), never as a compound record, so
replay needs only ten record kinds.

### Statement Identity

`^IVG.Ledger("stmt", stmt_id) = $LB(s, p, o, graph, created_seq, deleted_seq)`
`^IVG.Ledger("tuple", s, p, o, graph_or_empty) = stmt_id` (live statements only)

| Field       | Notes                                                              |
| ----------- | ------------------------------------------------------------------ |
| stmt_id     | decimal string of `stmt_next` at allocation; never reused (FR-030) |
| s, p, o     | source id, relationship type, target id                            |
| graph       | named graph or `""` (default graph)                                |
| created_seq | revision that created or first assigned it                         |
| deleted_seq | revision that deleted it; absent while live                        |

Invariant: at most one live `stmt_id` per `(s, p, o, graph)` (FR-033). The
tuple index entry is killed inside the transaction that deletes the statement.

### Idempotency Binding

`^IVG.Ledger("idem", key) = $LB(seq, fingerprint)`

| Field       | Notes                                                            |
| ----------- | ---------------------------------------------------------------- |
| key         | caller-supplied, ≤ 256 chars, scoped to this ledger              |
| seq         | revision the key is bound to                                     |
| fingerprint | SHA-256 hex of canonical `{operations, actor, actor_type}` (R14) |

Written only on success inside the transaction (FR-021).

### Ledger Stats

Persistent class `Graph.KG.LedgerStats`, `SqlTableName = ledger_stats`, one
row (IDKEY = 1). Updated inside every commit transaction and by enable/disable.

| Column             | Type    |
| ------------------ | ------- |
| state              | varchar |
| strict             | bit     |
| head_seq           | integer |
| commits_ok         | integer |
| rej_stale_head     | integer |
| rej_unknown_head   | integer |
| rej_idem_conflict  | integer |
| replays_idem       | integer |
| rej_failed_op      | integer |
| rej_strict_block   | integer |
| rej_size_limit     | integer |
| rej_disabled       | integer |
| rej_lock_timeout   | integer |
| last_verify_ms     | bigint  |
| last_verify_result | varchar |
| enabled_ms         | bigint  |
| disabled_ms        | bigint  |

Strict-block and disabled rejections are counted by the Python guard through a
small `Graph.KG.Ledger.Count(kind)` method (its own tiny transaction), since
those rejections never reach `Commit`.

### Stage buffer (transient)

`^||IVG.LedgerStage(token, index) = chunk` — process-private, killed at the end
of `Commit` regardless of outcome (R6).

## Python-side value objects

| Class                | Module                                  | Role                                                                                                                                                                                                                                                                                                       |
| -------------------- | --------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `Changeset`          | `iris_vector_graph/ledger/changeset.py` | actor, actor_type, message, source, correlation_id, expected_head, idempotency_key, `ops: list[Op]`; builder methods; `canonical_json()`, `fingerprint()`                                                                                                                                                  |
| `Op` subclasses      | same                                    | `CreateNode`, `UpsertNode`, `DeleteNode(mode)`, `AddLabel`, `RemoveLabel`, `SetProperty`, `RemoveProperty`, `CreateRelationship`, `UpsertRelationship`, `DeleteRelationship`, `SetQualifier`, `ReplaceQualifiers`, `RemoveQualifier`; relationship ops accept `stmt_id` or `(source, type, target, graph)` |
| `RevisionInfo`       | `ledger/client.py`                      | dataclass mirror of a `ledger_revisions` row                                                                                                                                                                                                                                                               |
| `MutationRecord`     | `ledger/replay.py`                      | dataclass mirror of a record `$LB`                                                                                                                                                                                                                                                                         |
| `CommitResult`       | `ledger/client.py`                      | `revision: RevisionInfo`, `replayed: bool` (idempotent replay), `stmt_ids: dict[int, str]` (op index → assigned identity)                                                                                                                                                                                  |
| `GraphState`         | `ledger/replay.py`                      | reconstruction result; `nodes`, `statements`; `export_ndjson(path)`                                                                                                                                                                                                                                        |
| `DiffEntry`, `Diff`  | `ledger/replay.py`                      | sorted entries; `inverse()`                                                                                                                                                                                                                                                                                |
| `VerificationReport` | `ledger/replay.py`                      | verified head, result, differences, classification, adoption revision                                                                                                                                                                                                                                      |
| `LedgerStatus`       | `iris_vector_graph/status.py`           | added to `EngineStatus` (FR-050)                                                                                                                                                                                                                                                                           |

## Validation rules (enforced in `Graph.KG.LedgerApply`)

- Node identifier: non-empty, ≤ 256 chars, matches existing `nodes.node_id` limits.
- Label ≤ 128 chars; property key ≤ 128 chars; property value ≤ 64,000 chars.
- Reserved property names `id`, `__graph` rejected (FR-014b).
- Relationship type ≤ 128 chars; graph ≤ 256 chars.
- `create_node` on an existing identifier → error; `upsert_node` → merge.
- `create_rel` on a live tuple → error; `upsert_rel` → merge qualifiers.
- Any reference to an identifier deleted earlier in the same changeset → error.
- `delete_node` strict with live incident statements → error; detach → cascade
  records ordered by `stmt_id` ascending.
- Weight is qualifier key `weight`; must parse as a number when present (FR-009b),
  because it is projected into adjacency.
- Error payload: `{ "error": kind, "op_index": n, "reason": text, "head": id }`.

## Error kinds (Python exception hierarchy, `ledger/errors.py`)

All subclass `LedgerError(IVGError)`:

`LedgerNotEnabledError`, `LedgerDisabledError`, `LedgerStrictModeError`,
`StaleHeadError(current_head)`, `UnknownRevisionError`,
`IdempotencyConflictError`, `ChangesetOperationError(op_index, reason)`,
`ChangesetTooLargeError(limit)`, `EmptyChangesetError`,
`ReconstructionTooLargeError(bound, estimate)`, `LedgerLockTimeoutError`,
`LedgerTransactionOpenError` (FR-047 fail-closed), `LedgerInconsistencyError`.
