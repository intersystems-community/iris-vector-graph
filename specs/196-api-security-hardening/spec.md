# Feature Specification: API Security Hardening

**Feature Branch**: `196-api-security-hardening`
**Created**: 2026-06-16
**Status**: Draft

## Clarifications

### Session 2026-06-16

- Q: Which files count toward the ≥90% coverage gate? → A: `api/` layer plus all modified `iris_vector_graph/` files (translator BM25/retrieve sections, new `api_auth.py` module).
- Q: What is the canonical auth header name? → A: `X-Api-Key` — matches the existing `cypher_api.py` Bolt server implementation for stack-wide consistency.

## Overview

The iris-vector-graph FastAPI layer (`api/`) has five verified security issues ranging from
missing authentication (RED) to fragile SQL construction (ORANGE). This spec covers all five.
The fixes are incremental and backward-compatible: a deployer who sets no environment variables
gets the same behavior as today (open, unauthenticated) — opting in to auth requires only adding
`IVG_API_KEY` to their environment.

## User Scenarios & Testing

### User Story 1 — API Authentication (Priority: P1)

A developer deploying iris-vector-graph as a shared service needs to prevent unauthorized
callers from executing arbitrary Cypher (including writes) against their graph.

**Why this priority**: Without auth, any network-reachable caller can run `CREATE`, `DELETE`,
or `MERGE` — full graph destruction in one request. This is the highest-severity issue.

**Independent Test**: Set `IVG_API_KEY=secret`, make a request to `POST /api/cypher` without
the header → 401. Make the same request with `X-Api-Key: secret` → 200.

**Acceptance Scenarios**:

1. **Given** `IVG_API_KEY` is set, **When** a request arrives without `X-Api-Key`, **Then**
   all `/api/` and `/fhir-event/` routes return 401 with `{"error":"unauthorized"}`.
2. **Given** `IVG_API_KEY` is set, **When** a request arrives with the correct `X-Api-Key`,
   **Then** the request is processed normally.
3. **Given** `IVG_API_KEY` is not set, **When** any request arrives, **Then** all routes
   process normally (opt-in, backward-compatible).
4. **Given** `IVG_READ_ONLY=true`, **When** a Cypher query containing `CREATE`, `DELETE`,
   `MERGE`, `SET`, `REMOVE`, or `FOREACH` is submitted, **Then** the endpoint returns 403
   with `{"error":"read_only_mode","detail":"mutation queries not allowed"}`.
5. **Given** `IVG_READ_ONLY=true`, **When** a `MATCH ... RETURN` query is submitted, **Then**
   the query executes normally.

---

### User Story 2 — CORS Fix (Priority: P1)

A browser-based client needs to make credentialed requests to the API without hitting the
CORS spec violation that currently makes `allow_origins="*"` + `allow_credentials=True`
non-functional in browsers.

**Why this priority**: The current config is broken by spec (browsers reject it) and signals
no origin control, making it a security red flag for any security review.

**Independent Test**: Set `CORS_ORIGINS=https://app.example.com`, make a credentialed browser
request from that origin → succeeds. Make same request from a different origin → blocked.

**Acceptance Scenarios**:

1. **Given** `CORS_ORIGINS` is not set, **When** CORS middleware initializes, **Then**
   `allow_credentials` is `False` and `allow_origins` is `["*"]` (safe wildcard, no credentials).
2. **Given** `CORS_ORIGINS=https://app.example.com,https://other.com`, **When** CORS middleware
   initializes, **Then** `allow_credentials` is `True` and origins are the explicit list.
3. **Given** the current `allow_origins="*"` + `allow_credentials=True` combination, **Then**
   this combination never occurs in any configuration.

---

### User Story 3 — Credential Hardening (Priority: P2)

A deployer needs clear guidance that the default IRIS credentials (`_SYSTEM`/`SYS`) must be
changed, and needs a startup warning if they are not.

**Why this priority**: Deployers who don't read the docs will unknowingly expose IRIS with
default superuser credentials. A startup warning catches this at launch time.

**Acceptance Scenarios**:

1. **Given** `IRIS_PASSWORD=SYS` and `IRIS_USER=_SYSTEM` (defaults), **When** the API starts,
   **Then** a `WARNING` log line is emitted: `"IRIS connection using default credentials — set
   IRIS_USER and IRIS_PASSWORD in production"`.
2. **Given** non-default credentials, **When** the API starts, **Then** no warning is emitted.
3. **Given** a `.env.sample` file exists, **Then** it documents all required env vars with
   example non-default values and a security note.

---

### User Story 4 — SQL Construction Consistency (Priority: P2)

A developer extending the BM25/retrieve procedures needs confidence that user-supplied string
inputs to Cypher procedures are handled consistently with the rest of the translator.

**Why this priority**: Quote-doubling is correct SQL escaping, so no immediate vulnerability,
but the inconsistency with the parameterized path used elsewhere creates maintenance fragility
and may introduce injection if future contributors copy the pattern without understanding it.

**Acceptance Scenarios**:

1. **Given** a `CALL ivg.bm25.search('idx', 'it''s a test', 10)` Cypher query, **When**
   translated to SQL, **Then** the resulting SQL uses the same `?` parameter binding as
   other string literals, not inline string interpolation.
2. **Given** `CALL ivg.retrieve('it''s a test', 5)`, **When** translated, **Then** query
   text is passed as a SQL parameter, not interpolated.
3. **Given** a fuzz test injecting `'; DROP TABLE nodes; --` as query text, **Then** the
   translated SQL is structurally valid and no injection occurs.

