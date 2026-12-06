# ObjectScript Contracts: IVG Temporal Engine Gaps (Spec 205)

All methods on `Graph.KG.TemporalIndex`.

---

## A1 — PurgeRawBefore (signature change)

```objectscript
/// Delete raw temporal edges in [tsStart, tsEnd). Preserves aggregates and labelsets.
/// tsStart=0 default: byte-identical to v2.8.0 single-argument call.
/// Returns "{deleted}:{skipped}" — deleted edges in window, skipped edges below tsStart.
ClassMethod PurgeRawBefore(tsEnd As %Integer, tsStart As %Integer = 0) As %String
```

**Invariants**:

- `^KG("tout", ts, ...)` killed for all `tsStart <= ts < tsEnd`
- `^KG("tin", ts, ...)` killed for same `ts` range
- `^KG("edgeprop", ts, ...)` killed for same `ts` range
- `^KG("tagg")` — never touched (confirmed: PurgeRawBefore does not kill aggregates)
- `^KG("labelset")` — never touched
- `tsStart < 0` treated as 0 (guard: `Set tsStart = $Select(tsStart < 0: 0, 1: tsStart)`)

---

## A2 — BulkInsert (per-item sri key)

```objectscript
/// suppressReverseIndex per item: set "sri":1 in item JSON to skip ^KG("tin") for that item.
ClassMethod BulkInsert(batchJSON As %String, upsert As %Boolean = 0) As %Integer
```

**Invariants**:

- Item with `"sri":1` → `^KG("tin")` not written for that item; all other globals written
- Item with no `"sri"` key → `+item.%Get("sri") = 0` → same as `"sri":0` → reverse index written
- Return count unchanged: counts all inserted edges regardless of sri flag

---

## A4 — PurgeBefore bucket guard (already present, test-only)

```objectscript
/// maxSafeBucket = (tsEnd \ tBucketDiv) - 1 guard confirmed.
/// ^KG("tagg", bucket) killed only when bucket <= maxSafeBucket.
ClassMethod PurgeBefore(tsEnd As %Integer)
```

No signature change. Regression test confirms guard is in place.

---

## A5 — InternLabelSet documentation

```objectscript
/// Intern an attribute JSON object: canonicalize, hash, store once, return SHA1 hex.
/// Type fidelity: numbers intern as numbers, booleans as booleans, nulls as null.
/// ^KG("labelset") is append-only and never touched by PurgeRawBefore or PurgeBefore.
/// Interned label sets outlive raw edges — safe for 13-month aggregate retention.
ClassMethod InternLabelSet(attrsJSON As %String) As %String
```

---

## A6 — GetDistinctCount source="" (signature unchanged, behavior extended)

```objectscript
/// When source="" (empty string), counts distinct targets across ALL sources
/// matching the predicate in the time window. HLL registers merged element-wise.
/// Same ~26% error rate as per-source mode.
ClassMethod GetDistinctCount(source As %String, predicate As %String, tsStart As %Integer, tsEnd As %Integer) As %Integer
```

**When `source = ""`**:

- Inner `$Order` loop over all `^KG("tagg", b, src, ...)` keys per bucket
- Predicate filter applied per source: skip src/p pair when `predicate '= "" && p '= predicate`
- Merge HLL registers element-wise across all matching pairs

---

## A7 — QueryWindowInbound documentation

```objectscript
/// WARNING: Edges written with suppressReverseIndex=1 (or "sri":1 in BulkInsert)
/// are NOT visible via this method. Those edges write only to ^KG("tout") and have
/// no ^KG("tin") entry. This is intentional. Callers mixing suppressed and
/// non-suppressed edges will see only non-suppressed edges here.
ClassMethod QueryWindowInbound(target As %String, predicate As %String, tsStart As %Integer, tsEnd As %Integer) As %String
```
