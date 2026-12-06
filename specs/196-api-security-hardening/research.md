# Research: API Security Hardening

All decisions derived from reading existing source code. No external research needed.

## Decision Log

### D1: Auth mechanism — API key (not OAuth2/JWT)
- **Decision**: `IVG_API_KEY` env var, `X-Api-Key` header
- **Rationale**: Already implemented in `cypher_api.py:85-100`; zero new dependencies; opt-in via env var; consistent with Bolt server auth
- **Alternatives**: OAuth2/JWT (out of scope per spec — future spec), mutual TLS (overkill for this use case)

### D2: Middleware location — `iris_vector_graph/api_auth.py`
- **Decision**: Extract shared module to library, not duplicate in `api/`
- **Rationale**: Principle I (Library-First); reused by both `api/main.py` and `cypher_api.py`
- **Verified**: `cypher_api.py` currently defines the middleware inline; extraction is safe

### D3: CORS fix — conditional credentials
- **Decision**: `allow_credentials=not wildcard` (credentials only when explicit origins set)
- **Rationale**: CORS spec §7.1.5 forbids `allow_credentials=True` with `allow_origin: *`; browsers reject it; this is the minimal fix
- **Verified**: `api/main.py:67-75` currently has the broken combo

### D4: SQL parameterization target — string inputs only
- **Decision**: Bind `query_text`, `index_name`, `embedding_config`, `vec_label` as `?` params; leave integer literals inline
- **Rationale**: Integer args are already safe (int-cast); string args are the injection surface; IRIS SQL supports bound params in stored proc calls
- **Risk**: Need integration test to verify `kg_BM25(?, ?, ?)` is supported — IRIS SQL occasionally has quirks with parameterized stored procedure arguments

### D5: Error redaction scope — SQL execution errors only
- **Decision**: Redact `message` for SQL execution errors; preserve message for Cypher syntax errors
- **Rationale**: Syntax errors are user-actionable (they need to know what was wrong with their Cypher); SQL errors expose internals (generated SQL, IRIS error codes)
- **Verified**: `api/routers/cypher.py` currently propagates raw exception string for both