---

### User Story 5 — Error Response Hardening (Priority: P3)

A deployer exposing the API externally needs to ensure that internal SQL error text is not
returned to callers, reducing reconnaissance value.

**Acceptance Scenarios**:

1. **Given** a SQL error occurs during query execution, **When** the error is returned to the
   client, **Then** the response body contains a generic message (`"query execution failed"`)
   and no raw SQL or IRIS error codes.
2. **Given** an invalid Cypher syntax error, **When** returned to the client, **Then** the
   response includes the Cypher-level error (useful for debugging) but not the generated SQL.

---

### Edge Cases

- Auth middleware must not block `/health`, `/docs`, `/openapi.json` (unauthenticated health
  checks must remain accessible for load balancers and uptime monitors).
- Read-only mode must apply to the Cypher router, the GraphQL schema (mutations), and the
  fhir-event sidecar (which writes nodes and edges). A separate `IVG_ALLOW_FHIR_WRITES`
  override allows fhir-event writes even in read-only mode (for the sidecar use case where
  FHIR writes are intentional but graph queries should be read-only).
- `IVG_API_KEY` must not be logged at any log level.

## Requirements

### Functional Requirements

- **FR-001**: When `IVG_API_KEY` env var is non-empty, all routes under `/api/` and
  `/fhir-event/` require `X-Api-Key: {value}` header (canonical header name: `X-Api-Key`,
  matching the existing Bolt server in `cypher_api.py`); missing or incorrect key returns 401.
- **FR-002**: Routes `/health`, `/docs`, `/openapi.json`, `/redoc` are exempt from
  `IVG_API_KEY` authentication.
- **FR-003**: When `IVG_READ_ONLY=true`, any Cypher query containing mutation keywords
  (`CREATE`, `DELETE`, `MERGE`, `SET`, `REMOVE`, `FOREACH`) returns 403; read-only queries
  execute normally.
- **FR-004**: CORS middleware MUST NOT combine `allow_origins=["*"]` with
  `allow_credentials=True`. When `CORS_ORIGINS` env var is not set (or is `"*"`),
  `allow_credentials` defaults to `False`.
- **FR-005**: When `CORS_ORIGINS` is set to an explicit list of origins, `allow_credentials`
  is `True` and the list is used verbatim.
- **FR-006**: When the API starts with `IRIS_USER=_SYSTEM` AND `IRIS_PASSWORD=SYS`, a
  `WARNING`-level log message is emitted identifying that default credentials are in use.
- **FR-007**: `.env.sample` documents `IVG_API_KEY`, `IVG_READ_ONLY`, `CORS_ORIGINS`,
  `IRIS_USER`, `IRIS_PASSWORD` with example non-default values and a security comment.
- **FR-008**: String inputs to `ivg.bm25.search`, `ivg.retrieve`, and `ivg.ivf.search`
  Cypher procedures (query text, index name, `embedding_config`, `vec_label`) are passed to
  SQL as bound parameters, not interpolated inline. Integer arguments (`k`, `limit`, `rrf_k`,
  `nprobe`) remain as inline integer literals (safe — already int-cast).
- **FR-009**: SQL execution errors returned from the Cypher router do not include raw IRIS
  error text or generated SQL in the client-facing error body; they return a generic
  `"query execution failed"` message. Cypher-level syntax errors may include the Cypher
  source but not the generated SQL.
- **FR-010**: The auth middleware implementation in `iris_vector_graph/cypher_api.py` is
  extracted to a shared module (`iris_vector_graph/api_auth.py`) and reused by both
  `api/main.py` and `cypher_api.py`.

### Key Entities

- **`IVG_API_KEY`** env var: non-empty string activates API key auth on all protected routes
- **`IVG_READ_ONLY`** env var: `"true"` activates mutation rejection on Cypher endpoint
- **`IVG_ALLOW_FHIR_WRITES`** env var: `"true"` exempts `/fhir-event/` from read-only mode
- **`CORS_ORIGINS`** env var: comma-separated explicit origins; absence = wildcard + no credentials

## Success Criteria

- **SC-001**: A `POST /api/cypher` with a mutation query and no API key returns 401 when
  `IVG_API_KEY` is set.
- **SC-002**: `IVG_READ_ONLY=true` blocks `CREATE`/`DELETE`/`MERGE` and passes `MATCH`/`RETURN`.
- **SC-003**: `allow_origins=["*"]` + `allow_credentials=True` combination does not appear in
  any code path or configuration.
- **SC-004**: A startup log warning appears when default IRIS credentials are detected.
- **SC-005**: A fuzz test with `'; DROP TABLE nodes; --` as BM25 query text produces valid
  parameterized SQL with zero injection risk.
- **SC-006**: `/health` returns 200 with no API key in any configuration.
- **SC-007**: Zero regressions in existing test suite (`pytest tests/` passes).
- **SC-008**: Test coverage ≥ 90% measured across `api/` and all modified `iris_vector_graph/`
  files (`api_auth.py`, translator BM25/retrieve sections). Measured with `pytest --cov`.

## Assumptions

- The auth mechanism is API key (simple, low-dependency). OAuth2/JWT is out of scope for this
  spec — a future spec can layer that on top.
- Rate limiting is out of scope for this spec (addressed separately if needed).
- IRIS-level auth (the IRIS superuser credentials issue) is noted but the fix is a warning
  and documentation change only — not a credential rotation or IRIS security config change,
  which is the deployer's responsibility.
- The `cypher_api.py` standalone server remains unchanged except to import the shared auth
  module.
