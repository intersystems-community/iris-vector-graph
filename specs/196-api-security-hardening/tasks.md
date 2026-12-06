# Tasks: API Security Hardening

**Input**: Design documents from `specs/196-api-security-hardening/`
**Prerequisites**: plan.md ✓, spec.md ✓, research.md ✓, data-model.md ✓, contracts/ ✓

**Format**: `[ID] [P?] [Story] Description with file path`
- **[P]**: Parallelizable (different files, no blocking dependencies)
- **[USn]**: User story label

**User Stories**:
- US1 (P1): API Authentication — `IVG_API_KEY` middleware
- US2 (P1): CORS Fix — wildcard + credentials invariant
- US3 (P2): Credential Warning — startup log when defaults detected
- US4 (P2): SQL Parameterization — BM25/retrieve/IVF string binding
- US5 (P3): Error Redaction — generic messages for SQL execution errors

---

## Phase 1: Setup

- [X] T001 Verify `iris_vector_graph/cypher_api.py` lines 85-100 contain the existing `IVG_API_KEY` middleware to extract (confirm header name `X-Api-Key` and exempt path logic)
- [X] T002 Verify `api/main.py` lines 67-75 have the broken CORS combo (`allow_origins="*"` + `allow_credentials=True`) and lines 24-25 have default credential env vars
- [X] T003 Verify translator functions `_translate_bm25`, `_translate_retrieve`, `_translate_ivf_search` in `iris_vector_graph/cypher/translator.py` and confirm which string args use interpolation vs parameterization
- [X] T004 Confirm `api/routers/cypher.py` error handler returns raw exception string in `message` field (the text to redact)

---

## Phase 2: Foundational

- [X] T005 Create `iris_vector_graph/api_auth.py` with `ApiKeyMiddleware` class extracted and generalized from `cypher_api.py`: `EXEMPT` set (`/health`, `/docs`, `/openapi.json`, `/redoc`), `PROTECTED_PREFIXES` tuple (`/api/`, `/fhir-event/`, `/graphql`), `dispatch()` method — opt-in when `IVG_API_KEY` env var non-empty
- [X] T006 Update `iris_vector_graph/__init__.py` to export `ApiKeyMiddleware` from `api_auth`
- [X] T007 [P] Write unit test skeleton `tests/unit/test_api_security.py` with `_make_app()` helper that builds a minimal FastAPI app for each story's tests (reused across US1–US5 unit tests)

---

## Phase 3: US1 — API Authentication

**Story goal**: When `IVG_API_KEY` is set, protected routes require `X-Api-Key` header; unset = no-op.

**Independent test**: Set `IVG_API_KEY=secret`, `POST /api/cypher` without header → 401; with header → 200.

**Phase gate**: All unit + integration tests for US1 pass before Phase 4 begins.

### Tests first

- [X] T008 [US1] Write unit tests in `tests/unit/test_api_security.py` — `TestApiKeyMiddleware` class:
  - `test_no_key_set_passes_all_requests`: IVG_API_KEY unset → all routes 200
  - `test_wrong_key_returns_401`: IVG_API_KEY=secret, X-Api-Key=wrong → 401
  - `test_correct_key_passes`: IVG_API_KEY=secret, X-Api-Key=secret → 200
  - `test_exempt_routes_pass_without_key`: /health, /docs, /openapi.json, /redoc → 200 with key set and no header
  - `test_unprotected_route_passes_without_key`: routes not under /api/ /fhir-event/ /graphql → 200
  - `test_graphql_route_protected`: POST /graphql without key → 401
  - `test_fhir_event_route_protected`: POST /fhir-event/ without key → 401
- [X] T009 [US1] Write unit tests for read-only mode in `tests/unit/test_api_security.py` — `TestReadOnlyMode` class:
  - `test_read_only_blocks_create`: IVG_READ_ONLY=true, MATCH ok, CREATE → 403
  - `test_read_only_blocks_delete_merge_set_remove_foreach`: all mutation keywords → 403
  - `test_read_only_passes_match_return_call`: MATCH/RETURN/CALL → 200
  - `test_read_only_disabled_by_default`: no IVG_READ_ONLY → CREATE passes
  - `test_fhir_writes_override`: IVG_READ_ONLY=true, IVG_ALLOW_FHIR_WRITES=true → /fhir-event/ POST passes
  - `test_fhir_write_blocked_in_read_only`: IVG_READ_ONLY=true, IVG_ALLOW_FHIR_WRITES unset → POST /fhir-event/ → 403
  - `test_graphql_mutation_blocked_in_read_only`: IVG_READ_ONLY=true → GraphQL mutation request → 403 or resolver raises PermissionError
  - `test_graphql_query_passes_in_read_only`: IVG_READ_ONLY=true → GraphQL query (not mutation) → 200

