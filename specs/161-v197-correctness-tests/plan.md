# Implementation Plan: v1.97.0 Correctness Fixes + Tests

**Branch**: `161-v197-correctness-tests` | **Date**: 2026-05-16

## Summary

Two targeted fixes in `_translate_retrieve()` and two new test files. No new public API, no schema changes.

## Fix 1: EMBEDDING config passthrough
Add 6th positional arg `embedding_config` to `CALL ivg.retrieve(...)`. Replace `EMBEDDING(?, '')` with `EMBEDDING(?, ?)` using the config value.

## Fix 2: UNION ALL RRF
Replace `FULL OUTER JOIN ... LEFT JOIN (SELECT ... ROW_NUMBER())` with:
BM25_Ranked + Vec_Ranked CTEs using ROW_NUMBER, then UNION ALL + GROUP BY + SUM(1/(rrf_k+rn)).

## Files
- `iris_vector_graph/cypher/translator.py` — `_translate_retrieve()` 
- `tests/unit/test_retrieve_and_vector_distance.py` — new
- `tests/e2e/test_embed_queue_e2e.py` — new
