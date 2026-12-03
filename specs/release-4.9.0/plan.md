# Queue for the release after 4.8.0

Work to start as soon as 4.8.0 is published. The version number is not decided: item 1 adds a keyword argument, so
it may make the next release 4.9.0 rather than 4.8.1.

## 1. SHACL class hierarchy per graph (first)

Tom, 2026-12-03: 4.8.0 reads the `rdfs:subClassOf` hierarchy from every graph; "queue work for per-graph immediately
after release".

- **Now (4.8.0):** `validate_shacl(node_ids=...)` and the ledger's shape gate read the `rdfs:subClassOf` edges of every
  graph (`read_class_hierarchy` in `iris_vector_graph/_engine/_rdf_utils.py`). An edge in graph A changes how graph
  B is checked, and the 10,000-edge limit counts all graphs together (`docs/KNOWN_ISSUES.md`, "The SHACL class
  hierarchy is read from every graph").
- **Wanted:** the caller names the graphs the hierarchy comes from: a `hierarchy_graphs=[...]` argument on
  `validate_shacl` and on shape registration (so the gate records it with the shape set). Default stays every graph,
  so no existing check changes. The limit counts only the named graphs.
- **Tests first:** an ontology in its own graph applies to a named data graph; an edge in an unnamed graph no longer
  changes the check (both directions: a node that becomes a target, `sh:class` accepting a subclass); the default
  answers as 4.8.0 does; the limit counts only the named graphs; the shape set's digest changes when the hierarchy
  graphs change; a direction-symmetric case per existing path (`validate_shacl` whole graph, with `node_ids`, gate).
- **Docs:** USER_GUIDE "Subclasses", SEMANTIC_LAYER, KNOWN_ISSUES entry removed or narrowed, CHANGELOG.

## 2. ObjectScript line coverage (§2b), in the background

Tom, 2026-12-03: run it after the 4.8.0 release, in the background on the Studio, and fix forward. It has not run
for 4.7.2 or 4.8.0; most of 4.8.0's ObjectScript is `Graph.KG.Ledger` and the chain and seal classes.

- Set `bbsiz` on the test container (needs a restart: only when no other run uses it), run the e2e suite under the
  line monitor at low priority, report per class against the committed baseline, and ratchet it if the run beats it.
- Never blocks a merge or a release.
