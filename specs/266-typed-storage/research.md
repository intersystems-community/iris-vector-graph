# Research: typed storage (spec 266)

Two research passes on 2026-12-06: one measured on `ivg-iris-enterprise` (Studio, scratch namespaces IVG470T1 and
IVG470T2, both dropped), one read the code at 357c8c06 with no IRIS. Runs are medians of at least 5 warm runs; the
spread is given where it matters. The run logs and probe scripts stay outside the repository with the lead.

## R1. Where the node marker lives

**Decision.** A global beside `rdf_props` (`^IVG.PropType`), not a column and not a side SQL table. Two triggers on
`rdf_props`, `AFTER UPDATE` and `AFTER DELETE`, both `FOR EACH ROW_AND_OBJECT`, each kill the row's marker. A 4.9.0
writer sets the marker after its row write, in the same transaction. Markers are **sparse**: a value gets one only when
its type differs from the type 4.8.0's `RETURN` reads from its bytes (a string that spells a boolean, a list, a map or
`"\u0000"`; on relationships also number-like text and the float/integer distinction JSON cannot show). No marker means
"read by 4.8.0's rules" (FR-014).

**Rationale.**

- Any change to `rdf_props`' storage (a column or a second data node) makes 4.8.0's `Graph.KG.PropWrite.Layout`
  (`iris_src/src/Graph/KG/PropWrite.cls:66-102`) refuse the table: a 4.8.0 `SET n.p = toInteger(n.p)` over `'30'`
  failed with SQLCODE -149 and wrote nothing. 4.8.0's `initialize_schema()` redeploys its classes whenever the
  fingerprint differs (`_engine/class_deploy.py:38`), so a column breaks FR-017 in practice. Triggers are not storage;
  4.8.0's Layout and its direct readers accept them.
- Measured on the unmodified engine over a marked row, the AFTER triggers lose the marker on every older write route
  that runs a statement: Cypher `SET` (identical text included), the `Prop_Set` direct-write path, `+=`, map replace,
  `MERGE ... ON MATCH SET`, `SET n.p = null`, `REMOVE`, `store_node`, delete and re-create, the ledger's update. They
  fire under `%NOCHECK`, `%NOINDEX`, `%NOLOCK`, `%NOJOURN` and `INSERT %NOINDEX %NOCHECK`; only `%NOTRIGGER` skips
  them, which no IVG write to `rdf_props` uses. They survive a 4.8.0 `initialize_schema()`.
- A BEFORE trigger cannot clear a column (`Set {col*N} = ""` has no effect). A `COMPUTEONCHANGE` check column, or a
  check value the reader compares, misses an identical-bytes rewrite, which is the case FR-017 is about (4.8.0 writing
  the boolean `true`, bytes `true`, over a 4.9.0 string `'true'`).
