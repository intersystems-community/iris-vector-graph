# Data Model: API Security Hardening

No new persistent data entities. This feature is purely API/middleware layer.

## Environment Variables (runtime config)

| Variable | Type | Default | Behavior when set |
|---|---|---|---|
| `IVG_API_KEY` | string | `""` (empty) | Enables auth; all protected routes require `X-Api-Key: {value}` |
| `IVG_READ_ONLY` | `"true"` / other | `""` (disabled) | Rejects mutation Cypher (CREATE/DELETE/MERGE/SET/REMOVE/FOREACH) with 403 |
| `IVG_ALLOW_FHIR_WRITES` | `"true"` / other | `""` (disabled) | Exempts `/fhir-event/` from read-only mode even when `IVG_READ_ONLY=true` |
| `CORS_ORIGINS` | comma-separated URLs | `""` → wildcard | Explicit origins enable credentials; absent/wildcard disables credentials |
| `IRIS_USER` | string | `"_SYSTEM"` | IRIS DB username |
| `IRIS_PASSWORD` | string | `"SYS"` | IRIS DB password; triggers startup warning if `_SYSTEM`/`SYS` combo used |

## Module: `iris_vector_graph/api_auth.py`

```
ApiKeyMiddleware
  ├── EXEMPT: set[str]           — paths exempt from auth check
  ├── PROTECTED_PREFIXES: tuple  — path prefixes that require auth
  └── dispatch(request, call_next) → Response
```

## Auth Request/Response

**Protected request (authenticated):**
```
Header: X-Api-Key: <value matching IVG_API_KEY>
→ Request processed normally
```

**Protected request (missing/wrong key):**
```
→ HTTP 401
Body: {"error": "unauthorized"}
```

**Read-only violation:**
```
POST /api/cypher  body: {"query": "CREATE (n) RETURN n"}
→ HTTP 403
Body: {"error": "read_only_mode", "detail": "mutation queries not allowed"}
```

**Unprotected routes (always pass through):**
- `GET /health`
- `GET /docs`
- `GET /openapi.json`
- `GET /redoc`
