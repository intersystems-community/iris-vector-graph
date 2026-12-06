# SDK Ergonomics Rubric (specs 175–181)

Every spec in the ergonomics arc (175–181) treats these eight principles as
acceptance criteria. A workstream is "done" only when its public surface passes
the litmus test for each principle it touches. Derived from a survey of Neo4j
GDS, python-arango, Qdrant, LanceDB, Weaviate, NetworkX, and pgvector.

| # | Principle | Litmus test |
|---|---|---|
| 1 | One verb + type discriminator for index families | Can a user discover all index types via autocomplete on a single method? |
| 2 | Typed exceptions for missing prerequisites | Does every missing-prerequisite path raise a typed exception with a remedy, never silently return []? |
| 3 | Expose decisions, hide execution | Does every public param/return value give the user an actionable choice? Internal class/global names do not. |
| 4 | Zero-config common path | Can a first-time user run create → ingest → query without reading docs? |
| 5 | Consistent verb grammar across families | Can you predict a third method's name/signature from two others? |
| 6 | Noun hierarchy over flat method count | Does each noun-group expose ≤10 methods? |
| 7 | Context objects as proof of readiness | Do stateful prerequisites have a Python type, not just a string name? |
| 8 | Explicit async build state | After build, is there one obvious call to check readiness? |

## IRIS-isms: strength vs plumbing

This arc does NOT hide IRIS. IRIS-native surfaces are advertised strengths and
stay public:

- `IVG.CypherEngine.Execute` — deliberate ObjectScript entry point
- Embedded Python / `EmbeddedConnection` story
- Bolt + Native API + Embedded — pick your surface
- ZPM/IPM install
- `^KG` / `^NKG` in architecture docs and `status(internals=True)`

What this arc removes is *internal plumbing in the wrong place*:

- Internal ObjectScript class names (`Graph.KG.EdgeScan`) in Python examples
- Benchmark side-globals (`^DRKGEmb`) in public docstrings
- Raw SQL fragments (`where=`) leaking table/column names
- Global names as required Python method arguments (`rebuild_nkg`)
- Silent `[]` where a prerequisite was skipped

Litmus: *does this expose a reason to choose IRIS, or how we happened to wire it?*

## Approved breaking-change waiver

Constitution Principle II (Compatibility-First) normally forbids breaking public
API without explicit approval. The owner (sole consumer, all downstream
consumers owner-controlled) granted that approval for this arc: deprecated verbs
may be removed outright rather than carried through a deprecation cycle.
