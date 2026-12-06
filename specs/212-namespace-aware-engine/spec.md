# Feature Specification: Namespace-Aware IVG Engine

**Feature Branch**: `212-namespace-aware-engine`
**Created**: 2026-09-03
**Status**: Draft

## Clarifications

### Session 2026-09-03

- Q: How should `NamespaceMismatchWarning` be surfaced — log only, optional raise, or always raise? → A: `logging.warning` always + optional hard raise via `IVG_STRICT_NAMESPACE=1` env var.
- Q: When `IRISConfig.namespace` and the live connection's namespace diverge, which is authoritative? → A: `IRISConfig.namespace` is authoritative; divergence from live connection triggers the same warning mechanism as FR-001.
- Q: How does FR-001 detect whether `^KG` globals are accessible in the current namespace? → A: `$Data(^KG)` probe — single round trip, directly tests global accessibility without CPF introspection.

## Overview

In InterSystems IRIS, a namespace is a full storage-address boundary — globals,
classes, and callout handles written in one namespace are invisible in another.
The current IVG engine assumes all connections land in `USER` and makes no
attempt to verify or enforce this. Silent misbehavior results: wrong globals are
read, Arno acceleration degrades without warning, and multi-tenant deployments
that connect to non-`USER` namespaces see empty graphs.

This spec adds namespace awareness to `IRISGraphEngine` and its supporting
layers so that misconfiguration is surfaced immediately rather than silently
degraded.

## User Scenarios & Testing

### User Story 1 — Engine rejects misconfigured namespace at startup (Priority: P1)

A developer deploys IVG against an IRIS instance where the default namespace is
not `USER` (common in HealthShare and ensemble deployments). Currently the engine
connects silently and returns empty results. After this change, the engine emits
a loud, actionable warning on first use that names the namespace mismatch and
tells the developer how to fix it.

**Why this priority**: Silent empty-result failures are the hardest bugs to
diagnose in production. An early loud failure with a fix hint costs seconds;
debugging a silent namespace mismatch costs hours.

**Independent Test**: Connect `IRISGraphEngine` to a container with default
namespace set to something other than `USER` (no global mapping configured).
Call any engine method. Verify a `NamespaceMismatchWarning` (or equivalent) is
raised/logged with the actual namespace name and fix instructions.

**Acceptance Scenarios**:

1. **Given** an engine connected to namespace `HSANALYTICS` with no `^KG`
   mapping, **When** any graph operation is called, **Then** the engine logs a
   `WARNING`-level message naming the namespace and the expected one; if
   `IVG_STRICT_NAMESPACE=1` is set, additionally raises `NamespaceMismatchWarning`.
2. **Given** an engine connected to namespace `USER` (the default), **When** any
   graph operation is called, **Then** no warning is emitted.
3. **Given** an engine connected to a non-`USER` namespace but with `^KG`
   explicitly mapped to `IRISLOCALDATA`, **When** any graph operation is called,
   **Then** no warning is emitted (mapping satisfies the requirement).

---

### User Story 2 — Arno acceleration probe includes class-existence check (Priority: P1)

When `_detect_arno` runs in a namespace where `Graph.KG.ArnoAccel` is not
compiled, it currently falls through a silent `except: pass` and marks Arno
unavailable with no diagnostic. After this change, the probe explicitly checks
whether the class exists in the current namespace before attempting to call it,
and logs a distinguishable message: "Arno class not found in namespace X" vs
"Arno load failed" vs "Arno unavailable (disabled by env)".

**Why this priority**: Same urgency as US1 — Arno silently off is indistinguishable
from Arno failing to load, which makes debugging impossible. Fixing the probe
also prevents the `<CLASS DOES NOT EXIST>` error from being swallowed in
production.

**Independent Test**: Run `_detect_arno` against a namespace where
`Graph.KG.ArnoAccel` is not compiled. Verify the log output contains the
class-not-found message (not a generic fallback message).

**Acceptance Scenarios**:

1. **Given** a connection in namespace `USER` with `Graph.KG.ArnoAccel`
   compiled, **When** `_detect_arno` runs, **Then** it proceeds to `IsAvailable()`
   normally.
