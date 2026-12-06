# Cross-Artifact Analysis: 185-incremental-nkg (auto-accepted 2026-05-31)

## FR coverage + feasibility
| FR | Mechanism | De-risked? |
|----|-----------|-----------|
| FR-001 pre-init ^NKG skeleton | set ^NKG($meta,nodeCount)=0 + InitStructuralLabels before ingest | ✅ EMPIRICALLY VERIFIED (3-node parity) |
| FR-002 skip redundant BuildKG+BuildNKG on exit | WriteAdjacency writes both ^KG+^NKG inline | ✅ verified for ^NKG; ^KG always written inline |
| FR-003 defer Build2HopExactStats | KHop2CountExact has live fallback (code-confirmed) | ✅ |
| FR-004 ^NKG parity | identical counts/degree/adjacency vs batch | ✅ proven on 3-node; tasks scale-test |
| FR-005 sync() unchanged for old paths | incremental is session-scoped | ✅ |
| FR-006 drift check | ^NKG edge count vs rdf_edges | straightforward |
| FR-007 idempotent inline write | existing If '$Data guard | ✅ already present |
| FR-008 throughput ≥65% | inline = 2 interns + 4 sets + HLL/edge | measured in tasks |

## Findings
1. **Biggest risk RETIRED upfront**: the "does inline ^NKG == batch" question —
   the whole spec's premise — was verified empirically before writing tasks
   (3-node: 3 nodes / 2 sources identical both ways). This is no longer a
   research spec; it's an implementation.
2. **Scope is smaller than 'big refactor'**: WriteAdjacency already does the work.
   The change is (a) init skeleton before load, (b) skip redundant rebuild on
   exit, (c) move Build2HopExactStats out of the sync path. No new traversal code.
3. **Honest SC-001 caveat**: target session-exit < 60s. The only remaining
   per-edge cost is the inline ^NKG write (folded into ingest, FR-008), plus a
   cheap Build2HopStats (2.9s) + drift check. The 213s+187s batch rebuilds vanish.
   Real number measured in tasks (T-measure) — do not pre-commit the 60s if
   unverified at 5.87M scale.
4. **Parity at SCALE is the one thing still to prove**: 3-node parity ≠ 5.87M
   parity (interning order, HLL, degree under duplicates). Tasks MUST run the
   full-DRKG parity comparison (FR-004 / SC-002) before claiming done.

## Verdict
**PASS — implementation-ready, premise empirically verified.** One open variable:
scale parity + throughput, both measured in Phase tasks. Risk LOW (composes
existing inline-maintenance machinery; reversible via incremental=False).
