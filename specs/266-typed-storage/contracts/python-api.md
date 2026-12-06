# Contract: Python API (spec 266)

No existing signature changes. Values passed to every writer keep their Python type (`int`, `float`, `bool`, `str`,
`list`, `dict`, `None`); every reader answers the same type.

## `engine.status()`

New key `typed_storage`:

```python
{
    "typed_storage": {
        "on": True,                 # ^IVG.Typed("on")
        "classes_typed": True,      # deployed classes match 4.9.0's fingerprint
        "markers": {"": 12, "trips": 3},   # per graph ("" = default), node + relationship markers
    }
}
```

## `engine.retype_legacy_booleans(properties, *, graph=None, dry_run=True)`

Retypes the pre-4.1.0 boolean spellings `'1'`, `'0'`, `'True'`, `'False'` of the named property keys as booleans
(FR-012). Writes the boolean's own spelling (`true` / `false`) and kills any marker. Returns
`{"would_change" | "changed": {"<key>": n, ...}, "graph": graph}`. `dry_run=True` is the default and is proven
read-only by a before/after snapshot. The docstring says it writes when `dry_run=False`.

## `engine.initialize_schema()`

Adds the typed-storage step (triggers, `^IVG.Typed`, fingerprint). The existing `dry_run` option reports it as
`{"typed_storage": "would install" | "installed" | "present"}`. Writes no marker for existing values.

## `engine.verify()` / `verify_graph()`

New drift kinds `marker_contradicts_value`, `marker_without_row`, `classes_not_typed`, each with the repair named in
[data-model.md](../data-model.md).

## `Changeset`

`set_property(entity, attr, value)`, `create_node(..., properties=)`, `upsert_node(...)` and the qualifier operations
accept typed values and record them typed. `RevisionRecord.new` and `.prior` stay text; new attributes `new_kind`
and `prior_kind` (`None` for a version 1 record).

## Exports and snapshots

NDJSON export writes a value whose kind differs from its 4.8.0 reading as `{"$ivg_type": "<kind>", "value": <json>}`;
every other value as today, so an export of 4.8.0-era data is byte-identical to 4.8.0's. A map value whose keys are
exactly `$ivg_type` and `value` is always wrapped (`{"$ivg_type": "map", "value": {...}}`), so a user's map is never
read as a wrapper. Import reads both forms. A
snapshot archive adds the two marker globals; a 4.8.0 archive restores with no markers.
