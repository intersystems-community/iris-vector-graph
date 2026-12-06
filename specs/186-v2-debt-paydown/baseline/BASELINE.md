Baseline recorded 2026-05-31

## Full tests/unit run (hits IRIS via ivg-iris container)
- 64 failed, 1631 passed, 13 skipped, 5 errors (256s)
- Pre-existing failures NOT caused by spec 186:
  - test_temporal_edges.py (temporal bucket/purge) — pre-existing
  - test_unified_edge_store.py (temporal edge visibility) — pre-existing
  - test_bfs_arno.py (5 errors) — Arno rust callout unavailable on Community Edition
- These are the environment baseline. Spec 186 must not INCREASE this count.

## Fast pure-Python safety net (no IRIS) — Phase B regression guard
- 343 passed in 0.27s
- Files: test_cypher_translator, test_cypher_parser, test_cypher_functions,
  test_cypher_procedures, test_translator_coverage, test_subquery_call,
  test_named_paths, test_centrality_translator, test_communities_translator,
  test_cypher_vector_search, test_retrieve_and_vector_distance,
  test_cypher_posos_bugs, cypher/, aql_*, sql_splitter

## Parity e2e gate (the real A1 "golden" gate — validates vs networkx, not snapshots)
Command: pytest tests/e2e/test_centrality_e2e.py tests/e2e/test_communities_e2e.py -m "not perf"
Baseline 2026-05-31: 3 failed, 32 passed, 1 skipped

Pre-existing failures (NOT caused by spec 186 — closeness routing WIP from prior session):
  - TestClosenessCentrality::test_closeness_classical_zeros_on_disconnected
  - TestClosenessCentrality::test_closeness_matches_networkx_harmonic (Pearson 0.771 < 0.85)
  - TestNetworkxParityMasterGate::test_all_four_centralities_match_networkx (closeness 0.646)

GATE RULE for Phase D: this exact set (3 closeness fails) must not grow.
Degree/betweenness/eigenvector parity + all communities (leiden/triangle/scc/kcore) PASS and must stay green.
