<!-- markdownlint-disable MD013 MD060 -->

# Data Model: IVG Temporal Engine Polish (207)

No schema changes. No new SQL tables. No new globals.

## Globals touched

| Global subscript                               | A13 effect                        | A11 effect | A10 effect               | A8.1/A8.2 effect |
| ---------------------------------------------- | --------------------------------- | ---------- | ------------------------ | ---------------- |
| `^KG("tout", ts, s, p, o)`                     | overwritten on mode="update"      | none       | none                     | none             |
| `^KG("tin", ts, o, p, s)`                      | overwritten on mode="update"      | none       | none                     | none             |
| `^KG("edgeprop", ts, s, p, o, key)`            | Kill+rewrite on mode="update"     | none       | none                     | none             |
| `^KG("out", 0, s, p, o)`                       | none                              | none       | Killed for deleted nodes | none             |
| `^KG("in", 0, o, p, s)`                        | none                              | none       | Killed for deleted nodes | none             |
| `^KG("deg", s)`                                | none                              | none       | Killed for deleted nodes | none             |
| `^KG("bucket", bucket, node)`                  | none                              | none       | none                     | used by ms subclass |
| `^KG("tagg", bucket, s, p, metric)`            | none                              | none       | none                     | used by ms subclass |

## SQL tables

No changes for any item in spec 207.

## New public API surface

| Symbol                                           | Item | Type               |
| ------------------------------------------------ | ---- | ------------------ |
| `InsertEdge(..., mode="")` parameter             | A13  | ObjectScript param |
| `create_edge_temporal(..., mode="")` parameter   | A13  | Python param       |
| `DeleteResult(deleted, failed)` namedtuple       | A11  | Python type        |
| `Graph.KG.EdgeScan.BulkDeleteAdjacency(json)`    | A10  | ObjectScript meth  |
| `TemporalIndexMS` promoted to public             | A8.1 | ObjectScript class |
| `GetVelocity(..., nowTs=0)` parameter            | A8.2 | ObjectScript param |
| `FindBursts(..., nowTs=0)` parameter             | A8.2 | ObjectScript param |
