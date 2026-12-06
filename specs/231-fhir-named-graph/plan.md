<!-- markdownlint-disable MD013 -->

# Implementation Plan: FHIR Repository as a Named Graph

**Branch**: `231-fhir-named-graph` | **Spec**: [spec.md](spec.md)

## Technical context

- Python 3.10+ (`.venv` 3.11), ObjectScript on IRIS 2024.1+; test image
  `irishealth:2026.3.0AI.113.0` in `ivg-iris-enterprise`.
- No new runtime dependency. `HS.FHIRServer` is present only in HealthShare/IRIS for
  Health; the FHIR classes are only referenced from `Graph.KG.FHIRGraph` by dynamic SQL
  against `HS_FHIRServer.*` tables, so the class compiles in a plain IRIS namespace and
  refuses at `Register` time there.

## Design

### Where the work runs

All build and sync logic is ObjectScript in `Graph.KG.FHIRGraph`, run inside the FHIR
namespace. It reads `Rsrc`, `RsrcVer`, the search tables and `SearchColumn` with
dynamic SQL (schema names come from the registry), and writes `Graph_KG.nodes`,
`rdf_labels`, `rdf_edges`, `fhir_unresolved` with dynamic SQL and `^KG` through
`Graph.KG.EdgeScan.WriteAdjacency` / `DeleteAdjacency`. Python is a thin caller.

Why ObjectScript: a sync batch must commit the graph change and the watermark in one
transaction, and the Task Manager runs ObjectScript, not a Python process.

### Column map

`LoadColumns(pGraph, .pCols)` reads `SearchColumn` once per call into
`pCols(ResourceType, ParamName) = $lb(table, column, isMulti, definition)`, skipping the
denylist. Each out-edge query is prepared once per `(type, param)` and executed per key
(`WHERE Key = ?`, indexed).

### Resync of one key

```text
ResyncKey(g, key):
  row = Rsrc WHERE Key = key
  if no row or Deleted: DropNode(g, key); return
  EnsureNode(g, key, type)
  want = { (param, target) } from the column map, classifying each reference:
          external -> unresolved external
          target live in Rsrc -> edge
          target deleted in Rsrc -> unresolved deleted
          otherwise -> unresolved missing
  diff want-edges against ^KG("out", gk, key, *, *): delete extras, add missing
  replace fhir_unresolved rows owned by key
  for each fhir_unresolved row targeting key whose source is a node: add edge, drop row
```

`Rebuild` runs `ResyncKey` for every live key and `DropNode` for every node in the
graph that is not live, then sets the watermarks to the maxima read before the scan.
It is the same code path as sync, so SC-002 holds by construction and is tested
anyway.

### Transactions and idempotence

`SyncOnce` processes `Rsrc` IDs in `(wm_rsrc, maxR]` then `RsrcVer` IDs in
`(wm_ver, maxV]`, 200 IDs per batch. Each batch: `TSTART`, resync each distinct key,
`UPDATE fhir_graphs SET wm_* = <last ID>`, `TCOMMIT`. A crash rolls the batch back
and the watermark with it; the next run repeats the batch, and `ResyncKey` converges to
the same state regardless.

### PPR

`RunJson` gains `pGraph As %String = ""` as its sixth argument, derived with
`GraphKey.ForIndex`. The SQL procedure body and every Python caller pass it. A named
graph bypasses Arno `PPRJson` because `^NKG` has no graph dimension.

## Constitution check

- Test-first: every phase lists tests before code (tasks.md).
- Live container: all E2E runs against `ivg-iris-enterprise`, never Community.
- One graph-key derivation (ADR-0003): every subscript goes through
  `Graph.KG.GraphKey`.

## Risks

- **Per-key resync is O(params per type) queries.** Budgeted by SC-006; if missed, the
  rebuild path switches to one scan per column.
- **Task Manager granularity is one minute**, so a 60 s default is the floor.