- Sparse markers make the upgrade free for existing values (FR-011 is their default reading) and keep markers rare.
- The only stale case: an older write that runs no statement (the 4.8.0 ledger's no-op skip on identical text,
  `bulk_create_nodes`' merge over an existing value). No storage mechanism sees a write that never happens; FR-017
  states it.

**Alternatives.** A column with an AFTER trigger blanking its slot (cheapest read, breaks 4.8.0's PropWrite); a
reader-compared check value (misses identical bytes); a side SQL table (a trigger running SQL per row and a join per
read, with nothing gained over a global).

**Key.** The marker is keyed by the row's natural key, `(graph_id, s, key)`, with the triggers killing by the old
values (`{graph_id*O}`, `{s*O}`, `{key*O}`). Bulk writers using `executemany` get no rowids back, and the natural key
survives a snapshot restore and a re-key that rewrites rows. Measured migration-style marking: 86 million values a
minute by natural key, 74 million by rowid, 9.6 million for a column `UPDATE`.

## R2. Read cost of the node marker

**Measured** (100,000 nodes, 7 warm runs, medians), a reader that passes `%ID` into a new UDF for every value:

| Shape                  | Global marker  | Column (rejected) |
| ---------------------- | -------------- | ----------------- |
| `RETURN n.a, n.b, n.c` | +6.3% to +7.5% | about -2%         |
| `ORDER BY n.p`         | +9.8% to +15%  | +4% to +7.5%      |
| `properties(n)`        | +3%            | about 0           |
| filters                | plan noise     | plan noise        |

The cost is the extra UDF argument per value, not the `$Get` of the global.

**Decision.** The marker is consulted only for text that can carry one, inside functions that already run, and a node
value is read by its row:

1. `RETURN x.p`: `CY_TYPED_ID(pN.%ID)` replaces `CY_TYPED(%EXACT(pN.val))`. It reads the row's `graph_id`, `s`, `key`
   and `val` from the data global (contracts/storage.md, "The row readers") and looks the marker up only when the
   text could be another kind (`'true'`, `'false'`, `$Char(0)`, text starting with `[`, `{` or `$Char(1)`).
2. `properties(n)`, a whole node and `collect(n)`: the lookup moves inside the typed twin of `CY_PROPS_MAP` and inside
   `Graph.KG.Cypher.Props.Get`, which already hold `s` and the key.
3. `ORDER BY x.p`: `CY_SORT_ID(pN.%ID)` replaces `CY_SORT_KEY(pN.val, 'x')`; an unmarked value gets
   `CY_SORT_KEY`'s own key.
4. `RETURN r.k`: a SQL `CASE` on the leaf's text (`typed_kinds.rel_guard_sql`) in front of `CY_RPROP_T`, with
   `CY_REL_PROP` for every other row.

**Gate (T018, SC-005).** `scripts/bench/typed_read_spike.py` on the Studio, scratch namespace IVG470R1:
100,000 nodes of five properties and 100,000 relationships, about 1% marked values. There were 10 interleaved A/B runs
of each shape after 2 warm runs, with every row fetched over the DB-API. The table gives the on/off median minus 1.
The guard and per-key-flag columns are the reader this section first proposed: a SQL `CASE` on the node guard in front
of `CY_TYPED_T(val, graph_id, s, key)` and `CY_SORT_T(val, CY_PKIND_T(...))`. The per-key flag also read typed only
the keys that held a marker, and it was measured on the two shapes over budget. The row-reader column is the reader
adopted, measured after its layout lookup was keyed by namespace and table.

| Shape                  | Guard  | Guard and per-key flag | Row reader |
| ---------------------- | ------ | ---------------------- | ---------- |
| `RETURN n.a, n.b, n.c` | +6.40% | +5.73%                 | -18.81%    |
| `properties(n)`        | +2.26% | not run                | +1.32%     |
| `ORDER BY n.p`         | +8.06% | +3.19%                 | +0.68%     |
| `WHERE n.c = 'v7'`     | +2.35% | not run                | +2.35%     |
| `RETURN r.p`           | +2.52% | not run                | +3.93%     |

The row reader passes every shape. Both arms answer the same 100,000 rows for each shape. They differ only in the
marked cells: 1,914 for `RETURN n.a, n.b, n.c`, 2,861 for `properties(n)`, 4,907 for `RETURN r.p` and none for
`ORDER BY`, which returns no property. Before the layout fix the row reader measured -25.26%, +2.59%, +2.94%, +2.09% and
+2.29%. After it, but before `CY_SORT_ID` called `CY_SORT_KEY` directly, `ORDER BY n.p` measured +4.89% and then +5.46%.

**Why the guard costs what it does.** Probes on the same data, interleaved:

- The `CASE` costs about 7% by itself, even with the same function on both branches: IRIS evaluates the guard's
  `%EXACT`, `IN` and `SUBSTRING` per row and gains nothing from it.
- Every extra argument costs, whether it is a literal or a column. Three more arguments on each of three columns cost
  about 13%, which is why the first R2 reader (`%ID` passed beside `val`) and `CY_TYPED_T`'s three key columns were
  over budget. The `$Get` of the marker global is not what costs.
- A function given the row's `%ID` alone reads the row from the data global itself. The query then reads no `val` of
  its own, so SQL skips the data node it would have fetched: 25% to 33% faster for `RETURN n.a, n.b, n.c`, and about
  19% at the gate's load.
- Each class-method call costs per row: going through `CY_SORT_T` to reach `CY_SORT_KEY` put `ORDER BY` near the 5%
  limit, and calling `CY_SORT_KEY` directly took it back to +0.7%.

**The privilege check (4.6.0 R280).** Each typed reader reads globals, which IRIS checks against the database
resource only, so each checks SELECT on the table they stand for. A check per value through `RequireSelect` costs about
40 µs for a user without %All (`RETURN n.a, n.b, n.c` +2206%). Each reader's body therefore starts with an inline check
(`legacy.typed_select_check`): a process holding %All passes at once. Any other process passes when its last check of
that table, under the same `$Namespace`, `$Username` and `$Roles`, passed within the last second. Otherwise it runs
`RequireSelect`. The pass is kept in the process-local public variable
`%IVGTyped(table, $Namespace, $Username, $Roles)` as an expiry, `$ZHorolog` + 1. Only ObjectScript running in the
process can set a local, and such code can already read the tables' globals directly. A caller with SQL only cannot set
one. Only a pass is kept, so a REVOKE takes effect on a live connection within 1 second
(tests/e2e/test_266_typed_privileges_e2e.py). IRIS itself refuses a revoked SELECT on the next execute.

Measured per value on the Studio, 1,000,000 calls:

- a passing check through the `^||` cache with five subscripts: 249 ns;
- the % local holding `$ListBuild($Namespace, $Username, $Roles, expiry)`: 260 ns;
- the same local subscripted by those three: 194 ns;
- `$ZHorolog` alone: 10 ns;
- one more class-method call: about 200 ns.

So the readers read inline rather than through a `Graph.KG.Cypher.TypedProps` method. `properties(n)` measured +1.9%
with the body inline and +5.0% with the same code in a class method.

Run logs and result files stay outside the repository with the lead. The script at f5b96268 still has the guard
spelling (`--mode guard`, `--key-flag`). The current script measures the row reader only.

## R3. Write cost on the bulk paths

**Measured.** `bulk_create_nodes` of 100,000 nodes x 3 properties: 14.43 s without, 14.26 s with the triggers and a
marker on every row, 13.60 s with a column (6 runs each). `UNWIND ... CREATE`: +2.0% with the triggers and global. The
run-to-run spread on the Studio was about ±8% while other work ran.

**Decision.** The triggers and sparse markers are within budget. SC-004 is measured with interleaved A/B runs (at
least 10 each, alternating, nothing else running on the container), comparing medians, as the item 11 trigger cost was.

## R4. Relationship properties

**Today.** `create_edge` writes native JSON leaves except `weight=` (`_engine/nodes_edges.py:347`, a string). Cypher
`CREATE` writes numbers as JSON strings (`cypher/translator.py:496-500`, `:539`). Cypher `SET` writes native numbers but
loses float-ness (`1.0` becomes `1`). The ledger rewrites every leaf as a string, and one `set_qual` restrings the row's
other leaves (`LedgerApply.cls:124-143`, `:728-741`). Readers read any number-shaped string as a number, partly in
Python (`parse_rel_prop_text`, a breach of AGENTS.md hard rule 1).

**Decision.**

1. Every 4.9.0 relationship writer writes native JSON leaves: an integer a JSON integer, a boolean `true`/`false`, a
   list or map its JSON, a string a JSON string, a float a JSON number from Python's `repr`, and NaN and the infinities
   as the strings `"NAN"`, `"INF"`, `"-INF"` that `_cypher_json_number` already uses. A new ObjectScript setter takes
   the kind explicitly and never applies `+val` to a float.
2. The marker is the same mechanism as R1: a global (`^IVG.QualType`) keyed by the row's natural key
   `(graph_id, s, p, o_id, ekey)`, killed by `AFTER UPDATE` and `AFTER DELETE` triggers on `rdf_edges`. It holds the
   overrides only for leaves whose JSON does not say their kind: a float with an integral value, a NaN or infinity
   string, and a string that 4.8.0 would read as a number, boolean, list or map. A row with no marker reads by 4.8.0's
   rules.
3. One mechanism for both stores (constitution V). The CRC-checked marker the code-reading pass proposed (a checksum of
   the qualifiers text in the marker) is rejected: like a check column it misses identical-bytes rewrites, which the
   triggers catch.

**Granularity.** A relationship's marker covers the row: an older write to any leaf unmarks every leaf of that row,
and they fall back to 4.8.0's reading. The UPGRADE notes say so. `create_edge(on_exists="skip")` from an older IVG
runs no statement, so the row keeps its 4.9.0 types.

**Key.** The code-reading pass proposed keying by `edge_id` and staging by rowid; the natural key is kept for both
stores (bulk `executemany` returns no rowids, and a restore rebuilds `edge_id`).

**Coexistence.** Item 11 (4.9.0) adds a `BEFORE INSERT/UPDATE` trigger on `rdf_edges` and has `BulkLoader` insert with
`%NOTRIGGER`. The loader only inserts, and a new row carries no marker, so `%NOTRIGGER` on its insert loses nothing;
a loader write that needs a marker (an ambiguous string) sets it after the insert.

**Live checks (T016).** Measured 2026-12-06 on `ivg-iris-enterprise` (IRIS 2026.3.0AI build 113U), in scratch
namespaces set up from this branch and, for the 4.8.0 reads, from the v4.8.0 source archive.

1. `%DynamicObject.%Set(key, text, "number")` does not keep the text: `"1.0"` is stored as `1`, `"1e+20"` as
   `100000000000000000000`, `"-0.0"` as `0` and `"3.50"` as `3.5`. A `$DOUBLE` value behaves the same, and
   `%Set(key, text, "json")` raises `<ILLEGAL VALUE>`. A writer cannot build a float leaf with `%Set`.
2. `%FromJSON` then `%ToJSON` keeps every number token byte for byte: `[1.0,2,1e+20,1E20,-0.0,3.50,0.1,1.5e-7]` comes
   back as written, at top level, nested in a list or map, and after a `%Set` or `%Remove` of another key of the same
   object. `%Get(key,, "json")` and `%GetNext(.k, .v, .t)` answer `1.0`. A writer that splices the leaf's JSON text into
   the qualifiers text, or parses and reserializes it, keeps a float's spelling.
3. No 4.8.0 code writes the `rdf_edges` data global directly, and only `Graph.KG.PropWrite.SetVal` writes the `val` slot
   of `rdf_props`, from inside an `UPDATE`. Every older relationship write goes through the SQL filer, so the triggers
   see it.
4. How 4.8.0 reads a relationship leaf (`RETURN r.k` and `properties(r)` agree unless said): a JSON `1.0`, `1e+20` or
   `2.5` reads as a float, a JSON `1` as an integer, `true` as a boolean, a list or map as itself. Of the strings,
   `"0.95"` reads as a float, `"1"` as an integer, `"true"`/`"false"` as booleans, `"[1, 2]"` as a list and
   `'{"a": 1}'` as a map, while `".95"`, `"1e20"`, `"inf"`, `"P1D"` and `"True"` read as strings, and so do `"NAN"`,
   `"INF"` and `"-INF"`. `""` and `"\u0000"` read as `''`. A JSON `-0.0` reads as `0.0` in `RETURN r.k` and as `-0.0`
   in `properties(r)`.

What follows for the markers: a float written with a point or an exponent needs no marker (4.8.0 already reads it as a
float), NaN and the infinities need marker `F` (4.8.0 reads their strings as strings), and a string needs marker `S`
exactly when 4.8.0 would read its text as another kind. data-model.md's note that `"NAN"`/`"INF"` read as floats is
wrong on 4.8.0.

**Trigger checks (T007, T008, T012c).** On the same container, with the four triggers declared by `initialize_schema()`:

- A marker is killed by every statement on its row: an `UPDATE` of identical bytes, of other text, of the same text as
  another kind, with `%NOCHECK`, `%NOINDEX`, `%NOLOCK` or `%NOJOURN`, through `Prop_Set`, an `UPDATE` of the key alone,
  an object `%Save`, and a `DELETE`; a re-key kills the old key's marker and any stale one at the new key. Only
  `%NOTRIGGER` keeps it. Another row's write leaves it.
- An object `%Save` that sets a property to the value it holds leaves the object unmodified (`%IsModified()` 0), files
  nothing and fires no trigger; the marker stays, and so do the bytes it describes.
- On `rdf_edges` the triggers run beside item 11's `BEFORE` trigger and the spec 252 functional index, declared and not:
  item 11's refusal (SQLCODE -132) leaves the row and its marker, and `^KG("out", ...)` still follows the row.
- A NULL `graph_id` or `ekey` reaches the trigger bodies as `""` and is keyed at `$Char(0)`, with no `<SUBSCRIPT>`.
  Measured on a scratch table with nullable columns: the graph tables' key columns are `NOT NULL` with indexes on them,
  and a row inserted there with `%NOINDEX` is in no index (the bitmap extent included), so every `UPDATE` and `DELETE`
  answers SQLCODE 100 for it and it cannot be reached by SQL at all.
- A staged marker lands with its row and never outlives a statement that fails (SQLCODE -120: no marker, no stage) or a
  rolled-back transaction. In the default commit mode the statement runs at `$TLevel` 1 or more, so the stage is the
  journaled `^IVG.TypedStage($Job, ...)` and the statement's rollback takes it back; a failed statement inside a
  caller's transaction keeps the earlier statements' markers. In commit mode NONE (`$TLevel` 0) nothing is rolled back,
  so the stage is the process-private `^||IVG.Stage`, and the trigger moves a stage only when its bytes are the row's
  new bytes, so a stage left there never marks another write.
- `TRUNCATE TABLE` fires no `AFTER DELETE` trigger. IVG has no `TRUNCATE` path; `Graph.KG.TypedStore.KillGraph` and
  `KillAll` are the cleanup for whoever truncates a graph table.
- The `val_key` backfill (`UPDATE %NOTRIGGER ... SET val = val`) keeps every marker; a graph erase and a test reset
  take the markers of the rows they delete; a `BulkLoader` insert at a key holding a stale marker kills it.

## R5. Ledger records

**Today.** `Changeset.set_property` sends every value as text; records hold `"S"`/`"N"`-encoded text in a `$LB`; the
record digest covers the canonical record including `flags`; the state root hashes leaves over text; the no-op skip
compares text; export versions 1 and 2 write values as strings.

**Decision.**

1. **Wire.** A 4.9.0 op carries `"type"` beside `"value"` (`string`, `integer`, `float`, `boolean`, `list`, `map`, `null`);
   `"value"` is the canonical text (`str(int)`, `repr(float)`, `true`/`false`, `canonical_dumps` for a list or map,
   a string itself). An op without `"type"` is from an older client and is stored unmarked and recorded untyped. The
   fingerprint omits `"type": "string"`, so an all-string changeset keeps its fingerprint across the upgrade; a
   changeset holding other kinds gets a new fingerprint, and reusing a 4.8.0 idempotency key for it is a loud
   `idempotency_conflict`, documented.
2. **Record.** The `$LB` shape and the `"S"`/`"N"` encodings stay. Types travel in `flags`: `pt=<kind>`, `nt=<kind>`,
   `rv=2`, appended after any existing flag in that order. A record without them is version 1 and keeps 4.8.0's
   canonical bytes. 4.8.0's `CanonicalRecord` already hashes `flags`, so a 4.8.0 `verify()` of a chain holding 4.9.0
   records passes.
3. **State root.** It stays over text (rule L2), so 4.8.0 and 4.9.0 commits can interleave. A root that covers types
   (L1) would make 4.9.0's `verify()` fail after any 4.8.0 commit, which FR-017 rules out.
4. **Diff, merge, revert (spec 265).** They compare (text, kind), never the state root alone: a type-only change
   is a change to diff, merge and revert, though the root does not move. A test pins it (T052). A revert across a
   record a 4.8.0 client wrote writes that record's value back untyped, because the record holds no kind: an
   untyped write is what the record says, so the revert is faithful to it.
5. **No-op skip.** `SetProp` and `MergeQuals` compare (kind, value), numbers by value; a type-only change is written
   through the typed `Prop_Set` twin and recorded.
6. **Replay, diff, export.** State holds (text, kind or none). The export is version 3 only when a typed value is
   present (`{"type": ..., "value": ...}`; an untyped value stays a plain string); a state reached only by 4.8.0
   revisions exports version 1 or 2 byte for byte. Tombstones (spec 256) drop the type flags.

**Pinned bytes that must not change:** `tests/unit/test_480_state_root_oracle.py`, `tests/unit/test_480_ledger_chain.py`,
`tests/unit/test_480_ledger_chain_source.py`, `tests/e2e/test_480_record_digest_e2e.py`,
`tests/e2e/test_480_state_root_oracle_e2e.py`, `tests/e2e/test_480_stateroot_e2e.py`,
`tests/e2e/test_480_ledger_chain_e2e.py`, `tests/e2e/test_480_upgrade_ledger_e2e.py`, `tests/oracle/ledger_state_root.py`,
`tests/unit/test_480_unreadable_export.py`, `tests/unit/test_263_ledger_export_stable.py`,
`tests/e2e/test_263_ledger_export_stable_e2e.py`. `tests/unit/test_ledger_changeset.py::test_values_are_strings`
changes on purpose.

## R6. Names and redeploys

A 4.8.0 `initialize_schema()` reinstalls 4.8.0's classes and `CREATE OR REPLACE`s its UDFs under every shared name;
nothing removes unknown ones. So typed behaviour goes behind new names only (FR-026): for example `CY_TYPED_T`,
`CY_PROPS_MAP_T`, `CY_RPROP_T`, `Prop_SetT`, a typed JSON setter. Old names keep 4.8.0's behaviour, so a 4.8.0
translator calling them answers as today. 4.9.0 records its class fingerprint and checks it before a typed write;
a mismatch redeploys (inside `initialize_schema()`) or raises an error naming the swap.

## R7. Inventory

Writers of `rdf_props.val`: 25, among them two the first spec draft missed (`post_commit_properties` in
`ledger/client.py:617`, which stores `True` as `'1'`; `PropWrite.SetVal`'s direct global write). Writers of
`rdf_edges.qualifiers`: 24 user-facing and 5 internal. A third store holds relationship values: temporal edge
attributes in `^KG("edgeprop")` (`TemporalIndex.cls:130`). About 40 readers decide a stored value's type (SQL
functions, `_finish_sql_result`, `get_nodes`, Bolt, `Graph.KG.Cypher.Props.Get`, the ledger). The task list carries
the full table, one test case per route.

## R8. Rowid and rebuilds

Natural-key markers survive a restore. Any operation that rebuilds `rdf_props` or `rdf_edges` under new keys (a
re-key, the legacy rescue) moves or kills the matching markers in the same step, and `verify()` reports and prunes a
marker with no row (FR-016).

## R9. Native plans on a typed namespace (T029, open decision)

Graph.KG.Cypher.Exec and Graph.KG.Cypher.Gen read a node value's stored bytes and know no marker, and FR-026 keeps
their bodies 4.8.0's. So a native plan on a typed namespace answers a stored '[1, 2]' marked "S" as the list.

What runs now, option (c): on a typed namespace the engine sends any statement whose native plan returns, sorts on,
groups by or filters on a stored node value (any key other than the node id) to the SQL path
(`native_plan.reads_stored_values`), logs it at debug level and counts it in `_typed_rerouted_sql`. A plan that reads
node ids only still runs natively.

What (c) costs, measured on the Studio (IVG470U4: 200,000 nodes, 1,000,000 property rows, 136,740 edges; 2 warm-up
runs, then 10 runs of each path, interleaved; median ms; the native path timed with the reroute turned off):

| Shape                                                        | Native ms | SQL ms | SQL over native |
| ------------------------------------------------------------ | --------- | ------ | --------------- |
| `MATCH (n:L) RETURN n.a, n.b, n.c` (200,000 rows)            | 2102      | 2015   | -4%             |
| `MATCH (a:L)-[:R]->(b) RETURN a.node_id, b.a` (135,000 rows) | 1131      | 1211   | +7%             |
| `MATCH (n:L) RETURN n.node_id ORDER BY n.p LIMIT 100`        | 97        | 474    | +391%           |
| `MATCH (a:L)-[:R]->(b) RETURN b.a ORDER BY b.a LIMIT 100`    | 141       | 894    | +536%           |
| `MATCH (n:L) RETURN n.c, count(*)`                           | 28        | 306    | +983%           |

Spec 257's SNB benchmark shapes were not rerun here. The cost is over the 5% budget on four of the five shapes, so the
choice between (a) and (b) is the owner's. Neither is implemented.

- (a) Twin executor classes (for example `Graph.KG.Cypher.TypedExec` and a typed generator) that read the marker, which
  the engine calls on a typed namespace; Exec and Gen keep 4.8.0's bodies, as FR-026 says. Cost: a second copy of
  the executor and generator to keep in step.
- (b) Amend FR-026 to exempt Exec and Gen, and give their value reads the marker.

Whether the class fingerprint covers Exec and Gen (read from the code, not measured):
`^IVG.Typed("fingerprint")` is a copy of `^IVG.Deploy("fingerprint")` that `TypedStore.MarkTyped` takes when
`initialize_schema()` turns typed storage on. The deploy fingerprint (`class_deploy.fingerprint`) is one SHA-256
over every shipped class's name and full source text, in name order, which includes
`Graph/KG/Cypher/Exec.cls` and `Gen.cls`. The deploy kills it before loading and writes it only after a clean
compile. So a 4.8.0 `initialize_schema()` that reinstalls 4.8.0's Exec changes it, and `check_typed_classes` refuses
a typed engine there, which is what (b) needs. Two limits:

- It is one hash of the source set the Python side sent, not a hash per class and not of the compiled code on the
  server. A class loaded outside `initialize_schema()` (a `$System.OBJ.Load`, an editor's save) leaves it unchanged.
- The compiled plan classes Gen writes (`IVGC.P*`) are not in it. They carry their own stamp, `Exec.BuiltAt()` and
  `Gen.BuiltAt()`, so a redeploy of either class invalidates them.