2. **Given** a connection in a namespace without `Graph.KG.ArnoAccel`,
   **When** `_detect_arno` runs, **Then** it logs "Arno class not found in
   namespace [name]" and returns false without attempting any `$ZF` call.
3. **Given** `IVG_DISABLE_ARNO=1`, **When** `_detect_arno` runs, **Then** it
   returns false with no IRIS calls (existing behaviour preserved).

---

### User Story 3 — Engine exposes namespace as an observable property (Priority: P2)

A caller (test fixture, bridge, health-check endpoint) can read
`engine.namespace` to confirm which IRIS namespace the engine is operating in,
without querying IRIS directly.

**Why this priority**: Enables the namespace consistency check in US4 and makes
test assertions straightforward. Low implementation cost.

**Independent Test**: Instantiate `IRISGraphEngine` against the enterprise
container. Assert `engine.namespace == "USER"`. No IRIS call should be made
after construction.

**Acceptance Scenarios**:

1. **Given** an engine constructed with default config, **When** `engine.namespace`
   is read, **Then** it returns the namespace string from `IRISConfig` (or derived
   from the live connection).
2. **Given** an engine constructed with `namespace="HSANALYTICS"`,
   **When** `engine.namespace` is read, **Then** it returns `"HSANALYTICS"`.

---

### User Story 4 — Namespace consistency guard between engine and vector store (Priority: P2)

When `IRISGraphRAGBridge` (or any caller) constructs an engine and a vector
store pointing at the same IRIS instance but different namespaces, the bridge
raises an error at construction time rather than allowing silent cross-namespace
read/write asymmetry. This prevents the class of bug where `index_node` writes
to `RAG.SourceDocuments` in namespace A and `delete_node` deletes from
namespace B.

**Why this priority**: Directly addresses the ranking-pollution / flaky-test
root cause described in the enhancement request. Without this guard, spec 211's
`delete_node` can still miss documents if namespaces diverge.

**Independent Test**: Construct an engine with `namespace="USER"` and a vector
store with `namespace="HSANALYTICS"`. Verify construction raises
`NamespaceConsistencyError`.

**Acceptance Scenarios**:

1. **Given** engine and vector store both in `USER`, **When** bridge is
   constructed, **Then** no error.
2. **Given** engine in `USER`, vector store in `HSANALYTICS`, **When** bridge is
   constructed, **Then** `NamespaceConsistencyError` is raised with both
   namespace names in the message.
3. **Given** engine and vector store both in `HSANALYTICS`, **When** bridge is
   constructed, **Then** no error (consistent non-default namespaces are valid).

---

### User Story 5 — Deployment documentation covers namespace requirements (Priority: P3)

A developer deploying IVG against a non-`USER` namespace can find clear
instructions in the README covering: what globals need mapping, how to add
the mapping in the CPF file, and how to set `IRISConfig(namespace=...)` to
match.

**Why this priority**: Prevents the silent failure class entirely for new
deployments. Low-cost relative to the debugging time it saves.

**Independent Test**: README contains a "Non-USER namespace deployment" section
with a worked CPF mapping example and the `IRISConfig` parameter name.

**Acceptance Scenarios**:

1. **Given** a developer connecting to namespace `HSCUSTOM`, **When** they
   follow the README instructions, **Then** the engine operates correctly with no
   warnings.

---

### Edge Cases

- Namespace exists but `^KG` globals are mapped from a different database —
  `$Data(^KG)` returns non-zero, probe passes, no warning emitted.
- Connection drops and reconnects to a different namespace mid-session — the
  namespace property and warning should re-evaluate on reconnect, not cache
  stale state.
- `IRISConfig` specifies a namespace that doesn't exist on the server — engine
  should surface a clear connection error, not a namespace mismatch warning.
- `IRISConfig.namespace` is `"USER"` but the DBAPI connection string was opened
  against `HSANALYTICS` — engine detects divergence on first use and warns;
  `IRISConfig.namespace` remains authoritative for the probe and property.
- `IVG_DISABLE_ARNO=1` set — class-existence probe must not run (existing
  short-circuit preserved).
- `Graph.KG.ArnoAccel` compiled in namespace A, connection is in namespace B
  with a routine mapping — probe must not warn (class exists via mapping).

