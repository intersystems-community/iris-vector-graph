# Spec 160: IVG Server + Deployment Architecture

**Feature Branch**: `160-ivg-server-deploy`  
**Created**: 2026-05-15  
**Status**: Draft  
**Cross-references**: Spec 031 (MCP server), Spec 156 (GraphStore protocol), Spec 157 (AQL)

---

## Motivation

IVG today has two usability gaps:

1. **Connection complexity**: External Python users must install `intersystems-irispython`, manage DBAPI connections, and understand `iris.connect()` semantics — a significant barrier for non-IRIS developers. Every multi-hop BFS query pays a per-hop network round-trip over that connection.

2. **No setup story**: There is no documented, tested path from "I have nothing" or "I have an existing IRIS" to "IVG is running and secure." Setup lives scattered across README sections and docker-compose files at the repo root.

This spec addresses both:

- **IVG Server** — a single-process HTTP/Bolt/MCP server with auth, backed by `cypher_api.py`, that runs all query execution inside IRIS (embedded context, zero per-hop round-trips)
- **IVG Deploy** — a `deploy/` folder with setup tooling for all four deployment paths
- **IVG SDK** — a thin HTTP client (`iris_vector_graph.sdk`) that replaces `iris.connect()` for external callers
- **iris-embedded-python-wrapper** — adopted as the canonical connection abstraction, eliminating the three-way split between embedded-kernel / embedded-local / native-remote

---

## The `iris-embedded-python-wrapper` Adoption

Guillaume Rongier's [`iris-embedded-python-wrapper`](https://community.intersystems.com/post/unifying-embedded-python-and-native-api-iris-embedded-python-wrapper) (`pip install iris-embedded-python-wrapper`) provides a single `import iris` facade that auto-detects execution context:

| `iris.runtime.state` | Context | `cursor.execute()` cost |
|---|---|---|
| `embedded-kernel` | Inside IRIS via `iris python iris` | ~0.05ms in-process |
| `embedded-local` | External Python + local IRIS libs | ~0.05ms in-process |
| `native-remote` | External Python + `iris.connect()` | ~0.5ms network |

**What this means for IVG:**

Today `IRISGraphEngine.__init__` detects whether it received an `EmbeddedConnection` or a DBAPI conn and behaves differently. With the wrapper, this distinction collapses:

```python
# Before: caller must know which context they're in
conn = iris.connect(...)              # remote
conn = EmbeddedConnection()           # embedded

# After: wrapper handles it
import iris
iris.connect(...)                     # wrapper picks the right backend
engine = IRISGraphEngine(iris.dbapi.connect())
```

The IVG server uses `iris-embedded-python-wrapper` internally so that:
- When running embedded inside IRIS (the preferred production path): zero network overhead
- When running as an external process: graceful fallback to native driver
- External SDK users: never deal with any of this — they just hit HTTP

**Impact on `IRISGraphStore._sql_bfs_fallback`**: The fallback already works for both contexts because it uses `self.conn.cursor()`. With the wrapper, the connection is always obtained via `iris.dbapi.connect(mode=...)` — the store doesn't need to know which mode it's running in.

---

## Architecture

### The Four Deployment Paths

```
deploy/
├── docker/
│   ├── compose.yml              # Path 1: Fresh IRIS in Docker
│   └── compose.dev.yml          # + demo data, Jupyter
├── bolt-on/
│   ├── install.sh               # Path 2: Bolt onto existing IRIS
│   ├── create_roles.sql         # Minimal IRIS user for IVG namespace
│   └── README.md
├── server/
│   ├── ivg_server.py            # Path 3+4: The IVG server process
│   ├── config.yml.example       # Server configuration template
│   └── auth/
│       ├── api_key.py
│       └── jwt.py
└── README.md                    # Decision tree: which path are you on?
```

### Path 1: Fresh Docker (new user, 5-minute setup)

