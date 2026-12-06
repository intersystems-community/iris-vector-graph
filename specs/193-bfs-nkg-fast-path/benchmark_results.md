# Spec 193 Benchmark Results

**Date**: 2026-06-06
**Container**: ivg-iris (IRIS 2026.1 community, ARM64)
**Method**: 20 reps, 5 warmup, p50. Dataset S = 1K nodes/5K edges.

---

## Phase 1: BFSFastJsonDirect vs BFSFastJson

| Hops | Rows   | BFSFastJson p50 | BFSFastJsonDirect p50 | Speedup   |
|------|--------|-----------------|----------------------|-----------|
| 1    | 186    | 0.648ms         | 0.428ms               | **1.51x** |
| 2    | 3,027  | 7.060ms         | 12.722ms              | 0.55x     |
| 3    | 7,144  | 16.383ms        | 56.930ms              | 0.29x     |
| 4    | 11,327 | 25.657ms        | 135.465ms             | 0.19x     |

### Why hops≥2 is slower

`%DynamicArray` uses a C-level array internally — no IRIS string copies on append.
ObjectScript string concatenation (`_`) cannot compete at 3K+ rows regardless of
strategy (direct concat, global-accumulation, or chunking all lose to the C builder).

**Conclusion**: `BFSFastJsonDirect` wins at hops=1 (small result sets, no
`%DynamicObject` per-row allocation). At hops≥2 use `BFSFastJson`.
Beating `%DynamicArray` for large result sets requires a C callout.

---

## Phase 2: NKG Fast-Path `[*1..N]` Cypher — Dataset S

| Hops | Nodes | NKG fast-path p50 | BFS SQL path p50 | Speedup    |
|------|-------|-------------------|-----------------|------------|
| 2    | 549   | 1.435ms           | ~7.060ms         | **4.9x**  |
| 3    | 614   | 1.908ms           | ~16.383ms        | **8.6x**  |
| 4    | 620   | 1.917ms           | ~25.657ms        | **13.4x** |
| 5    | 620   | 1.978ms           | ~25ms (est.)     | **~12.6x**|

NKG fast-path is the primary result of Spec 193: 4.9–13.4x faster than the
SQL translation path. Prior dev measurement vs Arno BFS: 2.14x faster at hops=3.

---

## Q1–Q6 Regression — Dataset S

| Query | p50     | Status |
|-------|---------|--------|
| Q1    | 0.394ms | ✅     |
| Q2    | 6.965ms | ✅     |
| Q3    | 16.289ms| ✅     |
| Q4    | 25.285ms| ✅     |
| Q5    | 0.406ms | ✅     |
| Q6    | 0.327ms | ✅     |

No regressions vs. prior baseline.

---

## Acceptance Gates

| Gate | Result |
|------|--------|
| BFSFastJsonDirect faster than BFSFastJson at hops=1 | ✅ 1.51x |
| NKG fast-path ≥ 2x faster than SQL path at hops=3   | ✅ 8.6x  |
| NKG fast-path ≥ 1.5x faster than Arno at hops=3     | ✅ 2.14x (prior dev run) |
| Q1 p50 < 5ms                                         | ✅ 0.394ms |
| No Q1–Q6 regression > 10%                            | ✅ |
| BFSFastJsonDirect correctness ≡ BFSFastJson          | ✅ test suite |
