# Contract: ApiKeyMiddleware

## Behavior

**When `IVG_API_KEY` is empty or unset**: middleware is a no-op; all requests pass through.

**When `IVG_API_KEY` is non-empty**:
- Routes matching `/health`, `/docs`, `/openapi.json`, `/redoc` → always pass through
- Routes matching `/api/*`, `/fhir-event/*`, `/graphql*` → require `X-Api-Key: {value}`
- All other routes → pass through (no auth required)

## Request Headers

| Header | Required when | Value |
|---|---|---|
| `X-Api-Key` | `IVG_API_KEY` set, protected route | Must match `IVG_API_KEY` env var exactly |

## Error Responses

**401 Unauthorized** (missing or wrong key on protected route):
```json
{"error": "unauthorized"}
```

**403 Forbidden** (mutation query in read-only mode):
```json
{
  "error": "read_only_mode",
  "detail": "mutation queries not allowed",
  "traceId": "<uuid>"
}
```

## CORS Contract

| `CORS_ORIGINS` value | `allow_origins` | `allow_credentials` |
|---|---|---|
| unset or `""` | `["*"]` | `False` |
| `"*"` | `["*"]` | `False` |
| `"https://app.example.com"` | `["https://app.example.com"]` | `True` |
| `"https://a.com,https://b.com"` | `["https://a.com","https://b.com"]` | `True` |

**Invariant**: `allow_credentials=True` NEVER occurs when `allow_origins=["*"]`.
