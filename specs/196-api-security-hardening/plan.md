# Implementation Plan: API Security Hardening

**Branch**: `196-api-security-hardening` | **Date**: 2026-06-16 | **Spec**: spec.md

## Summary

Five verified security issues in the FastAPI layer, fixed in priority order:
1. **RED**: Wire `IVG_API_KEY` auth middleware into `api/main.py` (already exists in `cypher_api.py`)
2. **RED**: Fix CORS — never allow wildcard origins + credentials simultaneously
3. **ORANGE**: Startup warning when default IRIS credentials detected
4. **ORANGE**: Parameterize BM25/retrieve/IVF SQL string interpolation in translator
5. **YELLOW**: Redact raw SQL from client-facing error responses

Auth is opt-in: unset `IVG_API_KEY` = unchanged behavior. No breaking changes.

## Technical Context

**Language/Version**: Python 3.10+ (3.13 verified working)
**Primary Dependencies**: FastAPI 0.136+, Starlette (CORS middleware), existing `iris_vector_graph`
**Storage**: No schema changes — API/middleware layer only
**Testing**: pytest — unit (mock HTTP client) + integration (live IRIS for translator SQL verification)
**Target Platform**: Any — `api/main.py` and `iris_vector_graph/cypher_api.py`
**Performance Goals**: Auth middleware adds < 1ms overhead per request (simple dict lookup)
**Constraints**: Backward-compatible; `IVG_API_KEY` absent = zero behavior change
**Coverage Gate**: ≥ 90% on `api/` + all modified `iris_vector_graph/` files

## Constitution Check

- **Principle I (Library-First)**: ✅ `api_auth.py` extracted to `iris_vector_graph/` — reusable by both `api/main.py` and `cypher_api.py`
- **Principle II (Compatibility-First)**: ✅ All changes are additive; opt-in via env vars
- **Principle III (Test-First)**: ✅ Tests written before each implementation task
- **Principle IV (IRIS E2E)**: ✅ SQL parameterization change requires integration tests against live IRIS (parameterized queries behave differently from interpolated ones at the SQL layer)
- **Principle V (Simplicity)**: ✅ Simple API key lookup, no JWT/OAuth complexity
- **Principle VI (Grounding)**: ✅ All file paths verified from actual codebase; header name `X-Api-Key` confirmed against `iris_vector_graph/cypher_api.py:93`

## Project Structure

### Implementation files

```
iris_vector_graph/
└── api_auth.py              NEW — shared auth middleware extracted from cypher_api.py

api/
├── main.py                  MODIFY — wire api_auth middleware, fix CORS, add startup warning
└── routers/
    └── cypher.py            MODIFY — read_only enforcement, error response redaction

iris_vector_graph/cypher/
└── translator.py            MODIFY — parameterize BM25/retrieve/IVF SQL strings

tests/unit/
└── test_api_security.py     NEW — unit tests for all 5 fixes (mock HTTP, no IRIS needed)

tests/integration/
└── test_sql_parameterization.py  NEW — verify parameterized BM25/IVF SQL against live IRIS
```

### Documentation (this feature)

```
specs/196-api-security-hardening/
├── plan.md                  ← this file
├── research.md              ← Phase 0 output
├── data-model.md            ← Phase 1 output
├── contracts/               ← Phase 1 output
└── tasks.md                 ← /speckit.tasks output
```

## Phase 0: Research (complete — all verified from source)

Key verified facts (no external research needed):
- `IVG_API_KEY` middleware: `cypher_api.py:85-100` — header `X-Api-Key`, exempt paths by prefix
- CORS: `api/main.py:67-75` — wildcard + `allow_credentials=True` combo
- Default credentials: `api/main.py:24-25` — `_SYSTEM`/`SYS` defaults
- SQL interpolation: translator `_translate_bm25`, `_translate_retrieve`, `_translate_ivf_search` — f-strings with `.replace("'","''")` for string inputs; int args already safe
- Error verbosity: `api/routers/cypher.py` — full exception string in `message` field

## Phase 1: Design & Contracts

### US1 — Auth Middleware (`api_auth.py`)

Extract and generalize from `cypher_api.py`:

```python
# iris_vector_graph/api_auth.py
class ApiKeyMiddleware(BaseHTTPMiddleware):
    EXEMPT = {"/health", "/docs", "/openapi.json", "/redoc"}
    PROTECTED_PREFIXES = ("/api/", "/fhir-event/", "/graphql")

    async def dispatch(self, request, call_next):
        if request.url.path in self.EXEMPT:
            return await call_next(request)
        if not any(request.url.path.startswith(p) for p in self.PROTECTED_PREFIXES):
            return await call_next(request)
        key = os.environ.get("IVG_API_KEY", "")
        if key and request.headers.get("X-Api-Key", "") != key:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return await call_next(request)
```

### US2 — CORS Fix

```python
origins_raw = os.getenv("CORS_ORIGINS", "")
origins = [o.strip() for o in origins_raw.split(",") if o.strip()]
wildcard = not origins or origins == ["*"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if wildcard else origins,
    allow_credentials=not wildcard,
    allow_methods=["*"],
    allow_headers=["*"],
)
```

### US3 — Credential Warning

```python
if (os.getenv("IRIS_USER", "_SYSTEM") == "_SYSTEM"
        and os.getenv("IRIS_PASSWORD", "SYS") == "SYS"):
    logging.warning(
        "IRIS connection using default credentials (_SYSTEM/SYS) — "
        "set IRIS_USER and IRIS_PASSWORD in production"
    )
```

### US4 — SQL Parameterization

The three affected translator functions build CTE SQL fragments. Strategy: keep f-string
structure for SQL skeleton (table names, column names — not user input) and add user string
values to `context.stage_params` as bound parameters (`?` placeholders).

- `safe_idx` (index name) and `safe_query` (user query text) → `?` bound params
- `k_int`, `limit_int`, `nprobe_int` (integers) stay inline — already safe via `int()` cast
- `embedding_config`, `vec_label` → `?` bound params

IRIS SQL supports `kg_BM25(?, ?, ?)` with bound params — to be verified by integration test.

### US5 — Error Redaction

```python
except Exception as e:
    logger.error("Cypher execution error: %s", str(e), exc_info=True)
    return JSONResponse(
        status_code=500,
        content=CypherErrorResponse(
            errorType="execution",
            message="query execution failed",
            errorCode=ErrorCode.INTERNAL_ERROR,
            traceId=trace_id
        ).model_dump(by_alias=True)
    )
```

Syntax errors (Cypher-level) keep their message; only SQL execution errors are redacted.

## Risks & Mitigations

| Risk | Likelihood | Mitigation |
|---|---|---|
| `kg_BM25(?,?,?)` not supported in IRIS stored proc context | Low | Verify in integration test against live IRIS before merging |
| `read_only` mode blocks legitimate fhir-event writes | Low | `IVG_ALLOW_FHIR_WRITES` override; integration test covers this |
| Auth middleware exempt list misses a route | Low | Test suite covers all route categories; exempt list is explicit |
| CORS change breaks existing browser clients | None | Wildcard without credentials still supported; only broken combo fixed |
