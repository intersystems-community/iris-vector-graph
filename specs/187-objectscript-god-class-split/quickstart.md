# Quickstart — Gates for the ObjectScript God-Class Split

The verification recipe, fast → slow. Run the inner gate after every class move.

## Prereqs
- Container `iris_vector_graph` (alias `ivg-iris`) running: `scripts/test-container.sh up`
- Deploy current source into the container: `scripts/test-container.sh deploy`

## Gate 1 (inner, seconds) — compile

```bash
# after creating/editing each superclass + facade:
scripts/test-container.sh deploy
scripts/test-container.sh compile Graph.KG.NKGAccel.Loader      # one class
scripts/test-container.sh compile-all                           # whole tree
```
Must end "Load finished successfully." with zero errors. The compiler catches
cross-cluster private-call resolution and SqlProc projection problems — treat any
compile error as a stop-and-fix (the ObjectScript analog of the 343 fast Python tests).

## Gate 2 — method resolution + SQL projection (new test)

```bash
CI=true PYTHONPATH=. python3 -m pytest tests/e2e/test_objectscript_split_resolution.py \
  -q -p no:cacheprovider --no-header
```
Asserts (SC-3) every Python-called method (20 NKGAccel + 22 Traversal names) is
invocable on the facade class, and (SC-5) `SELECT * FROM Graph_KG.DijkstraPath(...)`
executes. These are the "contract" for a refactor with no REST/GraphQL surface.

## Gate 3 (outer) — behavior baseline

```bash
CI=true PYTHONPATH=. python3 -m pytest \
  tests/e2e/test_centrality_e2e.py tests/e2e/test_communities_e2e.py \
  -q -p no:cacheprovider --no-header -m "not perf"
```
Must stay at the spec-186 baseline: **3 failed, 32 passed** (the 3 pre-existing
closeness fails — `test_closeness_classical_zeros_on_disconnected`,
`test_closeness_matches_networkx_harmonic`, `TestNetworkxParityMasterGate`). ANY new
failure = a real regression from the split.

Also exercise the moved Traversal paths:
```bash
CI=true PYTHONPATH=. python3 -m pytest \
  tests/e2e/test_ic13_shortest_path.py tests/e2e/test_cypher_vl_path_bfs.py \
  -q -p no:cacheprovider --no-header -m "not perf"
```
(Note: some of these have pre-existing `^NKG`-not-built data-state failures unrelated to
the split — compare against the same tests on the pre-split commit if in doubt.)

## Gate 4 — size guard flips green

```bash
CI=true PYTHONPATH=. python3 -m pytest tests/regression/test_module_size.py \
  -q -p no:cacheprovider --no-header
```
`test_objectscript_god_classes_split` is currently xfail. After the split, remove the
`@pytest.mark.xfail` and it must pass (every `Graph/KG/**/*.cls` ≤ 800 lines, facades
≤ 100). Update the guard's glob if needed so the new `NKGAccel/` and `Traversal/`
sub-package files are in scope.

## Done when
- compile-all clean, Gate 2/3/4 green, full unit suite ≥ 1,631 pass (no new failures),
  changelog entry added to AGENTS.md `## Recent Changes`.
