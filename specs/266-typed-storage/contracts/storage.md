# Contract: storage (spec 266)

## Tables

`Graph_KG.rdf_props` and `Graph_KG.rdf_edges` keep their columns, storage and indexes. A plain SQL `SELECT *`
answers the same columns and bytes as 4.8.0. 4.8.0's `Graph.KG.PropWrite.Layout` accepts both tables.

## Triggers

| Table       | Trigger               | Event        | Order          | Body                                                                                                                                                            |
| ----------- | --------------------- | ------------ | -------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `rdf_props` | `ivg_typed_props_upd` | AFTER UPDATE | row and object | `TypedStore.AfterUpdateProp({graph_id*O},{s*O},{key*O},{graph_id*N},{s*N},{key*N})`: kill the old key's marker, move a staged marker for the new key into place |
| `rdf_props` | `ivg_typed_props_del` | AFTER DELETE | row and object | the same                                                                                                                                                        |
| `rdf_edges` | `ivg_typed_edges_upd` | AFTER UPDATE | row and object | `TypedStore.AfterUpdateQual(old key, new key)`, the same for the row's marker                                                                                   |
| `rdf_edges` | `ivg_typed_edges_del` | AFTER DELETE | row and object | the same                                                                                                                                                        |

The bodies only call `Graph.KG.TypedStore` class methods, which map a NULL or `''` subscript to `$Char(0)`. No IVG
delete uses `%NOTRIGGER`. Item 11's `BEFORE INSERT/UPDATE` trigger on `rdf_edges` is
unaffected. `initialize_schema()` creates the triggers idempotently; a 4.8.0 `initialize_schema()` leaves them.

## New SQL functions (schema `Graph_KG`, created by 4.9.0 only)