### Implementation

- [X] T010 [US1] Add `ApiKeyMiddleware` to `api/main.py` in `create_app()`: import from `iris_vector_graph.api_auth`, add `app.add_middleware(ApiKeyMiddleware)` before CORS middleware
- [X] T011 [US1] Add read-only enforcement to `api/routers/cypher.py` `execute_cypher_query()`: check `os.getenv("IVG_READ_ONLY","").lower() == "true"`, scan query for mutation keywords, return 403 with `{"error":"read_only_mode","detail":"mutation queries not allowed","traceId":trace_id}`. Note: fhir-event exemption is handled at the middleware level (T011b), not here.
- [X] T011b [US1] Add read-only guard to `iris_vector_graph/api_auth.py` `ApiKeyMiddleware.dispatch()`: when `IVG_READ_ONLY=true`, check if path starts with `/fhir-event/` — if `IVG_ALLOW_FHIR_WRITES` is not `"true"`, return 403 for POST/PUT/PATCH/DELETE on that route. Also add `_is_mutation_method()` helper (checks HTTP method, not Cypher content — fhir-event writes are method-based, not query-based).
- [X] T011c [US1] Add read-only guard to GraphQL mutations in `api/main.py` or `api/gql/schema.py`: when `IVG_READ_ONLY=true`, disable or raise `PermissionError` on all mutation resolvers in `BiomedicalDomainMutation` (if schema has mutations). Check `api/gql/schema.py` for mutation type — if mutations exist, wrap resolvers with read-only check; if none exist currently, add a comment noting the guard point for future mutations.
- [X] T012 [US1] Update `cypher_api.py` to import and use `ApiKeyMiddleware` from `iris_vector_graph.api_auth` instead of its inline definition (remove duplicate, preserve behavior)
- [X] T013 [US1] Run US1 unit tests: `pytest tests/unit/test_api_security.py::TestApiKeyMiddleware tests/unit/test_api_security.py::TestReadOnlyMode -v` — all must PASS (**phase gate**)

---

## Phase 4: US2 — CORS Fix

**Story goal**: `allow_origins=["*"]` + `allow_credentials=True` combination never occurs.

**Independent test**: No env vars set → CORS headers show `Access-Control-Allow-Origin: *` without `Access-Control-Allow-Credentials: true`.

**Phase gate**: US2 unit tests pass.

### Tests first

- [X] T014 [P] [US2] Write unit tests in `tests/unit/test_api_security.py` — `TestCorsConfig` class:
  - `test_wildcard_disables_credentials`: CORS_ORIGINS unset → allow_credentials=False
  - `test_explicit_origins_enable_credentials`: CORS_ORIGINS="https://a.com" → allow_credentials=True
  - `test_wildcard_string_disables_credentials`: CORS_ORIGINS="*" → allow_credentials=False
  - `test_multi_origin_enables_credentials`: CORS_ORIGINS="https://a.com,https://b.com" → allow_credentials=True, 2 origins
  - `test_wildcard_plus_credentials_never_combined`: Assert no code path produces allow_origins=["*"] + allow_credentials=True

### Implementation

- [X] T015 [P] [US2] Replace CORS block in `api/main.py` lines 67-75 with:
  ```python
  origins_raw = os.getenv("CORS_ORIGINS", "")
  origins = [o.strip() for o in origins_raw.split(",") if o.strip()]
  wildcard = not origins or origins == ["*"]
  app.add_middleware(CORSMiddleware,
      allow_origins=["*"] if wildcard else origins,
      allow_credentials=not wildcard,
      allow_methods=["*"], allow_headers=["*"])
  ```
- [X] T016 [P] [US2] Run US2 unit tests: `pytest tests/unit/test_api_security.py::TestCorsConfig -v` — all must PASS (**phase gate**)

---

## Phase 5: US3 — Credential Warning

**Story goal**: Startup log WARNING when `_SYSTEM`/`SYS` default credentials are used.

**Independent test**: Start app with default env → WARNING log line contains "default credentials".

**Phase gate**: US3 unit tests pass.

### Tests first

