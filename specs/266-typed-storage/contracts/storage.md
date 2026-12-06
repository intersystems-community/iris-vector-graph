# Contract: storage (spec 266)

## Tables

`Graph_KG.rdf_props` and `Graph_KG.rdf_edges` keep their columns, storage and indexes. A plain SQL `SELECT *`
answers the same columns and bytes as 4.8.0. 4.8.0's `Graph.KG.PropWrite.Layout` accepts both tables.

## Triggers

| Table       | Trigger               | Event        | Order          | Body                                                             |
| ----------- | --------------------- | ------------ | -------------- | ---------------------------------------------------------------- |
| `rdf_props` | `ivg_typed_props_upd` | AFTER UPDATE | row and object | kill `^IVG.PropType({graph_id*O},{s*O},{key*O})`                 |
| `rdf_props` | `ivg_typed_props_del` | AFTER DELETE | row and object | the same                                                         |
| `rdf_edges` | `ivg_typed_edges_upd` | AFTER UPDATE | row and object | kill `^IVG.QualType({graph_id*O},{s*O},{p*O},{o_id*O},{ekey*O})` |
| `rdf_edges` | `ivg_typed_edges_del` | AFTER DELETE | row and object | the same                                                         |

The bodies call `Graph.KG.TypedStore` class methods. Item 11's `BEFORE INSERT/UPDATE` trigger on `rdf_edges` is
unaffected. `initialize_schema()` creates the triggers idempotently; a 4.8.0 `initialize_schema()` leaves them.

## New SQL functions (schema `Graph_KG`, created by 4.9.0 only)

| Name              | Arguments                                      | Answers                                                          |
| ----------------- | ---------------------------------------------- | ---------------------------------------------------------------- |
| `CY_TYPED_T`      | `val, graph_id, s, key`                        | `CY_TYPED`'s marked text, with the marker's kind when one exists |
| `CY_PROPS_MAP_T`  | as `CY_PROPS_MAP`                              | the property map with each value's kind                          |
| `CY_RPROP_T`      | `qualifiers, graph_id, s, p, o_id, ekey, leaf` | one relationship leaf, marked as `CY_TYPED` marks                |
| `CY_RPROPS_MAP_T` | `qualifiers, graph_id, s, p, o_id, ekey`       | the relationship's properties with kinds                         |
| `CY_SORT_T`       | `val, kind`                                    | a sort key that orders by openCypher's kind order, then value    |
| `CY_JCMP_T`       | as `CY_JCMP`, kinds from the marker            | typed comparison                                                 |
| `CY_QSET_T`       | `qualifiers, leaf, text, kind`                 | qualifiers JSON with the leaf set natively                       |

The marked-text encoding is `prop_values.py` clause 1's (`$Char(1)` + letter + text); "S" now also marks a string
that a marker says is a string. The translator calls `CY_TYPED_T` only behind an ambiguity guard (text `true`,
`false`, `$Char(0)`, starting `[` or `{`; for relationship leaves also number-like JSON strings), and `CY_TYPED`
otherwise.

## New ObjectScript methods

`Graph.KG.TypedStore`: `SetProp(g, s, key, kind)`, `GetProp(g, s, key)`, `KillProp(g, s, key)`, `SetQual(g, s, p, o,
ekey, overrides)`, `GetQual(...)`, `KillQual(...)`, `CheckDeployed()` (raises `<IVG typed classes not deployed>`),
`Stage(...)` / `Flush()` for typed UPDATEs. `Graph.KG.PropWrite`: `Prop_SetT`, `SetValT`. `Graph.KG.Cypher.Props`:
`GetT`. `Graph.KG.LedgerApply`: typed twins for `SetProp`, `MergeQuals`, `PersistQuals`. Existing names keep 4.8.0's
behaviour (FR-026).

## Error

A typed write when `CheckDeployed()` fails raises SQLCODE -400 with the text `ivg_typed_classes_not_deployed: run
initialize_schema()` (Python: `IVGSchemaError`). Inside `initialize_schema()` the classes are redeployed instead.