| Name              | Arguments                                                                                 | Answers                                                          |
| ----------------- | ----------------------------------------------------------------------------------------- | ---------------------------------------------------------------- |
| `CY_TYPED_ID`     | `id` (the `rdf_props` row's `%ID`)                                                        | `CY_TYPED_T`'s answer for that row                               |
| `CY_SORT_ID`      | `id` (the `rdf_props` row's `%ID`)                                                        | `CY_SORT_T`'s key for that row's value and marker                |
| `CY_TYPED_T`      | `val, graph_id, s, key`                                                                   | `CY_TYPED`'s marked text, with the marker's kind when one exists |
| `CY_PKIND_T`      | `graph_id, s, key`                                                                        | the marker letter of one node value, or `''`                     |
| `CY_PROPS_MAP_T`  | as `CY_PROPS_MAP`                                                                         | the property map with each value's kind                          |
| `CY_RPROP_T`      | `qualifiers, graph_id, s, p, o_id, ekey, leaf`                                            | one relationship leaf, marked as `CY_TYPED` marks                |
| `CY_RPJSON_T`     | `qualifiers, graph_id, s, p, o_id, ekey, leaf`                                            | one relationship leaf as JSON, with its kind (`null` for none)   |
| `CY_RPROPS_MAP_T` | `qualifiers, graph_id, s, p, o_id, ekey`                                                  | the relationship's properties with kinds                         |
| `CY_SORT_T`       | `val, kind`                                                                               | a sort key that orders by openCypher's kind order, then value    |
| `CY_JCMP_T`       | as `CY_JCMP`; each stored operand is the marked text `CY_TYPED_T` or `CY_RPROP_T` answers | typed comparison                                                 |
| `CY_QSET_T`       | `qualifiers, leaf, text, kind`                                                            | qualifiers JSON with the leaf set natively                       |
| `CY_QMERGE_T`     | `graph_id, s, p, o_id, ekey, writes, replace`                                             | the row's marker after a typed UPDATE writes `writes`            |
| `CY_QCOPY_T`      | `qualifiers, leaf, source qualifiers, source leaf`                                        | qualifiers JSON with the leaf copied as the source stores it     |
| `CY_JLEAF_T`      | `json, leaf`                                                                              | one leaf of a JSON object as its JSON text (`null` for none)     |
| `CY_VLP_PATHS_T`  | as `CY_VLP_PATHS`                                                                         | its trails, each relationship's properties read by the marker    |
| `CY_VLP_CHAIN_T`  | as `CY_VLP_CHAIN`                                                                         | its path, each relationship's properties read by the marker      |

The marked-text encoding is `prop_values.py` clause 1's (`$Char(1)` + letter + text); "S" now also marks a string
that a marker says is a string.

### The row readers

In a typed namespace `RETURN x.p` of a node value is `CY_TYPED_ID(pN.%ID)` and `ORDER BY x.p` is
`%EXACT(CY_SORT_ID(pN.%ID))`, where 4.8.0's translator writes `CY_TYPED(%EXACT(pN.val))` and
`%EXACT(CY_SORT_KEY(pN.val, 'x'))`. Each takes the row's `%ID` alone, reads `graph_id`, `s`, `key` and `val` from the
table's data global, and looks up `^IVG.PropType` only for text that can carry a marker (`typed_kinds.node_guard`:
`'true'`, `'false'`, `$Char(0)`, text starting `[`, `{` or `$Char(1)`). The query then reads no `val` column of its own,
which is why the gate measured `RETURN n.a, n.b, n.c` faster than without typed reads (research.md R2).
`properties(x)` reads through `CY_PROPS_MAP_T` (same arguments as `CY_PROPS_MAP`), and `RETURN r.k` through
`CY_RPROP_T` for every row: it marks each leaf (a JSON integer "N", any other JSON number "D", a boolean, list or
map "J", a string by its marker, and a string with no marker by `typed_kinds.rel_reading_480`), so the column is a
typed-value column with no text guess after it. No leaf guard sits in front: `CY_REL_PROP`, the reader it would fall
back to for a non-string leaf, cannot read a JSON number such as `1e300`, and its body is 4.8.0's. A leaf inside
`collect()`, a list or a map reads through `CY_RPJSON_T`. A `WITH` column of a leaf keeps 4.8.0's text, which a later
filter compares, and carries the `CY_RPROP_T` read in `__t_<alias>` beside it; a `WITH` of the relationship carries
the rest of the row's key (`__edge_<v>_g`, `_k`, `_ss`, `_so`). An undirected match's row reads its stored `s`, `p`
and `o_id` (`_os`, `_p`, `_oo`) and `ekey`. A list element read from JSON spells the empty string `"\u0000"`, IRIS's
own `''` ($Char(0)): `JSON_TABLE` answers a JSON `""` element as SQL `''`, which IRIS returns as NULL.

A variable-length walk reads through `CY_VLP_PATHS_T` and `CY_VLP_CHAIN_T`: 4.8.0's bodies, made from them at setup
(`schema.typed_walks`), reading `graph_id` and `ekey` beside each row and writing each relationship with
`TypedProps.RelJson`, whose properties are `CY_RPROPS_MAP_T`'s map. `properties(x)` of a walked relationship reads that
map as it is. IRIS reads a walk's relationships again as JSON (`JSON_TABLE` over the path), and its JSON has no NaN or
infinity, so a float leaf the marker calls NaN or an infinity is its stored text there (`"NAN"`, `"INF"`, `"-INF"`).
The Python walks (a variable-length pattern with a property map, `shortestPath`, the labelled-source route) read
`CY_RPROPS_MAP_T`'s map in place of the stored qualifiers, with the same rule.
A list of a path relationship's leaf (`[x IN relationships(p) | x.k]`, over a walk or a fixed path) lists
`CY_JLEAF_T`'s JSON of the leaf in the relationship object, whose kinds the marker has already given.

### The Cypher relationship writers

A typed `CREATE` or `MERGE` of a relationship stores the leaves `typed_kinds.rel_write` gives for properties known
before the query runs (a literal, a parameter, a `WITH` name bound to one), and sets the row's marker with
`CY_SET_QUAL_T` on the rows the statement wrote, matched by their qualifiers text, in the same transaction. A typed
`UPDATE` of `qualifiers` (`SET r.k`, `SET r = map`, `SET r += map`, `ON CREATE` / `ON MATCH SET`, `REMOVE r.k`)
writes a known value through `CY_QSET_T` and wraps the new qualifiers in
`CY_STAGE_QUAL_T(row key, CY_QMERGE_T(row key, writes, replace), new qualifiers)`. The AFTER UPDATE trigger kills the
row's marker and installs the stage, so the marker keeps every leaf the statement did not write. `writes` is
`{leaf: letter}`: the leaf's marker letter, `""` for none (a value with no marker, an expression, a removal), or `"=q"`
for leaf `q`'s letter (`SET r.p = r.q`, which copies `q`'s stored JSON with `CY_QCOPY_T`). An expression's value is
written as 4.8.0 writes it.

**Layout dependency.** The readers find the slots in
`Graph.KG.Cypher.TypedProps.RowLayout(table)`: the class that projects the table, its compiled `Default` storage, the
`graphid`, `s`, `key` and `val` properties by name. The answer is
`$LB(data global, graph slot, s slot, key slot, val slot)`, kept for the process under
`^||IVG.TypedRead("L", $Namespace, table)`. The key holds the namespace, because a process-private global is shared by
every namespace a process visits, and the table as the deploy's schema rewrite spells it (`RAG.rdf_props` in a RAG
namespace), because each IVG Schema's table is stored in its own order: a table an older release made, with
`graph_id` added later, stores it last. A table that is not one `$LB` node per row holding those four properties is
read with SQL (`SELECT graph_id, s, "key", val ... WHERE %ID = ?`). A table rebuilt with another storage inside a
process that has already read it keeps the old slots until that process ends. `TypedPropWrite.SetValT` finds the
row's natural key the same way.