```yaml
# deploy/docker/compose.yml
services:
  iris:
    image: containers.intersystems.com/intersystems/iris-community:latest
    environment:
      ISC_CPF_MERGE_FILE: /cpf/merge.conf
    volumes:
      - ./cpf:/cpf:ro
      - iris-data:/usr/irissys/mgr
    ports:
      - "1972:1972"
      - "52773:52773"

  ivg:
    build: ../..          # builds IVG from this repo
    depends_on: [iris]
    environment:
      IVG_NAMESPACE: IVG
      IVG_IRIS_HOST: iris
      IVG_IRIS_PORT: 1972
      IVG_API_KEY: ${IVG_API_KEY}
      IVG_AUTH_MODE: api_key
    ports:
      - "8200:8200"       # HTTP + Bolt

volumes:
  iris-data:
```

Single command:
```bash
export IVG_API_KEY=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
docker compose -f deploy/docker/compose.yml up -d
```

### Path 2: Bolt-on to Existing IRIS

For users who already have IRIS running. `install.sh` does:
1. Connect to existing IRIS (prompt for host/port/credentials)
2. Create namespace `IVG` (or user-specified name) with dedicated database
3. Compile IVG ObjectScript classes (`Graph.KG.*`, `IVG.*`) into the namespace
4. Run `initialize_schema()` to create SQL tables
5. Create a minimal IRIS user `ivg_service` with access only to the IVG namespace
6. Output a `config.yml` pre-filled with the connection details
7. Print: "Start the IVG server with: `ivg-server --config config.yml`"

```bash
cd deploy/bolt-on
./install.sh --host myiris.company.com --port 1972 --namespace IVG --admin-user Admin
```

### Path 3: Existing IRIS + Existing Namespace

Same as bolt-on but skipping namespace creation:

```bash
./install.sh --host localhost --port 1972 --namespace EXISTING_NS --skip-namespace
```

### Path 4: Embedded Only (no external server)

ObjectScript + Language=python inside IRIS. No external process. The MCP server (spec 031) and Bolt CSP application already cover this. Config in IRIS Management Portal only — no `deploy/` involvement.

---

## The IVG Server (`deploy/server/ivg_server.py`)

This is essentially the existing `cypher_api.py` hardened with:
- Config file support (YAML)
- Auth middleware
- Namespace configuration
- Health + readiness endpoints
- Graceful startup (waits for IRIS, initializes schema if needed)

```yaml
# deploy/server/config.yml.example
iris:
  host: localhost
  port: 1972
  namespace: IVG             # default; override with any existing namespace
  username: ivg_service      # dedicated low-privilege user
  password: ${IVG_IRIS_PASSWORD}  # env var substitution

server:
  host: 0.0.0.0
  port: 8200
  workers: 4

auth:
  mode: api_key              # "api_key" | "jwt" | "none" (dev only)
  api_key: ${IVG_API_KEY}    # single key for simple setup
  # For jwt mode:
  # jwt_secret: ${IVG_JWT_SECRET}
  # jwt_algorithm: HS256

schema:
  auto_init: true            # run initialize_schema() on startup if needed
  embedding_dimension: 768   # 0 = no vector index
```

**Startup sequence:**

```
1. Load config (file + env var overrides)
2. Connect to IRIS using iris-embedded-python-wrapper
   - mode=embedded-local if IRIS libs on PATH
   - mode=native-remote fallback
3. If schema.auto_init=true: initialize_schema() (idempotent)
4. Verify: SELECT COUNT(*) FROM Graph_KG.nodes (smoke test)
5. Start FastAPI with auth middleware
6. Start Bolt server on same port (WebSocket upgrade)
7. Log: "IVG ready at http://0.0.0.0:8200"
```

---

## Security Model

### Two-Layer Auth

```
External Caller
      │
      │  HTTP Authorization: Bearer <api_key>
      ▼
[Transport Auth] ── api_key.py middleware ── rejects if key missing/wrong
      │
      │  (key validates, request proceeds)
      ▼
[IRIS Auth] ── iris.connect(user='ivg_service', password=...) 
      │         └─ ivg_service has SELECT/INSERT on Graph_KG.* only
      │            NO access to %SYS, no DDL outside IVG namespace
      ▼
Query executes in IVG namespace
```

