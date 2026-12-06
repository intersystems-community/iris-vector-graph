# Cross-Artifact Analysis: 184-smooth-bulk-load (auto-accepted 2026-05-31)

## FR ↔ Plan coverage

| FR | Plan | Status |
|----|------|--------|
| FR-001 bulk_load_session disable-once/rebuild-once/sync-once | AD-1, Phase 2 | ✓ |
| FR-002 no per-batch churn; use EdgeScan path | AD-3, Phase 2 | ✓ |
| FR-003 EPIPE reconnect+retry+backoff | AD-2, Phase 1+3 | ✓ |
| FR-004 clear error w/ committed count on exhausted retries | AD-2 (raise after max), stats | ✓ |
| FR-005 idempotent re-load | server-side SQLCODE=-119 skip (existing) | ✓ |
| FR-006 stats dict | AD-5, Phase 2 | ✓ |
| FR-007 load_drkg uses session | Phase 4 | ✓ |
| FR-008 bulk_create_edges unchanged + guidance | AD-4, Phase 3 | ✓ |
| FR-009 docs | Phase 6 | ✓ |

## SC ↔ Plan coverage
- SC-001 (≤8 min DRKG) → Phase 5 real run. NOTE: depends on BuildNKG=180s +
  BuildKG=46s being fixed costs; raw ingest must be ≤ ~4 min for 5.87M. At the
  smoke-test server-side rate this is plausible but UNVERIFIED — Phase 5 must
  measure and, if ingest alone exceeds budget, SC-001's 8-min target may need
  revision (documented honestly, not gamed).
- SC-002 (decay ratio ≥0.5) → Phase 5 throughput-guard test. ✓
- SC-003 (connection-drop recovery) → Phase 5 simulated-EPIPE test. ✓
- SC-004/005/006 → Phases 4/5/6. ✓

## Findings
1. **No contradictions** between spec and plan.
2. **Risk flag (honest)**: SC-001's 8-minute budget is an *estimate*, not yet
   measured. `BuildNKG`=180s + `BuildKG`=46s = 226s fixed (~3.8 min) leaves
   ~4 min for 5.87M-edge ingest = needs ~24K edges/s sustained server-side.
   The 100K-edge smoke test hit ~7.5K/s on `bulk_create_edges` (slow path); the
   server-side `EdgeScan` path is faster but its sustained rate at 5.87M is
   UNMEASURED. **Action**: Phase 5 measures real ingest rate FIRST; if 8 min is
   not achievable, revise SC-001 to the measured number rather than ship a
   target we miss. The *relative* wins (no decay, resilience) are guaranteed;
   the *absolute* 8-min is the open variable.
3. **Coverage gap closed**: FR-005 idempotency relies on the existing
   `SQLCODE=-119` skip in EdgeScan — verified present in the code map. Good.
4. **Scope discipline**: findings 5 (MAXSTRING) and 6 (triangle CPU) correctly
   deferred (spec "Out of scope") — this spec is loading only.

## Verdict
**PASS** with one honest caveat: treat SC-001's 8-min as a target to *measure
against*, not a guarantee. Measure ingest rate in Phase 5 before committing the
number to docs. Everything else is consistent and low-risk. Ready for /tasks.
