# Data model: typed storage (spec 266)

## Kinds

One set of kinds, spelled two ways: letters in the marker globals (below), names (`null`, `boolean`, `integer`,
`float`, `string`, `list`, `map`) in the ledger's flags and wire, the Python API and the export wrapper.

`null`, `boolean`, `integer`, `float`, `string`, `list`, `map`. One letter each in storage: `Z` null, `B` boolean,
`I` integer, `F` float, `S` string, `L` list, `M` map.

## The 4.8.0 reading of bytes (the default for a value with no marker)

Node value (`rdf_props.val`), as 4.8.0's `RETURN x.p` reads it:

| Stored bytes                                                 | Kind without a marker                                      |
| ------------------------------------------------------------ | ---------------------------------------------------------- |
| an IRIS integer or decimal (`$LISTBUILD` type 4 to 7)        | integer, or float when the text has a fraction or exponent |
| an IRIS `$DOUBLE` (type 8 or 9)                              | float                                                      |
| `true`, `false`                                              | boolean                                                    |
| `$Char(0)`                                                   | string `''`                                                |
| text starting `[` and ending `]` that parses as JSON         | list                                                       |
| text starting `{` and ending `}` that parses as JSON         | map                                                        |
| SQL NULL / no row                                            | null                                                       |
| any other text (including `'1'`, `'0'`, `'True'`, `'False'`) | string                                                     |

Relationship leaf (`rdf_edges.qualifiers`), as 4.8.0 reads it: a JSON number an integer or float as JSON spells it, a
JSON boolean a boolean, a JSON array or object a list or map, a JSON string that spells a number (`0.95`, `1`; not
`.95` or `1e20`) a number, a JSON string whose text is one of the node table's boolean, list, map or `$Char(0)` cases
that kind (KNOWN_ISSUES line 498), any other JSON string a string, `"NAN"`, `"INF"` and `"-INF"` included. Each case is
measured on v4.8.0 (research.md R4, live checks).

## Bytes carry the kind where they can

A writer stores each kind in a form whose bytes already say it, so markers stay rare and the read guard stays narrow:

- a node float a writer stores directly is an IRIS `$DOUBLE` (`1.0`, `3.0`, `-0.0` included), an integer an IRIS
  integer;
- a node float the ledger applies (`Graph.KG.TypedLedgerApply`) is its FloatText, Python's `repr` (`0.5`, `-0.0`,
  `1e+300`, `nan`, `inf`, `-inf`), with the marker `F`: the bytes 4.8.0's own ledger writes, so 4.8.0's `verify()`
  reads the stored text as its record's, on every driver, and 4.8.0 reads the value by its own rule (a string);
- NaN or an infinity a Python writer stores on a node (`prop_values.prop_value`) is its text, `nan`, `inf` or `-inf`
  (a stored `$DOUBLE` NaN fails every read of a list holding it), with the marker `F`, as a ledger-applied float: the
  string `'inf'` has the same bytes and no marker (`typed_writes.node_mark`);
- a node list or map holding NaN or an infinity is its JSON text as Python's `json` writes it (`[1.0, NaN]`), which is
  no JSON, so 4.8.0's readers (`decode_json_list_map`, `CY_JSON_LISTMAP`) read it as the string it spells: it gets
  the marker `L` or `M` (`typed_kinds.node_marker`), and a node reader answers `\x01J` before the text, which
  `decode_typed_text` reads as the list or map holding the float. The string `'[1.0, NaN]'` has the same bytes and
  the marker `S`, since Python's `json` reads that text as a list;
- a node float in an as-of read's scratch rows (`asof_scratch`, spec 265) is stored the same way, its recorded
  FloatText with `vmark` `F`, whoever wrote it: the scratch column hands `CY_TYPED_AT` IRIS's text of a `$DOUBLE`,
  which spells `1e300` as 301 digits and `-0.0` as `0` (measured on driver 5.4.1). An as-of filter then compares the
  text, and the typed comparison is US3's; `ORDER BY` orders number text by its value;
- a relationship float is a JSON number spelled with a point or an exponent (`1.0`, `1e+20`), written by IVG's own
  JSON builder (`CY_QSET_T`), which splices the number's text into the qualifiers: `%Set(key, text, "number")` stores
  `1.0` as `1`, while `%FromJSON` and `%ToJSON` keep a number token byte for byte (research.md R4), so 4.8.0 reads
  the float as a float and it needs no marker;