### The `ivg_service` IRIS User

Created by `install.sh` with minimal privileges:

```sql
-- deploy/bolt-on/create_roles.sql
CREATE USER ivg_service IDENTIFIED BY '<generated>';

-- Read/write the IVG schema only
GRANT SELECT, INSERT, UPDATE, DELETE ON Graph_KG.* TO ivg_service;

-- No access to system tables, other namespaces, DDL
-- schema init (CREATE TABLE) runs separately as admin once, then revoked
```

This means:
- Even if the API key is leaked, the attacker can only query the IVG graph
- Cannot exfiltrate other IRIS data, cannot modify schema, cannot reach %SYS
- Cannot execute arbitrary ObjectScript via SQL injection

### API Key Security

```python
# deploy/server/auth/api_key.py

import hmac, secrets
from fastapi import Request, HTTPException

class APIKeyMiddleware:
    def __init__(self, api_key: str):
        self._key = api_key.encode()

    async def __call__(self, request: Request, call_next):
        if request.url.path in ("/health", "/ready"):
            return await call_next(request)   # health checks exempt
        
        header = request.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            raise HTTPException(401, "Missing API key")
        
        provided = header[7:].encode()
        if not hmac.compare_digest(self._key, provided):  # timing-safe
            raise HTTPException(403, "Invalid API key")
        
        return await call_next(request)
```

Key generation at setup time:
```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
# → stores in .env or config.yml (never committed)
```

### What `auth: none` Means

Only valid for local dev (`host: 127.0.0.1`). The server refuses to start with `auth: none` if `host: 0.0.0.0` unless `--force-no-auth` flag is passed (loud warning).

---

## The IVG SDK (`iris_vector_graph/sdk.py`)

Thin HTTP client. No `intersystems-irispython` required for SDK users — just `httpx` (async) or `requests` (sync).

```python
from iris_vector_graph.sdk import IVGClient

# Connect
client = IVGClient("http://localhost:8200", api_key="your-key")

# Execute Cypher
result = client.execute_cypher(
    "MATCH (a)-[*1..3]->(b) WHERE a.node_id = $s RETURN b.node_id",
    parameters={"s": "mesh:D003924"}
)
# → IVGResult(columns=["node_id"], rows=[...], error=None)

# Dict-style row access (like Neo4j Record, ArangoDB Cursor)
for r in result.records:
    print(r["node_id"])     # by column name
    print(r[0])             # by position — both work
    print(r.data())         # → {"node_id": "mesh:D003924"}

# Execute AQL
result = client.execute_aql(
    "FOR v IN 1..3 OUTBOUND @s GRAPH 'proteins' RETURN v._key",
    bind_vars={"s": "mesh:D003924"}
)

# Convenience methods
count = client.node_count()
labels = client.get_labels()
client.load_ndjson("graph.ndjson")  # streams to POST /api/load

# Context manager
with IVGClient("http://localhost:8200", api_key="key") as client:
    result = client.execute_cypher("MATCH (n) RETURN count(n)")

# Async variant — identical API, all methods are coroutines
from iris_vector_graph.sdk import AsyncIVGClient

async with AsyncIVGClient("http://localhost:8200", api_key="key") as client:
    result = await client.execute_cypher("MATCH (n) RETURN count(n)")
```

### SDK Design Decisions (from Neo4j/ArangoDB/TigerGraph comparison)

**1. `IVGRecord` — dict-style row access (from Neo4j `Record`)**

Every major graph DB SDK supports `row["column_name"]` access. IVG rows are plain lists today, requiring fragile positional `row[0]`. The SDK wraps rows in `IVGRecord`:

```python
class IVGRecord:
    def __getitem__(self, key):
        if isinstance(key, int): return self._values[key]
        return self._values[self._keys.index(key)]  # by column name
    def data(self) -> dict: return dict(zip(self._keys, self._values))
    def get(self, key, default=None): ...  # safe access
```

`IVGResult.records` returns `list[IVGRecord]`. `IVGResult.rows` stays as `list[list]` for backward compatibility.

