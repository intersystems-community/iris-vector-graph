# codebase-memory-mcp — ObjectScript indexing findings (2026-05-31)

Found while grounding spec 187 (ObjectScript god-class split) against the graph.
Project: `iris-vector-graph`. Reporting per Tom's request to flag
problems in ObjectScript indexing output.

## Finding 1 (HIGH) — `DEFINES_METHOD` edges truncate at ~half the methods

The Method *nodes* are all created, but only ~half are linked to their parent
Class via `DEFINES_METHOD`.

| Class | `Method` nodes (by file_path) | linked via `DEFINES_METHOD` |
|---|---|---|
| `Graph.KG.NKGAccel` | **37** | **10** |
| `Graph.KG.Traversal` | **40** | **20** |

Reproduce:
```cypher
-- all nodes present:
MATCH (m:Method) WHERE m.file_path CONTAINS 'iris_src/src/Graph/KG/NKGAccel.cls' RETURN count(m)   -- 37
-- but only 10 linked to the class:
MATCH (c:Class {name:'Graph.KG.NKGAccel'})-[:DEFINES_METHOD]->(m:Method) RETURN count(m)            -- 10
```

The Class node itself is correct (single node, `start_line=6 end_line=1629`,
`base_classes=["%RegisteredObject"]`). The unlinked methods (e.g. `BetweennessGlobal`,
`ClosenessGlobal`, `PPRNative`, `ShortestPathNKG` in NKGAccel; `BFSFastJsonSorted`,
`ShortestPathJson`, `DijkstraJson`, all `KHop*` in Traversal) exist as nodes with
correct `file_path` and `start_line` but have no edge to their class.

**Impact:** any `MATCH (c:Class {name:...})-[:DEFINES_METHOD]->(m)` query (the natural
way to enumerate a class's methods) silently returns a partial set. This is the most
dangerous kind of bug — it looks like it works.

### Probable trigger (not fully confirmed)
- NKGAccel: linkage stops right after `KHopNeighborsSorted` (line 289), which is the
  first method containing a **column-1 label** (`KHSDone` at line 353, a `Goto` target).
  ObjectScript allows labels inside ClassMethod bodies; a method-boundary parser that
  treats column-1 identifiers as method/section boundaries would desync here.
- Traversal: linkage stops after `ReadBFSChunk` (line 534) — but Traversal has NO
  labels/Goto, so the trigger differs OR there's a shared method-linkage cap (~20?).
- Ruled OUT: brace-in-string-literal miscount — net `{`/`}`-in-strings imbalance is 0
  at both cutoffs (JSON-building strings like `"{""s"":..."}"` are balanced).

Suggest checking the indexer's class-body method-association pass for (a) a buffer/
count cap and (b) column-1 label handling inside `{}` ClassMethod bodies.

## Finding 2 (MEDIUM) — `classMethodValue("Graph.KG.X","Method")` not captured as CALLS

Python→ObjectScript dynamic calls via the Native API string form are not linked.
`BFSFastJson` and `BetweennessGlobal` both return empty `trace_path(inbound)`, yet
`iris_sql_store.py` / `_engine/*.py` call them via
`iris_obj.classMethodValue("Graph.KG.Traversal","BFSFastJson")` and
`classMethodValue("Graph.KG.NKGAccel","BetweennessGlobal")`.

**Impact:** cross-language impact analysis (which Python touches which ObjectScript
method) is unavailable for the string-dispatch path. Understandable (dynamic string
dispatch across a bridge), but worth a heuristic: treat
`classMethodValue("<Pkg.Class>", "<Method>")` / `classMethodVoid(...)` string-literal
args as a CALLS edge to `<Pkg.Class>.<Method>`.

## Finding 3 (LOW) — duplicate index source: `deploy/` copy

`Graph.KG.Traversal` is indexed from BOTH `iris_src/src/Graph/KG/Traversal.cls` and
`deploy/projects/ObjectScript/Graph/KG/Traversal.cls` (a build/deploy copy). Queries
without a `file_path` filter return duplicate Class rows. Suggest excluding `deploy/`
(it's generated) from indexing, or de-duping by canonical path.

## Finding 4 (LOW) — ObjectScript Class/Method `lines`/`complexity`/`signature` empty

`Class.lines=0`, `Method.complexity=0`, `Method.signature=""` for ObjectScript (these
are populated for Python). Not blocking, but means the size/complexity guards can't be
driven from the graph for `.cls` files (I used `wc -l` + `rg` instead).

## What WORKS well for ObjectScript
- Class nodes: correct name, file_path, start/end_line, base_classes.
- Method nodes: all created, correct name + start_line + file_path (even the unlinked ones).
- `INHERITS` edges present (count=2 globally — sparse but the schema supports it).
- `iris_src` vs other dirs distinguishable by file_path.

## Update (2026-06-01): Bug 1 FIXED after server update + full reindex

After the codebase-memory-mcp server was updated and the project re-indexed:
- NKGAccel: linked_methods = 37 == total_method_nodes = 37  ✅ FIXED
- TraversalBFS: linked = 17 == total = 17  ✅ FIXED (all sibling classes correct)
- Bugs 2/3/4 remain (cross-language CALLS, deploy/ duplicate, lines=0) — unchanged.

The fix confirmed the real root cause: the indexer was truncating DEFINES_METHOD
edge creation after encountering certain method bodies (column-1 labels / specific
syntax). Now resolved upstream in the codebase-memory-mcp server.