**Old names.** `CY_SORT_KEY` and the other existing functions keep their 4.8.0 bodies (FR-026), with the exceptions
`tests/unit/test_266_old_names_unchanged.py` lists in `CHANGED_IN_PLACE`, each with its reason (spec 31486f20: an
older IVG on an upgraded namespace is unsupported). `CY_TYPED` is one: its `$DOUBLE` type test reads text up to 400
characters, as `CY_TYPED_ID`, `CY_TYPED_T`, `CY_TYPED_AT` and the native `PushOut` do, because a `$DOUBLE` such as
`1e300` spells about 310 digits. A 4.8.0 redeploy leaves the `_ID` and `_T` functions in place.

## Every reader has a twin or an exemption

Each function and method in inventory 1c that reads a stored value gets a typed twin, or an exemption with the reason.
A static test (T012b) translates the TCK and the T010 matrix for a typed namespace and asserts that no old-name
function in the "twin" column is applied to a stored property or qualifier leaf.

| 4.8.0 reader                                                                | 4.9.0 typed namespace uses                                                                    |
| --------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| `CY_TYPED`                                                                  | `CY_TYPED_ID` over a row, `CY_TYPED_T` where only the columns are at hand                     |
| `CY_PROPS_MAP`                                                              | `CY_PROPS_MAP_T`                                                                              |
| `CY_REL_PROP`, `CY_JSON_TYPE`, `JSON_VALUE` on qualifiers                   | `CY_RPROP_T`; `CY_RPJSON_T` for a list or map element                                         |
| `CY_RETYPE_MAP`                                                             | `CY_RPROPS_MAP_T`                                                                             |
| `CY_VLP_PATHS`, `CY_VLP_CHAIN` (each reads `CY_RETYPE_MAP`)                 | `CY_VLP_PATHS_T`, `CY_VLP_CHAIN_T`                                                            |
| `CY_SORT_KEY`                                                               | `CY_SORT_ID` over a row, `CY_SORT_T` otherwise                                                |
| `CY_JCMP`, `CY_CMP`, `number_spellings` filters                             | `CY_JCMP_T` for both (`Graph.KG.Cypher.TypedCmp.Cmp`, which typed native plans also call)     |
| `CY_VALUE_TYPE`                                                             | `CY_VALUE_TYPE_T`                                                                             |
| `CY_LIST_ELEM`, `CY_JSON_LISTMAP` over a stored value                       | `CY_LIST_ELEM_T`, `CY_JSON_LISTMAP_T` (a stored string that spells a list is no list)         |
| `CY_TOSTRING`, `CY_REL_TOSTRING`, `CY_STR_SIZE`, `CY_ARITH`                 | `_T` twins of each                                                                            |
| `CY_JSON_TYPED`                                                             | exempt: reads elements of JSON text, where JSON carries the kind                              |
| `CY_JSON_NUM`                                                               | exempt: a node number's bytes carry its kind (data-model.md) and strings answer NULL as today |
| `query.py`'s own `CY_TYPED` and filter calls, `get_node(s)`, property scans | the twins above                                                                               |
| `Graph.KG.Cypher.Props.Get`                                                 | `GetT`                                                                                        |

## New ObjectScript methods

`Graph.KG.TypedStore`: `SetProp(g, s, key, kind)`, `GetProp(g, s, key)`, `KillProp(g, s, key)`, `QualKindsJson(g, s, p, o)` (every ekey's leaf letters, for ledger verify), `SetQual(g, s, p, o,
ekey, overrides)`, `GetQual(...)`, `KillQual(...)`, `CheckDeployed()` (raises `<IVG typed classes not deployed>`),
`Stage(...)` / `Flush()` for typed UPDATEs. `Graph.KG.TypedPropWrite`: `Prop_SetT`, `SetValT`.
`Graph.KG.Cypher.TypedProps`: `GetT`, `RowLayout`. `Graph.KG.TypedLedgerApply`: typed twins for `SetProp`, `MergeQuals`,
`PersistQuals`, `OpCreateRel`, `OpQual`. `Graph.KG.TypedLedgerGenesis`: typed `Capture` and `Adopt`;
`Graph.KG.TypedLedger`: `CommitInTxn` and `Enable` (contracts/ledger-format.md, "Genesis and adoption"). Twins live in
new classes, because a 4.8.0 redeploy replaces the bodies
of existing classes and leaves unknown classes and functions in place. Existing names keep 4.8.0's
behaviour (FR-026).

`Graph.KG.Cypher.Exec` and `Graph.KG.Cypher.Gen` are the exception (spec Clarifications 2026-12-09): their value reads
become typed in place, method signatures unchanged, and the static old-names test exempts them. The FR-017 tests that
run the released 4.8.0 wheel's native queries against an upgraded namespace hold the exemption.

## Error

A typed write when `CheckDeployed()` fails raises SQLCODE -400 with the text `ivg_typed_classes_not_deployed: run
initialize_schema()` (Python: `IVGSchemaError`). Inside `initialize_schema()` the classes are redeployed instead. The engine also runs `CheckDeployed()` when it
connects to a typed namespace and raises the same error before any read, so a typed read never reaches a missing
method.