**2. Structured exceptions (from ArangoDB/TigerGraph)**

`result.error` as a string is insufficient for production callers. The SDK raises:

```python
class IVGError(Exception): ...           # base
class IVGClientError(IVGError):          # 4xx: bad params, auth failure
    http_code: int
class IVGServerError(IVGError):          # 5xx: IRIS error, query failed
    http_code: int
    query: str | None
    def is_retryable(self) -> bool:      # True for 500/503, False for 400
        return self.http_code >= 500
```

`execute_cypher()` raises `IVGServerError` if `result.error` is set. Never returns a result with a non-null error field.

**3. Retry on transient failures (from Neo4j managed transactions, TigerGraph 401 refresh)**

The SDK retries automatically for:
- `503/502` — server starting up (critical for Docker compose startup race)
- `500` — transient IRIS error  
- `ConnectionError/Timeout` — network blip

Strategy: 3 attempts, exponential backoff (0.5s, 1s, 2s). 4xx errors are never retried.

**4. Lazy connection — explicit `ping()`**

`IVGClient(url, api_key=)` creates no HTTP connection. First query establishes the connection via the underlying `httpx.Client` pool. `client.ping()` explicitly tests connectivity and returns server info.

**5. Async parity — `AsyncIVGClient`**

Mirrors `IVGClient` exactly. Same method names, all return coroutines. Uses `httpx.AsyncClient`. Switch by changing one import — identical downstream code.

**IVGResult JSON wire format** (already defined by `cypher_api.py`):
```json
{"columns": ["node_id"], "rows": [["mesh:D003924"]], "error": null, "metadata": {...}}
```

The SDK deserializes this into the same `IVGResult` dataclass used internally — so code that works with the embedded engine works unchanged with the SDK, including via `.records` for dict-style access.

---

## The IVG CLI

```bash
# Install
pip install "iris-vector-graph[cli]"    # adds click + httpx

# Commands
ivg server start --config config.yml
ivg server stop
ivg server status

ivg connect http://localhost:8200       # test connection + print info
ivg query "MATCH (n) RETURN count(n)"  # execute Cypher, print table
ivg query --aql "FOR v IN 1..2 OUTBOUND @s g RETURN v" --bind s=mesh:D003924
ivg load --nodes nodes.csv --edges edges.csv
ivg schema init --namespace IVG        # initialize schema in running server
ivg schema status

# Setup commands (bolt-on installer)
ivg setup --host myiris.com --port 1972  # runs deploy/bolt-on/install.sh logic
ivg setup --docker                        # writes compose.yml, generates key, starts
```

CLI is **query/admin only** — it does not embed the execution engine. All commands go through HTTP to the server. This means the CLI works against any IVG server anywhere, not just a local IRIS.

---

## Namespace Configuration

Default namespace: `IVG`

Rules:
- `install.sh` creates the namespace if it doesn't exist
- `--namespace` flag or `IVG_NAMESPACE` env var overrides the default
- `--use-existing-namespace` flag: skip namespace creation, use whatever exists
- The SQL schema (`Graph_KG.*` tables) is always created in the specified namespace
- If pointing at an existing namespace that already has `Graph_KG.nodes`, `initialize_schema()` is idempotent — no data loss

```bash
# Override to use a specific namespace
ivg setup --namespace GRAPHDB --host localhost

# Use existing namespace (bolt-on, data already there)
ivg setup --use-existing-namespace MYAPP --host localhost
```

---

## Connection Abstraction via `iris-embedded-python-wrapper`

IVG server's connection initialization:

```python
# deploy/server/ivg_server.py

import iris  # iris-embedded-python-wrapper

def get_connection(config: Config):
    mode = config.iris.get("mode", "auto")
    
    if mode == "embedded" or iris.runtime.state.startswith("embedded"):
        # Running inside IRIS: zero-overhead path
        conn = iris.dbapi.connect(mode="embedded", namespace=config.iris.namespace)
    else:
        # External process: native-remote path
        conn = iris.dbapi.connect(
            mode="native",
            hostname=config.iris.host,
            port=config.iris.port,
            namespace=config.iris.namespace,
            username=config.iris.username,
            password=config.iris.password,
        )
    
    return conn
```