## Requirements

### Functional Requirements

| ID | Requirement |
|----|-------------|
| FR-001 | Engine MUST verify on first use that `^KG` is accessible in the current namespace using a `$Data(^KG)` probe. If the probe returns 0 (global absent), emit `logging.warning` with the actual namespace, the expected namespace, and a fix hint. If `IVG_STRICT_NAMESPACE=1` is set, additionally raise `NamespaceMismatchWarning` (a `Warning` subclass). |
| FR-002 | `IRISConfig` MUST accept an explicit `namespace` parameter (string). Default: `"USER"`. This value is authoritative — it is what the engine asserts the connection should be in. |
| FR-003 | `IRISGraphEngine` MUST expose a `namespace` property returning `IRISConfig.namespace` (no live IRIS call). On first use the engine MUST verify the live connection's namespace matches `IRISConfig.namespace`; divergence triggers the FR-001 warning mechanism. |
| FR-004 | `_detect_arno` MUST check whether `Graph.KG.ArnoAccel` exists in the current namespace before attempting any callout. If absent, log a distinguishable "class not found in namespace [name]" message and return false. |
| FR-005 | Any bridge or caller that holds both an `IRISGraphEngine` and an `IRISVectorStore` MUST assert at construction time that both are configured for the same namespace. Mismatched namespaces MUST raise `NamespaceConsistencyError`. |
| FR-006 | `NamespaceMismatchWarning` and `NamespaceConsistencyError` MUST include: the actual namespace, the expected namespace, and a one-line fix hint. |
| FR-007 | The namespace probe MUST be suppressible via `IVG_IGNORE_NAMESPACE_CHECK=1` (skips probe entirely). `IVG_STRICT_NAMESPACE=1` upgrades the warning to a raised exception. The two env vars are mutually exclusive; `IVG_IGNORE_NAMESPACE_CHECK=1` takes precedence. |
| FR-008 | README MUST contain a "Non-USER namespace deployment" section covering CPF global mapping and `IRISConfig(namespace=...)` usage. |

### Key Entities

- **`IRISConfig`**: Engine configuration object. Gains `namespace: str` field.
- **`IRISGraphEngine`**: Core engine. Gains `namespace` property and namespace
  probe on first use.
- **`NamespaceMismatchWarning`**: New warning type — emitted when namespace
  probe fails.
- **`NamespaceConsistencyError`**: New exception — raised when engine and vector
  store namespaces diverge.

## Success Criteria

### Measurable Outcomes

- **SC-001**: A developer connecting to a misconfigured namespace sees a
  warning within the first engine call — zero silent empty-result failures from
  namespace mismatch in standard deployments.
- **SC-002**: `_detect_arno` log output unambiguously distinguishes "class not
  found in namespace" from "load failed" from "disabled by env" — 3 distinct
  log messages, 0 silent fallbacks.
- **SC-003**: All existing tests pass unchanged — the namespace default of
  `"USER"` means no behaviour change for current single-namespace deployments.
- **SC-004**: Bridge construction with mismatched namespaces fails in under
  100ms with an error that names both namespaces.
- **SC-005**: README namespace section sufficient for a developer to configure a
  non-`USER` deployment without filing a support ticket.

## Assumptions

- Default namespace for all current containers (`ivg-iris`, `ivg-iris-enterprise`)
  is `USER`. No behaviour change for existing tests.
- CPF global mapping is the recommended mechanism for non-`USER` deployments;
  this spec does not automate CPF editing.
- Spec 211 (`IRISGraphRAGPipeline.delete_node`) ships independently; this spec's
  namespace consistency guard (FR-005) applies to the bridge regardless of
  whether 211 has shipped.
- `IVG_IGNORE_NAMESPACE_CHECK=1` escape hatch covers HealthShare deployments
  where namespace routing is managed externally by the platform.

## Dependencies

- Spec 211 (`IRISGraphRAGPipeline.delete_node`, iris-vector-rag) — not a
  blocker, but FR-005's consistency guard is most useful once 211's unified
  `delete_node` exists.
- Enterprise container (`ivg-iris-enterprise`) for multi-namespace integration
  tests — requires creating a second namespace in the container for US1/US2
  test scenarios.