- NaN and the infinities on relationships are the JSON strings `"NAN"`, `"INF"`, `"-INF"`, which 4.8.0 reads as those
  strings, so each gets the marker `F`.

So a marker is left for a **string** that 4.8.0 would read as another kind, for a ledger-applied node float, for a
node NaN or infinity a Python writer stores, for a node list or map holding one (`L`, `M`), and for a relationship NaN
or infinity:

| Store        | Marker `S` (a string)                                                                                                                                                     | Marker `F` (a float)                                                                                        |
| ------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------- |
| node         | `true`, `false`, `$Char(0)` (the one-character string), text that parses as a JSON list or map, text starting with `$Char(1)`                                             | a float the ledger applies, stored as its FloatText; NaN or an infinity a Python writer stores, as its text |
| relationship | a JSON string whose text is any of the node cases or spells a number (KNOWN_ISSUES: 4.8.0 reads a `create_edge` string `'true'` or `'[1, 2]'` as the boolean or list too) | NaN, infinity and minus infinity, stored `"NAN"`, `"INF"`, `"-INF"`                                         |

## The read guard

A reader consults a marker only for stored text in the table above; for marker `F` on a node, text a FloatText can
be (`nan`, `inf`, `-inf`, or a digit after an optional `-` in text holding `.` or `e`; `typed_kinds.node_float_text`). Node readers (`CY_TYPED_ID`, `CY_SORT_ID`,
`CY_PROPS_MAP_T`, `Graph.KG.Cypher.TypedProps.GetT`) make the test inside their ObjectScript, on the value they have
already read; a relationship reader (`CY_RPROP_T`, `CY_RPJSON_T`, `CY_RPROPS_MAP_T`) looks the row marker up only for a
leaf that is a JSON string. `typed_kinds.rel_guard_sql` is the SQL form of that test. The tests come from
`iris_vector_graph.typed_kinds` (`node_guard`, `rel_guard_sql`); a unit test (T005) asserts that every marked case
passes the guard and that no other case needs it, and holds the readers' ObjectScript to `node_guard`. Every other value
reads by its bytes with no marker lookup.

## Markers

A marker exists only when the value's kind differs from its 4.8.0 reading.

| Global                                      | Value                                                         |
| ------------------------------------------- | ------------------------------------------------------------- |
| `^IVG.PropType(graph_id, s, key)`           | the kind letter                                               |
| `^IVG.QualType(graph_id, s, p, o_id, ekey)` | `$LB(leaf, kind, leaf, kind, ...)` for the leaves that differ |
| `^IVG.EdgePropType(ts, s, p, o, key)`       | the kind letter for a temporal edge attribute that differs    |

Every subscript that can be NULL or `''` (`graph_id` for the default graph, a NULL `ekey`) is stored as `$Char(0)`;
`Graph.KG.TypedStore` maps it, and the trigger bodies only ever call `TypedStore` (never subscript `{col*O}` directly).

Examples: a string `'true'` on a node → `^IVG.PropType($Char(0), "n1", "flag") = "S"`. A Cypher-written relationship
with `w: 1.0` and `s: '0.95'` → qualifiers `{"w":1.0,"s":"0.95"}`, marker `$LB("s","S")`.

`^IVG.EdgePropType` has no trigger to clear it, because `^KG("edgeprop")` is a global, not a table. Its value is
`$LB(kind, text)`, and a reader honours it only while the stored text equals `text`; a 4.8.0 `TemporalIndex` write
that changes the text leaves it unmarked. A 4.8.0 rewrite to identical bytes keeps the 4.9.0 kind (the same
no-statement exception as FR-017, stated in the UPGRADE notes and tested in T059).

## State

`^IVG.Typed("on") = 1` once `initialize_schema()` has installed the triggers. `^IVG.Typed("fingerprint")` = the class
fingerprint 4.9.0 deployed; a typed write compares it with `^IVG.Deploy("fingerprint")`.

## Lifecycle

| Event                                          | Marker                                                                     |
| ---------------------------------------------- | -------------------------------------------------------------------------- |
| 4.9.0 write of a value whose kind differs      | set, same transaction                                                      |
| 4.9.0 write of a value read correctly by bytes | killed (if one was there)                                                  |
| any SQL UPDATE or object save of the row       | killed by the AFTER UPDATE trigger, then set again by a 4.9.0 typed writer |
| row DELETE                                     | killed by the AFTER DELETE trigger                                         |
| `TRUNCATE TABLE`                               | fires no trigger: the truncating path kills the markers of its scope       |
| older-IVG write that runs a statement          | killed by the trigger; value reads by bytes                                |
| older-IVG write that runs no statement         | kept (the stated exception, FR-017)                                        |
| re-key, legacy rescue, graph move              | killed: the row's UPDATE or DELETE fires the trigger; setup prunes orphans |
| snapshot / NDJSON export                       | written as the value's kind                                                |
| restore / import                               | set from the file's kind; a 4.8.0 file has none                            |