This replaces the current split between `EmbeddedConnection()` and `iris.connect()`. The wrapper handles mode detection; IVG just uses `iris.dbapi`.

**No more `EmbeddedConnection` class**: The `embedded.py` module is deprecated in favor of the wrapper. Existing code using `EmbeddedConnection` continues to work (kept for one major version), but new code uses `iris.dbapi.connect(mode="embedded")`.

---

## File Changes

### New files

| Path | Description |
|------|-------------|
| `deploy/README.md` | Decision tree: which setup path for your situation |
| `deploy/docker/compose.yml` | Fresh IRIS + IVG server |
| `deploy/docker/compose.dev.yml` | + demo data loader, Jupyter |
| `deploy/docker/cpf/merge.conf` | IRIS CPF: password pre-config, IVG namespace |
| `deploy/bolt-on/install.sh` | Bolt-on installer script |
| `deploy/bolt-on/create_roles.sql` | Minimal IRIS user for IVG namespace |
| `deploy/bolt-on/README.md` | Step-by-step for existing IRIS |
| `deploy/server/ivg_server.py` | IVG server entry point |
| `deploy/server/config.yml.example` | Configuration template |
| `deploy/server/auth/api_key.py` | API key middleware |
| `deploy/server/auth/jwt.py` | JWT middleware (for AI Hub integration) |
| `iris_vector_graph/sdk.py` | Thin HTTP client (`IVGClient`, `AsyncIVGClient`, exception hierarchy) |
| `iris_vector_graph/cli.py` | Click CLI entry point |
| `iris_vector_graph/result.py` | **MODIFY** — add `IVGRecord` with dict+positional access; add `IVGResult.records` property |

### Modified files

| Path | Change |
|------|--------|
| `pyproject.toml` | Add `[full]` extra: `iris-embedded-python-wrapper`; add `[cli]` extra: `click`, `httpx`, `tabulate` |
| `iris_vector_graph/__init__.py` | Export `IVGClient` from `sdk.py` |
| `iris_vector_graph/engine.py` | Accept `iris.dbapi` connections natively; deprecate `EmbeddedConnection` direct use |
| `iris_vector_graph/embedded.py` | Deprecation notice; thin wrapper over `iris-embedded-python-wrapper` |

### Moved files

| From | To | Reason |
|------|----|--------|
| `docker-compose.yml` (root) | `deploy/docker/compose.yml` | Canonical location |
| `docker/enterprise/docker-compose.yml` | `deploy/docker/compose.enterprise.yml` | Consistent structure |

---

## User Stories

### US1 — New user, 5 minutes to running (P0)

```bash
git clone https://github.com/intersystems-community/iris-vector-graph
cd iris-vector-graph/deploy
cp docker/compose.yml .
export IVG_API_KEY=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
docker compose up -d
# → IVG running at http://localhost:8200, API key in shell
```

### US2 — Existing IRIS, bolt-on (P0)

```bash
pip install "iris-vector-graph[cli]"
ivg setup --host myiris.company.com --port 1972 --namespace IVG
# prompts for admin password, creates user, namespace, compiles classes
# outputs: ivg-server --config ./ivg-config.yml
```

### US3 — SDK user, no IRIS knowledge needed (P0)

```python
pip install iris-vector-graph    # no intersystems-irispython required
from iris_vector_graph.sdk import IVGClient
client = IVGClient("http://my-ivg-server:8200", api_key="...")
result = client.execute_cypher("MATCH (n) RETURN count(n) AS c")
```

### US4 — CLI query (P1)

```bash
ivg connect http://localhost:8200 --api-key $IVG_API_KEY
ivg query "MATCH (a)-[*1..3]->(b) WHERE a.node_id = 'mesh:D003924' RETURN b.node_id"
# ┌──────────────────────┐
# │ node_id              │
# ├──────────────────────┤
# │ mesh:D001249         │
# │ mesh:D006973         │
# └──────────────────────┘
# 2 rows in 3.2ms
```

