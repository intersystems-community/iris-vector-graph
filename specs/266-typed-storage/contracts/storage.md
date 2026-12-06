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
| `CY_TYPED_T`      | `val, graph_id, s, key`                                                                   | `CY_TYPED`'s marked text, with the marker's kind when one exists |
| `CY_PROPS_MAP_T`  | as `CY_PROPS_MAP`                                                                         | the property map with each value's kind                          |
| `CY_RPROP_T`      | `qualifiers, graph_id, s, p, o_id, ekey, leaf`                                            | one relationship leaf, marked as `CY_TYPED` marks                |
| `CY_RPROPS_MAP_T` | `qualifiers, graph_id, s, p, o_id, ekey`                                                  | the relationship's properties with kinds                         |
| `CY_SORT_T`       | `val, kind`                                                                               | a sort key that orders by openCypher's kind order, then value    |
| `CY_JCMP_T`       | as `CY_JCMP`; each stored operand is the marked text `CY_TYPED_T` or `CY_RPROP_T` answers | typed comparison                                                 |
| `CY_QSET_T`       | `qualifiers, leaf, text, kind`                                                            | qualifiers JSON with the leaf set natively                       |

The marked-text encoding is `prop_values.py` clause 1's (`$Char(1)` + letter + text); "S" now also marks a string
that a marker says is a string. The translator calls a typed twin only behind the read guard of data-model.md ("The read guard"), which is
generated from the marker table there, and the old function otherwise.

## Every reader has a twin or an exemption

Each function and method in inventory 1c that reads a stored value gets a typed twin, or an exemption with the reason.
A static test (T012b) translates the TCK and the T010 matrix for a typed namespace and asserts that no old-name
function in the "twin" column is applied to a stored property or qualifier leaf.

| 4.8.0 reader                                                                | 4.9.0 typed namespace uses                                                                    |
| --------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| `CY_TYPED`                                                                  | `CY_TYPED_T`                                                                                  |
| `CY_PROPS_MAP`                                                              | `CY_PROPS_MAP_T`                                                                              |
| `CY_REL_PROP`, `CY_JSON_TYPE`, `IVGJSONVALUE` on qualifiers                 | `CY_RPROP_T`                                                                                  |
| `CY_RETYPE_MAP`                                                             | `CY_RPROPS_MAP_T`                                                                             |
| `CY_SORT_KEY`                                                               | `CY_SORT_T`                                                                                   |
| `CY_JCMP`, `CY_CMP`, `number_spellings` filters                             | `CY_JCMP_T`, `CY_CMP_T`                                                                       |
| `CY_VALUE_TYPE`                                                             | `CY_VALUE_TYPE_T`                                                                             |
| `CY_LIST_ELEM`, `CY_JSON_LISTMAP` over a stored value                       | `CY_LIST_ELEM_T`, `CY_JSON_LISTMAP_T` (a stored string that spells a list is no list)         |
| `CY_TOSTRING`, `CY_REL_TOSTRING`, `CY_STR_SIZE`, `CY_ARITH`                 | `_T` twins of each                                                                            |
| `CY_JSON_TYPED`                                                             | exempt: reads elements of JSON text, where JSON carries the kind                              |
| `CY_JSON_NUM`                                                               | exempt: a node number's bytes carry its kind (data-model.md) and strings answer NULL as today |
| `query.py`'s own `CY_TYPED` and filter calls, `get_node(s)`, property scans | the twins above                                                                               |
| `Graph.KG.Cypher.Props.Get`                                                 | `GetT`                                                                                        |

## New ObjectScript methods

`Graph.KG.TypedStore`: `SetProp(g, s, key, kind)`, `GetProp(g, s, key)`, `KillProp(g, s, key)`, `SetQual(g, s, p, o,
ekey, overrides)`, `GetQual(...)`, `KillQual(...)`, `CheckDeployed()` (raises `<IVG typed classes not deployed>`),
`Stage(...)` / `Flush()` for typed UPDATEs. `Graph.KG.TypedPropWrite`: `Prop_SetT`, `SetValT`.
`Graph.KG.Cypher.TypedProps`: `GetT`. `Graph.KG.TypedLedgerApply`: typed twins for `SetProp`, `MergeQuals`,
`PersistQuals`, `OpCreateRel`, `OpQual`. Twins live in new classes, because a 4.8.0 redeploy replaces the bodies
of existing classes and leaves unknown classes and functions in place. Existing names keep 4.8.0's
behaviour (FR-026).

## Error

A typed write when `CheckDeployed()` fails raises SQLCODE -400 with the text `ivg_typed_classes_not_deployed: run
initialize_schema()` (Python: `IVGSchemaError`). Inside `initialize_schema()` the classes are redeployed instead. The engine also runs `CheckDeployed()` when it
connects to a typed namespace and raises the same error before any read, so a typed read never reaches a missing
method.