A typed UPDATE stages the row's **whole** marker (for a relationship, every leaf's override after this write,
not only the leaf it sets) in `^||IVG.Stage(key)` before the statement. The AFTER UPDATE trigger kills the old key's
marker and then moves a staged marker for the row's new key into place, inside the statement and so inside its
transaction; a failed or rolled-back statement leaves no marker, and the stage is killed at the end of the statement
whatever happens (T008). A typed INSERT sets its marker directly after the insert, in the same transaction, and kills
any marker already at that key. No IVG delete uses `%NOTRIGGER` (a static test pins it). `TRUNCATE TABLE` fires no
`AFTER DELETE` trigger (measured with the four triggers declared, research.md R4), so a marker outlives a truncated row unless the
path kills it. Every IVG path that empties a table or a graph (a `TRUNCATE`, a graph drop, a test reset) kills the
marker globals of its scope in the same step through `Graph.KG.TypedStore.KillGraph` or `KillAll`, which T012c tests
for each, and
`BulkLoader`'s `%NOTRIGGER` insert kills any marker at the keys it inserts. The `val_key` backfill (`UPDATE ... SET
val = val`, route N22) saves and restores the markers of the rows it touches, because its own trigger kills them.

A re-key, the legacy rescue and a graph move change rows by statement, so the update and delete triggers kill the
markers of every row they touch; the moved value reads by its bytes until a typed writer writes it again. Every
`initialize_schema()` run's typed-storage step then calls `Graph.KG.TypedAdmin.PruneOrphans`, which kills every marker
at a key no row holds; it runs there because the tables have this release's shape by then (the re-key runs on tables
that do not yet). Markers are killed rather than moved because these paths rebuild a namespace before 4.9.0's typed
writes have written to it.

## The NDJSON wire form

`export_graph_ndjson` writes every line as JSON, which has no NaN or infinity. One rule covers them: a value that is
or holds a non-finite number is always wrapped, whatever its marker. A float NaN or infinity is
`{"$ivg_type": "float", "value": "NaN"}` (`"Infinity"`, `"-Infinity"`). A list or map holding one, at any depth, is
`{"$ivg_type": "list" | "map", "value": "<text>"}`, where the text is the value's JSON as Python's `json` writes it
(`"[1.0, NaN]"`, `'{"a": [Infinity]}'`), the bytes a node stores it as. Every other wrapper's value is JSON of its
kind, never a string for `list` or `map`, so the string form cannot be mistaken for one. The import reads a `list` or
`map` wrapper holding a string with Python's `json`, which reads `NaN`, `Infinity` and `-Infinity`, and refuses a text
that is not JSON or not of the wrapper's kind. A relationship holds no list or map with NaN in it (`create_edge` refuses
one: qualifiers are IRIS JSON), so the form only arises for nodes; a relationship NaN or infinity is the float wrapper.
The ledger export (contracts/ledger-format.md) writes every typed value as its text already and is unchanged.

## Validation (`verify()`, FR-016)

- `marker_contradicts_value`: a marker kind the bytes cannot hold (`L` over text that is no JSON list, `I` over text
  that is no number, `F` over text that is neither a number nor `nan`, `inf` or `-inf`, the spellings a float's
  non-finite values are stored as). Repair: kill the marker (`engine.prune_type_markers(graph, dry_run=False)`).
- `marker_without_row`: a marker whose row is gone. Repair: kill it (the same call).
- Each of the two is reported once per marker global that holds such markers: `store` is `^IVG.PropType` for node
  markers and `^IVG.QualType` for relationship leaf markers, with that global's count.
- `classes_not_typed`: `^IVG.Typed("fingerprint")` differs from the deployed classes. Repair: `initialize_schema()`.

## Ledger record (spec 213)

Unchanged `$LB` shape. A typed record adds flags `pt=<kind>`, `nt=<kind>`, `rv=2` (kinds spelled `string`, `integer`,
`float`, `boolean`, `list`, `map`, `null`). See [contracts/ledger-format.md](contracts/ledger-format.md).