### US5 — Security: leaked API key is limited blast radius (P0)

An attacker with the API key can query `Graph_KG.*` in the IVG namespace only. They cannot: access other IRIS namespaces, modify schema, read `%SYS`, or execute arbitrary ObjectScript.

### US6 — Existing namespace with data (P1)

```bash
ivg setup --host localhost --port 19720 --use-existing-namespace USER
# detects Graph_KG.nodes exists, skips CREATE TABLE, starts server
# schema status: "existing schema detected, 8904 nodes, 31000 edges"
```

---

## Open Questions

1. **`iris-embedded-python-wrapper` version pin**: The wrapper is authored by Guillaume Rongier and is MIT licensed. It requires `intersystems-irispython >= 5.0.0`. Should IVG require the wrapper as a hard dependency in the base package, or only in `[full]`? Recommendation: `[full]` only — the wrapper is optional for pure-SDK users who only need `iris_vector_graph.sdk`.

2. **CPF merge for namespace creation**: The bolt-on installer needs to create a namespace. This can be done via: (a) Management Portal API calls, (b) `iris session` ObjectScript, or (c) the `%SYS.Namespace` Python API via embedded-local mode. Option (c) is cleanest for automation but requires admin credentials and embedded-local mode availability.

3. **JWT mode for AI Hub**: The spec 031 MCP server uses `%AI.Policy.Authorization` for Bearer token validation. The `deploy/server/auth/jwt.py` should be compatible with the same JWT format so that AI Hub agents can hit IVG directly with their session token.

---

## SDK Comparison: IVG vs Established Graph DB SDKs

*Benchmarked against Neo4j 6.2 (neo4j-driver), python-arango 8.3.2, pyTigerGraph, Memgraph gqlalchemy.*

| Feature | Neo4j | ArangoDB | TigerGraph | Memgraph | **IVG SDK (spec 160)** |
|---------|-------|----------|-----------|---------|----------------------|
| Single client model | ✅ | ✅ | ✅ | ✅ | ✅ |
| Context manager | ✅ | ❌ | ❌ | ❌ | ✅ |
| Async support | ✅ first-class | Separate pkg | ✅ | ❌ | ✅ `AsyncIVGClient` |
| Dict-style row access | ✅ `r["name"]` | ✅ `doc["name"]` | ✅ `doc["name"]` | ❌ tuples | ✅ `r.records` → `IVGRecord` |
| Structured exceptions | ✅ `Neo4jError` | ✅ hierarchy | ✅ | ❌ | ✅ `IVGError` hierarchy |
| Retry on transient | ✅ 30s window | ❌ | ✅ on 401 | ❌ | ✅ 3× exponential backoff |
| Lazy connect | ✅ | Eager | Lazy | Eager | ✅ lazy + `ping()` |
| No native driver required | ❌ Bolt protocol | ❌ needs server | ❌ | ❌ | ✅ pure HTTP + `httpx` |
| AQL / proprietary query | N/A | ✅ AQL | ✅ GSQL | ❌ | ✅ `execute_aql()` |
| Namespace per query | ✅ `database_=` | ✅ `client.db()` | Fixed | Fixed | Server-side config |
| Bulk load | ❌ | ✅ batch import | ✅ | ❌ | ✅ `load_ndjson()` |

**Where IVG leads**: no native driver installation, AQL support alongside Cypher, lazy connect with `ping()`, consistent `AsyncIVGClient` parity.

**Where IVG matches**: context manager, structured exceptions, retry, dict-style row access via `IVGRecord`.

**Conscious tradeoffs**:
- Namespace is server-side config, not per-query `database_=` parameter — simpler for typical single-namespace IVG deployments; add per-query override in a future spec if needed
- No Session/Transaction API in the SDK — the server handles transactions; SDK users get atomic single queries; if a user needs multi-statement transactions, they use the Bolt protocol directly (already supported by `bolt_server.py`)
