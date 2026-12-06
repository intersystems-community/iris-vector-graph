# Quickstart: API Security Hardening

## Enable Authentication

```bash
# Set before starting the API server
export IVG_API_KEY="your-secret-key-here"
uvicorn api.main:app --host 0.0.0.0 --port 8000
```

```bash
# Authenticated request
curl -H "X-Api-Key: your-secret-key-here" http://localhost:8000/api/cypher \
  -d '{"query":"MATCH (n) RETURN count(n)"}' -H "Content-Type: application/json"

# Unauthenticated request → 401
curl http://localhost:8000/api/cypher \
  -d '{"query":"MATCH (n) RETURN count(n)"}' -H "Content-Type: application/json"
```

## Enable Read-Only Mode

```bash
export IVG_API_KEY="secret"
export IVG_READ_ONLY="true"
uvicorn api.main:app
```

```bash
# Read query → 200
curl -H "X-Api-Key: secret" http://localhost:8000/api/cypher \
  -d '{"query":"MATCH (n) RETURN n LIMIT 5"}' -H "Content-Type: application/json"

# Mutation → 403
curl -H "X-Api-Key: secret" http://localhost:8000/api/cypher \
  -d '{"query":"CREATE (n:Test)"}' -H "Content-Type: application/json"
```

## Configure CORS for Browser Clients

```bash
# Allow specific origins with credentials
export CORS_ORIGINS="https://app.example.com,https://dashboard.example.com"
uvicorn api.main:app
```

## Suppress Default Credential Warning

```bash
# Set non-default credentials to suppress the startup warning
export IRIS_USER="myapp"
export IRIS_PASSWORD="secure-password"
```

## .env.sample (copy and edit)

```bash
# Authentication (leave empty to disable)
IVG_API_KEY=

# Read-only mode (set to "true" to block mutations)
IVG_READ_ONLY=false

# Allow fhir-event writes even in read-only mode
IVG_ALLOW_FHIR_WRITES=false

# CORS origins (comma-separated; empty = wildcard, no credentials)
CORS_ORIGINS=

# IRIS connection — CHANGE IN PRODUCTION
IRIS_HOST=localhost
IRIS_PORT=1972
IRIS_NAMESPACE=USER
IRIS_USER=_SYSTEM       # WARNING: change this in production
IRIS_PASSWORD=SYS       # WARNING: change this in production
```
