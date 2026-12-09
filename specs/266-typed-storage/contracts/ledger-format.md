# Contract: ledger format (spec 266, extends spec 213, 263, 265)

## Wire op

4.9.0 client:

```json
{ "op": "set_prop", "entity_id": "n1", "attr": "age", "value": "30", "type": "integer" }
```

`type` is one of `string`, `integer`, `float`, `boolean`, `list`, `map`, `null`. `value` is the canonical text:
`str(int)`, `repr(float)` (`nan`, `inf`, `-inf` as is), `true` / `false`, `canonical_dumps` of a list or map, a
string as itself. An op that carries several values (`create_node` and `upsert_node` `props`, `create_rel`,
`upsert_rel` and `replace_quals` `quals`) sends `types`, a map from each key to its kind. A `None` in such a map is
no entry; `set_property` and `set_qualifier` with `None` send `"value": ""` and `"type": "null"`, which removes the
value when there is one and is a no-op otherwise. An op without `type` (an older client) is stored unmarked and recorded untyped. The changeset
fingerprint omits `type` only for a string that 4.8.0 already reads as a string (the data-model.md rule); a string
that spells another kind (`"true"`, `"[1]"`, `"\u0000"`) keeps `"type": "string"` in the fingerprint, so it never
shares one with a 4.8.0 op that meant the other kind.

## Record

The `$LB` record and its `"S"` / `"N"` encodings are unchanged. A typed record appends to `flags`, after any existing
flag and in this order: `pt=<kind of the prior value>`, `nt=<kind of the new value>`, `rv=2`. A record without these
flags is version 1, with 4.8.0's canonical bytes.

```json
{
  "attr": "age",
  "entity_id": "n1",
  "entity_kind": "node",
  "flags": ["pt=string", "nt=integer", "rv=2"],
  "graph": null,
  "new": "30",
  "op": "set_prop",
  "ordinal": 1,
  "prior": "30",
  "seq": 7
}
```

The canonical text is compact JSON with sorted keys and no spaces (shown pretty here). The record digest is
computed over it, as today. The state root hashes text only (rule L2).

## Genesis and adoption

`ledger.enable()` on a typed namespace goes to `Graph.KG.TypedLedger.Enable`, whose genesis
(`Graph.KG.TypedLedgerGenesis.Capture`) records each property and qualifier leaf with the kind and canonical text
data-model.md gives its stored value and marker, flags `genesis,pt=null,nt=<kind>,rv=2`. Its scans are the statements
verify() sends, the relationship one with each row's `ekey`. An adoption goes to `Graph.KG.TypedLedger.CommitAdoption`:
each adopted value's kind and text are the store's, read with its marker, and the prior's kind is the one its typed
record gave it (the item's `prior_type`), else the kind 4.8.0 reads from its text. A record that holds no value is
4.8.0's. On an untyped namespace both are `Graph.KG.Ledger`'s and `Graph.KG.LedgerGenesis`'s, unchanged.

verify() compares a typed float record with the stored value by value (a `$DOUBLE` reads `0.5` on driver 5.4.0 and
`.5` on 5.4.1) and a typed string NUL with SQL's `''` (IRIS's `$Char(0)`). 4.8.0's verify compares texts, so it cannot
compare a relationship float NaN or infinity (stored `"NAN"`, recorded `nan`), a NUL string, or a genesis of a node
`$DOUBLE` read by driver 5.4.1 or later; a typed commit of the first two diverges for it the same way.

## No-op skip

A set is a no-op only when kind and value are equal (numbers compared by value, so `1` and `1.0` are equal values
but different kinds: not a no-op).

## Export (spec 263)

Version 3 is written only when the exported state holds a typed value: a typed value is
`{"type": "<kind>", "value": "<text>"}`, an untyped one a plain string. A state reached only by version 1 records is
exported as version 1 or 2, byte for byte as 4.8.0 writes it. Importers of version 1 and 2 are unchanged; version 3
also allows `{"unreadable": true}`. `import_graph_ndjson` reads version 3: each typed value is written as the value of
its kind (`{"type": "integer", "value": "30"}` as `30`), a plain string as itself. A version 3 file that marks an item
unreadable, or holds a value that is neither, is refused before anything is written, naming the line.

## Tombstones (spec 256)

A tombstoned record drops `pt=` and `nt=`; its digest is the kept digest.
