# Contract: Python API (spec 266)

No existing signature changes. Values passed to every writer keep their Python type (`int`, `float`, `bool`, `str`,
`list`, `dict`, `None`); every reader answers the same type.

## `engine.status()`

`status()` answers an `EngineStatus`; the new part is its attribute `typed_storage` (and `"typed_storage"` in
`STATUS_PARTS`):

```python
status.typed_storage == {
    "on": True,                 # ^IVG.Typed("on")
    "classes_typed": True,      # deployed classes match 4.9.0's fingerprint
    "markers": {"": 12, "trips": 3},   # per graph ("" = default): node markers + relationship leaf markers
}
```

A namespace without 4.9.0's classes answers `{"on": False, "classes_typed": False, "markers": {}}`. A probe that
fails answers `None`, adds `"typed_storage"` to `status.unknown` and the error to `status.errors`; it is never
reported as off. `report()` has a line `Typed storage:   on · N markers`, `off (initialize_schema() turns it on)` or
`unknown`; with other classes deployed it adds that typed writes refuse until `initialize_schema()`.

## `engine.retype_legacy_booleans(properties, *, graph=None, dry_run=True)`

Retypes the pre-4.1.0 boolean spellings `'1'`, `'0'`, `'True'`, `'False'` of the named property keys as booleans
(FR-012). Writes the boolean's own spelling (`true` / `false`) and kills any marker. Returns
`{"would_change" | "changed": {"<key>": n, ...}, "graph": graph}`. `dry_run=True` is the default and is proven
read-only by a before/after snapshot. The docstring says it writes when `dry_run=False`.

## `engine.prune_type_markers(graph=None, *, dry_run=True)`

The repair for `verify_graph()`'s `marker_contradicts_value` and `marker_without_row` in one graph (FR-016). Kills
those markers and keeps every other one; a killed marker's value reads by its bytes, as 4.8.0 read it. Returns
`{"would_prune" | "pruned": {"marker_contradicts_value": n, "marker_without_row": n}, "graph": graph}`. `dry_run=True`
is the default; the docstring says it writes when `dry_run=False`.

## `engine.initialize_schema()`

Adds the typed-storage step (triggers, `^IVG.Typed`, fingerprint), reported in the setup status's `typed_storage`
dict under `"step"`: a run answers `{"on": True, "triggers": {...}, "step": "installed" | "present"}` (`"present"`:
typed storage was already on for these classes with every trigger declared) or
`{"on": False, "step": "not installed", ...}` with the reason; a dry run answers
`{"on": <now>, "step": "would install" | "present"}`. Writes no marker for existing values.

## `engine.verify()` / `verify_graph()`

New drift kinds `marker_contradicts_value`, `marker_without_row`, `classes_not_typed`, each with the repair named in
[data-model.md](../data-model.md). The first two are reported per graph with `store` `^IVG.PropType` (node markers)
or `^IVG.QualType` (relationship leaf markers), a count, and a detail naming
`engine.prune_type_markers(graph, dry_run=False)`; `classes_not_typed` has `store` `^IVG.Typed` and a detail naming
`initialize_schema()`. `checked` lists `^IVG.PropType` and `^IVG.QualType`.

## `Changeset`

`set_property(entity, attr, value)`, `create_node(..., properties=)`, `upsert_node(...)` and the qualifier operations
accept typed values and record them typed. `RevisionRecord.new` and `.prior` stay text; new attributes `new_kind`
and `prior_kind` (`None` for a version 1 record).

## Exports and snapshots

NDJSON export writes a value whose kind differs from its 4.8.0 reading as `{"$ivg_type": "<kind>", "value": <json>}`;
every other value as today, so an export of 4.8.0-era data is byte-identical to 4.8.0's. A map value whose keys are
exactly `$ivg_type` and `value` is always wrapped (`{"$ivg_type": "map", "value": {...}}`), so a user's map is never
read as a wrapper. JSON has no NaN, so a value holding one is always wrapped: a NaN or an infinity is `"NaN"`,
`"Infinity"` or `"-Infinity"` inside a wrapper, and a list or map holding one is its JSON text as a string
(`{"$ivg_type": "list", "value": "[1.0, NaN]"}`), so every line is JSON (data-model.md, "The NDJSON wire form"). Import
reads both forms in `{"kind": ...}` lines; a plain relationship string is read as 4.8.0 reads an unmarked leaf
(`"1"` is the integer 1), so a 4.8.0 file reads after the import as it did where it came from. The ledger's
reconstruction form (`{"type": ...}` lines) is not unwrapped. A snapshot archive adds the marker globals
(`^IVG.PropType`, `^IVG.QualType`, `^IVG.EdgePropType`) and writes each `rdf_props` value as the kind it
is stored as (`CY_TYPED`), whichever driver read it; a 4.8.0 archive restores with no markers.