- [X] T017 [P] [US3] Write unit tests in `tests/unit/test_api_security.py` — `TestCredentialWarning` class:
  - `test_default_credentials_emit_warning`: IRIS_USER=_SYSTEM + IRIS_PASSWORD=SYS → WARNING logged with "default credentials"
  - `test_custom_user_no_warning`: IRIS_USER=myapp → no warning
  - `test_custom_password_no_warning`: IRIS_PASSWORD=secure → no warning
  - `test_both_custom_no_warning`: IRIS_USER=myapp, IRIS_PASSWORD=secure → no warning

### Implementation

- [X] T018 [P] [US3] Add credential warning to `api/main.py` `get_engine()` after connection: `if os.getenv("IRIS_USER","_SYSTEM")=="_SYSTEM" and os.getenv("IRIS_PASSWORD","SYS")=="SYS": logging.warning("IRIS connection using default credentials (_SYSTEM/SYS) — set IRIS_USER and IRIS_PASSWORD in production")`
- [X] T019 [P] [US3] Update `.env.sample` (create if missing) with all env vars from `data-model.md`: `IVG_API_KEY`, `IVG_READ_ONLY`, `IVG_ALLOW_FHIR_WRITES`, `CORS_ORIGINS`, `IRIS_HOST`, `IRIS_PORT`, `IRIS_NAMESPACE`, `IRIS_USER`, `IRIS_PASSWORD` — include security comment on IRIS credentials
- [X] T020 [P] [US3] Run US3 unit tests: `pytest tests/unit/test_api_security.py::TestCredentialWarning -v` — all must PASS (**phase gate**)

---

## Phase 6: US4 — SQL Parameterization

**Story goal**: BM25/retrieve/IVF string inputs use `?` bound params, not inline interpolation.

**Independent test**: `CALL ivg.bm25.search('idx', "it''s a test", 10)` → generated SQL contains `kg_BM25(?, ?, 10)` with `"it's a test"` in params list.

**Phase gate**: Unit tests + integration test against live IRIS pass.

### Tests first

- [X] T021 [US4] Write unit tests in `tests/unit/test_api_security.py` — `TestSqlParameterization` class:
  - `test_bm25_query_text_is_param`: `CALL ivg.bm25.search('idx','q',5)` → SQL has `?` for query text, params list contains `'q'`
  - `test_bm25_idx_name_is_param`: index name → bound as `?` not interpolated
  - `test_bm25_k_is_inline_int`: k=10 stays as literal `10` in SQL (safe int)
  - `test_retrieve_query_text_is_param`: `CALL ivg.retrieve('q',5)` → query text bound
  - `test_retrieve_embedding_config_is_param`: embedding_config → bound as `?`
  - `test_retrieve_vec_label_is_param`: vec_label → bound as `?`
  - `test_ivf_query_vec_is_param`: `CALL ivg.ivf.search(...)` → vector input bound
  - `test_single_quote_injection_produces_valid_sql`: `"'; DROP TABLE nodes; --"` as query text → valid parameterized SQL, no injection
- [X] T022 [US4] Write integration test `tests/integration/test_sql_parameterization.py`:
  - `test_bm25_parameterized_executes_on_iris`: Execute `CALL ivg.bm25.search('nonexistent', 'query text', 5)` via `engine.execute_cypher()` against live IRIS → returns result (empty ok, no SQL error from parameterization)
  - `test_retrieve_parameterized_executes_on_iris`: Execute `CALL ivg.retrieve('test query', 3)` → no SQL syntax error
  - `test_injection_attempt_safe_on_iris`: `"'; SELECT 1; --"` as query text → IRIS executes without injection

### Implementation

- [X] T023 [US4] Refactor `_translate_bm25` in `iris_vector_graph/cypher/translator.py`:
  - Change `f"  {bm25_fn}('{safe_idx}', '{safe_query}', {k_int})"` 
  - To `f"  {bm25_fn}(?, ?, {k_int})"` and add `idx_name` + `query` to `context.stage_params` (or `context.all_stage_params` — check which list feeds the CTE)
  - Remove `safe_idx`/`safe_query` `.replace("'","''")` escaping (no longer needed with binding)
- [X] T024 [US4] Refactor `_translate_retrieve` in `iris_vector_graph/cypher/translator.py`:
  - Bind `safe_query`, `safe_bm25`, `safe_config` as `?` params; bind `vec_label` filter as param
  - `k_int`, `bm25_limit`, `vec_limit`, `rrf_k` stay inline (int-cast, safe)
