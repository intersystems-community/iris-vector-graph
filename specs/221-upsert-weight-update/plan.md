# Plan — Spec 221: upsert=True Updates Weight

## Stack
- ObjectScript: `TemporalIndex.cls` line 54 — one-char change `"skip"` → `"update"`
- No Python changes needed (upsert passes through correctly)
- Bucket aggregate caveat: document, don't fix (aggregate correction is a separate spec)

## Phases
### Phase 1 — Unit test (no container: verify ObjectScript change via embedded)
### Phase 2 — Fix + E2E integration test (live container gate)
### Phase 3 — Docs

## E2E gate
Phase 2 integration test gates Phase 3.