- [X] T025 [US4] Refactor `_translate_ivf_search` in `iris_vector_graph/cypher/translator.py`:
  - Bind query vector input and any string config params as `?`; integer args stay inline
- [X] T026 [US4] Run unit tests: `pytest tests/unit/test_api_security.py::TestSqlParameterization -v` — all must PASS
- [X] T027 [US4] Run integration tests against live IRIS: `pytest tests/integration/test_sql_parameterization.py -v` — all must PASS (**phase gate**)

---

## Phase 7: US5 — Error Redaction

**Story goal**: SQL execution errors return generic `"query execution failed"` message; Cypher syntax errors keep their message.

**Independent test**: Trigger a SQL error → response body is `{"errorType":"execution","message":"query execution failed",...}` with no raw SQL or IRIS error codes.

**Phase gate**: US5 unit tests pass.

### Tests first

- [X] T028 [P] [US5] Write unit tests in `tests/unit/test_api_security.py` — `TestErrorRedaction` class:
  - `test_sql_execution_error_returns_generic_message`: Mock SQL error → response.message == "query execution failed", no IRIS codes in body
  - `test_sql_error_not_logged_to_client`: Verify raw IRIS error string not in response body
  - `test_sql_error_logged_server_side`: Verify `logger.error` called with full exception
  - `test_cypher_syntax_error_preserves_message`: Parse error → response.message contains original Cypher error (not redacted)
  - `test_trace_id_present_in_all_errors`: All error responses include `traceId` field

### Implementation

- [X] T029 [P] [US5] Update SQL execution error handler in `api/routers/cypher.py` `execute_cypher_query()`:
  - In the `except Exception as e` block for SQL execution errors: add `logger.error("Cypher execution error: %s", str(e), exc_info=True)` and change `message` to `"query execution failed"` (remove `str(e)` from response body)
  - Preserve Cypher parse error messages (those are from `CypherParseError` — already handled separately)
- [X] T030 [P] [US5] Run US5 unit tests: `pytest tests/unit/test_api_security.py::TestErrorRedaction -v` — all must PASS (**phase gate**)

---

## Phase 8: Coverage Gate & Polish

- [X] T031 Run coverage measurement on `api/` + modified `iris_vector_graph/` files:
  `pytest tests/unit/test_api_security.py tests/integration/test_sql_parameterization.py --cov=api --cov=iris_vector_graph/api_auth --cov=iris_vector_graph/cypher/translator --cov-report=term-missing`
  → Coverage must be ≥ 90% across these modules (**SC-008 gate**)
- [X] T032 [P] Run full regression suite: `pytest tests/ -q --tb=short` — zero new failures (**SC-007 gate**)
- [X] T033 [P] Verify `/health` returns 200 with `IVG_API_KEY` set and no `X-Api-Key` header (exempt route smoke test)
- [X] T034 [P] Update `CHANGELOG.md` with security fixes under a new `[Unreleased]` section: list all 5 issues fixed with CVE-style descriptions (no raw exploitation details)

---

## Dependencies

```
T001–T004 (setup verification)
    └── T005–T007 (foundational: api_auth module + test helper)
            ├── T008–T013 (US1: auth + read-only) ← P1, must complete first
            ├── T014–T016 (US2: CORS fix) ← P1, independent of US1
            ├── T017–T020 (US3: credential warning) ← P2, independent
            ├── T021–T027 (US4: SQL parameterization) ← P2, requires IRIS for T027
            └── T028–T030 (US5: error redaction) ← P3, independent
T031–T034 (coverage gate + polish) ← depends on all user stories complete
```

## Parallel Execution

**US1 + US2 can run simultaneously** (different files: `api/main.py` auth vs CORS block)
**US2 + US3 + US5 can run simultaneously** (all touch different files)
**US4 is independent** but requires live IRIS for T027

## Implementation Strategy

**MVP** (unblock security review): US1 + US2 (both RED severity, no IRIS required)
**Full**: US1 → US2 → US3 → US4 → US5 → coverage gate

**Total tasks**: 37
- Phase 1 (Setup): 4
- Phase 2 (Foundational): 3
- US1 (P1 Auth): 9 (includes T011b GraphQL/fhir-event read-only, T011c GraphQL mutation guard)
- US2 (P1 CORS): 3
- US3 (P2 Credential): 4
- US4 (P2 SQL): 7
- US5 (P3 Error): 3
- Polish: 4
