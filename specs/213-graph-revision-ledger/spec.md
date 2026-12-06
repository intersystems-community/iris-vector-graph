<!-- markdownlint-disable MD013 -->

# Feature Specification: Immutable Graph Revision Ledger and Atomic Changesets

**Feature Branch**: `213-graph-revision-ledger`
**Created**: 2026-09-05
**Status**: Draft
**Input**: User description: "Create an opt-in immutable revision ledger for IVG's structural/governed graph. A caller must be able to submit a collection of related graph mutations as one atomic changeset, producing one immutable revision. The current graph remains the default materialized view and all existing non-versioned reads remain backward compatible. This feature establishes transaction-time history, semantically distinct from the existing temporal property graph whose timestamps represent event or observation time."

## Overview

IVG today is a strong substrate for versioning but is not a versioned graph. The
structural graph (nodes, labels, node properties, relationships, relationship
qualifiers, named-graph membership) is mutable current state. Deletion destroys
facts. No revision, parent, head, changeset, diff, or reconstruction exists. The
temporal property graph records **event time** ("at timestamp T, A called B");
nothing records **transaction time** ("revision R recorded that the governed
graph now asserts X, replacing Y, made by actor A from source S").

This feature adds an opt-in **revision ledger** over the structural graph:

- A caller submits a **changeset** (an ordered collection of structural
  mutations) that is applied **atomically** and produces exactly one immutable
  **revision**.
- The **head** is the most recent revision. Callers may pass `expected_head`
  for optimistic concurrency and an **idempotency key** for safe retry.
- Revisions carry actor, actor type, system-assigned commit time, optional
  message, source/provenance, and correlation identifiers.
- History is enumerable in deterministic commit order; any revision and its
  ordered mutation records can be retrieved; any two revisions can be diffed
  deterministically; the structural graph can be reconstructed at any revision;
  and the materialized current view can be verified against replay.
- Existing non-versioned read and write APIs continue to work unchanged.

### Terminology

| Term               | Meaning in this specification                                                                                                                                                                                      |
| ------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Structural graph   | Nodes, labels, node properties, structural relationships (including named-graph membership), and relationship qualifiers. This is the **governed** state the ledger versions.                                      |
| Materialized view  | The current structural graph as seen by all existing read paths (SQL, Cypher, traversal). Remains the default view.                                                                                                |
| Changeset          | A caller-submitted, ordered list of mutation operations plus commit metadata. Applied all-or-nothing.                                                                                                              |
| Revision           | The immutable record produced by a successful changeset: identifier, parent, sequence position, metadata, and ordered mutation records.                                                                            |
| Head               | The most recent revision of a ledger.                                                                                                                                                                              |
| Genesis            | The first revision of a ledger. Has no parent. Describes the structural state at the moment the ledger was enabled.                                                                                                |
| Mutation record    | One recorded, fully-resolved structural change inside a revision (e.g. "set property `name` on node `n1` from `A` to `B`").                                                                                        |
| Transaction time   | When the ledger recorded a change. System-assigned. Distinct from event time.                                                                                                                                      |
| Event time         | The `ts` on temporal edges in the existing temporal property graph. Caller-supplied observation time. Not changed by this feature.                                                                                 |
| Statement identity | A stable, ledger-assigned identifier for a structural relationship that survives qualifier changes, snapshot/restore, and replay, and is never reused after deletion.                                              |
| Derived index      | Any acceleration structure rebuilt from canonical state (adjacency globals, interned adjacency, degree counters, 2-hop stats, embeddings, text and vector indexes). Never canonical history.                       |
| Unrecorded write   | A structural mutation made through a non-ledger path (legacy Python API, Cypher DML, bulk loader, raw SQL) while a ledger is enabled. Permitted by default; detectable by verification; rejectable in strict mode. |

## Clarifications

### Session 2026-09-05

Resolved from codebase inspection (no user questions were required). Each item
corrects or sharpens a premise in the feature brief; see **Assumptions** for
the underlying evidence.

- Q: Does IVG have any atomic multi-entity write today? → A: Partially. One Cypher
  statement (all clauses, UNWIND/FOREACH expansions, and RETURN) executes as one
  SQL transaction through a single store method; the Python `create_node` wraps
  its three table writes in a transaction; the server-side bulk ingest methods
  use IRIS transactions. None of these spans canonical SQL rows **and**
  adjacency globals, none produces a revision, and in embedded-Python mode the
  transaction control statements are no-ops. The brief's "no atomic changeset
  exists" is therefore correct for the feature's purpose but overstated as a
  description of the code.
- Q: What is relationship identity today? → A: Logical identity is
  `(source, type, target, graph)`, enforced UNIQUE. Parallel relationships with
  the same four-tuple are impossible. A surrogate integer `edge_id` exists but
  is regenerated on snapshot restore, is not exposed through Cypher `id()`, and
  is fabricated as a hash by the Bolt server. Qualifiers are a JSON blob on the
  relationship row. → **Decision**: the ledger assigns every relationship it
  creates a **statement identity** independent of the storage surrogate (see
  FR-030 to FR-034). Parallel relationships remain unsupported in this release.
- Q: Should legacy (non-ledger) writes be blocked once a ledger is enabled? → A:
  No, by default. Backward compatibility is constitutional. Legacy writes remain
  permitted and are **not** recorded. Replay verification (US9) detects and
  reports the resulting divergence and classifies it as "unrecorded writes"
  rather than ledger corruption. A **strict mode** that rejects non-ledger
  structural mutations is provided as an opt-in.
- Q: What does genesis contain when a ledger is enabled on a graph that already
  has content? → A: Genesis fully describes the structural state at adoption
  time as mutation records, so replay from an empty graph through genesis
  reproduces that state. Adoption of an empty graph produces an empty genesis.
- Q: What are the incident-relationship semantics of a node delete inside a
  changeset? → A: Two explicit modes. **Strict** (default): the operation fails,
  and therefore the whole changeset fails, if the node has incident
  relationships at the point the operation is applied. **Detach**: incident
  relationships are deleted first and every such deletion is materialized as
  its own ordered mutation record within the same revision, so history is
  complete without inference. This mirrors the existing Cypher `DELETE` versus
  `DETACH DELETE` contract.
- Q: Are derived indexes part of the atomic unit? → A: The **observable**
  materialized view is. After a successful commit, every existing read path
  (SQL tables, Cypher, adjacency-based traversal) reflects the changeset; after
  a failed or stale commit, none does. The ledger MUST NOT treat adjacency
  globals or interned indexes as canonical history, and MUST keep the
  existing derived-index staleness signal at least as accurate as today.
- Q: Are Cypher write clauses routed through the ledger? → A: Not in this
  release. Cypher DML is an unrecorded write path under the default mode. All
  Cypher DML already funnels through one store method with the full ordered
  statement list, which is a clean future hook. Version-aware Cypher is an
  explicit extension point.
- Q: What is the default reconstruction size bound? → A: 250,000 entities
  (nodes plus relationships), configurable per ledger. Above the bound the
  call is refused unless the caller requests streaming.
- Q: What time zone and precision does the commit timestamp use? → A: UTC with
  millisecond precision, assigned at serialization time. Ordering is by
  sequence position; the timestamp is informational.
- Q: Can a ledger be disabled? → A: Yes. Disabling stops recording; history
  and head stay readable; commits are rejected. Re-enabling creates an adoption
  revision capturing changes made while disabled. Dropping a ledger and its
  history is out of scope.
- Q: What observability does the ledger provide? → A: One structured log line
  per commit outcome; ledger counters in the existing engine status report; a
  queryable in-database statistics view (the PostgreSQL `pg_stat` and Neo4j
  `db.stats` pattern); and a metrics-exporter hook so counters can be published
  through the instance's existing Prometheus-style monitoring endpoint.
- Q: Is actor identity verified? → A: No. Actor identifier and type are
  caller-asserted and unverified in this release. The database connection user
  is recorded alongside as system-observed context. Authorization and policy
  enforcement remain an extension point.
- Q: How is the structural row written by a temporal insert with a named graph
  classified? → A: As an unrecorded structural write. Verification reports it.
  Strict mode does not reject the temporal insert, but on a strict ledger the
  structural mirror is suppressed so no unrecorded row is produced; temporal
  globals are written as before.
- Q: Is relationship weight governed state? → A: Yes, as the qualifier key
  `weight`. It is set and recorded like any qualifier; the adjacency value is a
  derived projection. A weight written only through the legacy adjacency-only
  API is not governed and not recorded.
- Q: How are the reserved pseudo-properties `id` and `__graph` treated? → A:
  Reserved and excluded. A documented reserved-property list is never
  recorded, never diffed, and ignored by verification; callers may not set
  reserved names in a changeset. `__graph` rows continue to exist for legacy
  callers and are simply invisible to the ledger.
- Q: How does a diff present a node deleted and re-created with the same
  identifier inside the range? → A: Lifecycle-aware. The diff shows a node
  deletion and a node creation even if attributes are identical, mirroring the
  relationship rule in FR-029. Net-change collapsing applies only to attribute
  values within one lifecycle.
- Q: How are property and qualifier values compared for diff and
  verification? → A: Exact stored-representation equality. The ledger records
  a value exactly as the canonical store holds it; no type inference or
  normalization is applied. Type fidelity of stored values is unchanged from
  today and out of scope.
- Q: What is the default changeset size limit, and does it bind genesis and
  adoption? → A: 50,000 operations by default, configurable per ledger.
  Genesis and adoption revisions are system-generated and exempt.
- Q: How do relationships the ledger did not create obtain a statement
  identity? → A: Genesis assigns an identity to every relationship that exists
  at adoption; an adoption revision (FR-039) assigns identities to
  relationships that arrived as unrecorded writes. Until adopted, an
  unrecorded relationship has no identity and is addressable by tuple only.
- Q: What do the upsert operations do to attributes the caller did not supply?
  → A: Merge. Upsert sets the supplied labels, properties, or qualifiers and
  leaves unmentioned ones untouched. Removal is always an explicit remove or
  replace-all operation, so every removal appears as its own mutation record.
- Q: Which fields form the idempotency payload fingerprint? → A: The ordered
  operations plus actor identifier and actor type. Message, source/provenance,
  correlation identifier, and `expected_head` are excluded, so a retrying
  client may regenerate those without triggering a reuse conflict.
- Q: What target may a reconstruction be materialized into, given nodes have no
  graph dimension today? → A: A read-only logical result, plus export to a file
  in the existing snapshot format. No in-database materialization in this
  release. Materializing into a named graph requires a node graph dimension,
  which is a cross-cutting schema change (every foreign key, the Cypher
  translator, adjacency and interned indexes) and is deferred to a follow-on
  spec (214, named graphs for nodes) that will use 213's reconstruction output
  as a driving story.
- Q: How does the ledger relate to the temporal property graph? → A: It does
  not touch it. Temporal edges, aggregate buckets, raw retention, label-set
  interning, and the temporal adjacency shadow are unchanged and unversioned.
  Transaction time never reuses the event-time `ts`.

## User Scenarios & Testing _(mandatory)_

### User Story 1 - Atomic Multi-Operation Commit and Head (Priority: P1)

An ingestion process updates an operational graph (for example, an equipment
dependency map) by creating several nodes, labelling them, setting properties,
and creating relationships between them, all as one logical update. It wants the
whole update to land as one revision and to learn the new head identifier so it
can report exactly what it wrote.

**Why this priority**: This is the primitive everything else depends on. Without
an atomic commit producing a revision there is no ledger.

**Independent Test**: Enable the ledger on an empty graph, commit one changeset
with at least one of every supported operation type, then read the head and the
current graph. Delivers a working commit→head loop with no other story.

**Acceptance Scenarios**:

1. **Given** a graph with the ledger enabled and head `H0`, **When** a caller
   commits a changeset containing create-node, add-label, set-property,
   create-relationship, and set-qualifier operations with actor `ingest:etl-42`
   of type `ingest`, **Then** exactly one new revision `H1` is created whose
   parent is `H0`, the head becomes `H1`, and every operation is visible in the
   materialized view through existing SQL, Cypher, and traversal reads.
2. **Given** the commit in scenario 1 succeeded, **When** the caller reads the
   head, **Then** it receives `H1`'s immutable identifier, its parent `H0`, its
   sequence position, and its metadata (actor, actor type, system-assigned
   commit timestamp, message, source, correlation ID).
3. **Given** a ledger-enabled graph, **When** a caller reads the head before any
   changeset has been committed, **Then** it receives the genesis revision.
4. **Given** a graph that already contains structural content, **When** the
   ledger is enabled, **Then** a genesis revision is created whose mutation
   records fully describe the pre-existing structural graph, and the
   materialized view is unchanged.
5. **Given** a committed revision, **When** any caller attempts to modify its
   metadata or mutation records through any public interface, **Then** the
   attempt is rejected and the revision is unchanged.

---

### User Story 2 - Rollback After a Failed Operation (Priority: P1)

An operator submits a changeset in which one operation is invalid (for example,
it creates a relationship whose target node does not exist and is not created
earlier in the same changeset). The operator needs certainty that nothing from
that changeset landed and that no revision was recorded.

**Why this priority**: Partial application is the failure mode that makes
history untrustworthy. It must be impossible.

**Independent Test**: Commit a changeset whose fifth of eight operations is
invalid; assert head, history, materialized view, and derived-index staleness
signal are identical to before.

**Acceptance Scenarios**:

1. **Given** head `H1` and a changeset of eight operations where operation 5
   references a nonexistent node, **When** the caller commits, **Then** the
   commit is rejected with an error naming the failing operation index and
   reason, the head remains `H1`, no revision is added, and none of operations
   1 through 4 is visible in the materialized view.
2. **Given** a changeset that would violate a uniqueness rule (creating a
   relationship whose `(source, type, target, graph)` already exists live),
   **When** committed, **Then** the whole changeset is rejected, not silently
   deduplicated, and the error identifies the offending operation.
3. **Given** a changeset that fails during commit, **When** the caller inspects
   the derived-index staleness signal, **Then** it is unchanged from before the
   attempt.
4. **Given** the ledger is running in embedded-Python execution mode, **When** a
   changeset fails mid-application, **Then** the outcome is identical to
   scenario 1. If the execution mode cannot guarantee atomicity, the commit
   MUST be refused before any operation is applied rather than risk partial
   application.

---

### User Story 3 - Two Writers with the Same `expected_head` (Priority: P1)

Two agents read head `H5`, each computes an update, and each commits with
`expected_head = H5`. Exactly one must win. The loser must learn it was stale
without having changed anything, so it can re-read and retry.

**Why this priority**: Competing agents and humans on a shared operational
graph is the primary user scenario. Lost updates are unacceptable.

**Independent Test**: Run two (and then eight) concurrent committers against the
same head; assert exactly one success per contested head, no lost updates, and a
contiguous sequence.

**Acceptance Scenarios**:

1. **Given** head `H5` and writers A and B both holding `expected_head = H5`,
   **When** both commit concurrently, **Then** exactly one commit succeeds
   producing `H6` with parent `H5`, and the other is rejected with a stale-head
   error that reports the current head, without any of its operations being
   applied and without creating a revision.
2. **Given** eight concurrent writers each performing fifty commits against
   whatever head they last observed, **When** all finish, **Then** the ledger
   contains exactly one revision per successful commit, sequence positions are
   contiguous with no gaps or duplicates, every revision's parent is the
   revision immediately preceding it, and the materialized view equals replay
   of the history.
3. **Given** a writer that omits `expected_head`, **When** it commits while
   other writers are active, **Then** its commit is serialized after any
   in-flight commit, succeeds, and its parent is whatever head was current at
   serialization time.
4. **Given** a writer supplying an `expected_head` that does not exist in the
   ledger, **When** it commits, **Then** the commit is rejected with an error
   distinguishing "unknown revision" from "stale head".

---

### User Story 4 - Idempotent Retry After Ambiguous Failure (Priority: P1)

A client sends a changeset, the network drops before the response arrives, and
the client cannot tell whether the commit landed. It retries with the same
idempotency key. It must get the original outcome and must not create a second
revision or apply the mutations twice.

**Why this priority**: Every real ingestion pipeline and agent loop retries.
Without idempotency, retries corrupt history.

**Independent Test**: Commit with key `K1`, commit again with `K1` and the same
payload, assert one revision and identical responses; commit with `K1` and a
different payload, assert rejection.

**Acceptance Scenarios**:

1. **Given** a successful commit with idempotency key `K1` that produced
   revision `H7`, **When** the same changeset with key `K1` is committed again,
   **Then** the response is the original outcome (revision `H7`), no new
   revision is created, no mutation is reapplied, and the head is unchanged.
2. **Given** a successful commit with key `K1`, **When** a changeset with key
   `K1` but a different payload is committed, **Then** it is rejected with an
   error distinguishing "idempotency key reused with different content" from
   any other failure, and no revision is created.
3. **Given** a commit with key `K2` that was rejected (stale head or failed
   operation), **When** a changeset with key `K2` is committed again, **Then**
   it is evaluated fresh, because keys bind only on success.
4. **Given** the same key `K3` submitted concurrently by two clients with the
   same payload, **When** both commits race, **Then** exactly one revision is
   created and both clients receive the same outcome.
5. **Given** a revision created with key `K1`, **When** the revision is
   retrieved, **Then** the idempotency key is present in its metadata.

---

### User Story 5 - Existing Non-Versioned APIs Keep Working (Priority: P1)

A downstream application that has never heard of revisions continues to call
the existing node, edge, bulk, snapshot, and Cypher APIs. Nothing about its
behaviour, return values, or performance changes, whether or not a ledger is
enabled on the graph.

**Why this priority**: Compatibility-First is a constitutional principle. The
ledger is opt-in; the default path must be untouched.

**Independent Test**: Run the full existing unit and integration suite with the
ledger disabled (must be identical to baseline) and then with the ledger enabled
on the test graph (existing tests must still pass; new verification must report
unrecorded writes rather than fail).

**Acceptance Scenarios**:

1. **Given** a graph with no ledger enabled, **When** the entire existing test
   suite runs, **Then** results and timings are within the existing baseline
   tolerance and no ledger storage is created.
2. **Given** a ledger-enabled graph in default (non-strict) mode, **When** a
   caller uses a legacy mutation API or a Cypher write clause, **Then** the
   mutation succeeds exactly as before, no revision is created, and a
   subsequent replay verification reports "materialized view diverges from
   replay; classification: unrecorded writes" identifying the affected
   entities.
3. **Given** a ledger-enabled graph in strict mode, **When** a caller uses a
   legacy structural mutation API or Cypher write clause, **Then** the call is
   rejected with an error directing the caller to commit a changeset, and no
   state changes.
4. **Given** a ledger-enabled graph, **When** existing administrative
   operations run (index rebuild, adjacency sync, temporal purge, snapshot save
   and restore), **Then** ledger storage is preserved and, after snapshot
   restore, history and head are intact and consistent with the restored
   structural state.

---

### User Story 6 - Enumerate History and Retrieve a Revision (Priority: P2)

An auditor lists all revisions in commit order, filters by actor or time range,
opens one revision, and reads its ordered mutation records to see exactly what
changed, who changed it, and why.

**Why this priority**: History is the first read capability over the ledger
and is required by diff, reconstruction, and verification.

**Independent Test**: Commit five changesets with distinct actors and messages;
list history forward and backward with paging; retrieve each revision and
compare its records to what was submitted.

**Acceptance Scenarios**:

1. **Given** revisions `G, H1 … H5`, **When** history is listed, **Then**
   revisions are returned in strictly increasing sequence order with
   identifier, parent, sequence position, and metadata, and the same call
   repeated returns byte-identical results.
2. **Given** the same history, **When** listed with a page size of two and a
   continuation token, **Then** all six revisions are returned exactly once
   across pages with no duplicates or omissions.
3. **Given** the same history, **When** filtered by actor `agent:planner-7`,
   by actor type `human`, or by a commit-time range, **Then** only matching
   revisions are returned, still in sequence order.
4. **Given** revision `H3`, **When** retrieved, **Then** the response includes
   its metadata and its mutation records in the order they were applied, each
   record naming the operation, the target entity (node identifier or
   relationship statement identity), the prior value where applicable, and the
   new value.
5. **Given** a revision identifier that does not exist, **When** retrieved,
   **Then** a not-found error is returned.

---

### User Story 7 - Deterministic Diff Between Two Revisions (Priority: P2)

A reviewer asks "what is different between the graph at `H2` and at `H9`?" and
receives a net, ordered, reproducible list of changes suitable for display,
approval, or automated policy checks.

**Why this priority**: Diff is the primary review and audit surface and the
basis of change subscriptions later.

**Independent Test**: Commit a known sequence; assert `diff(H2, H9)` equals a
hand-computed expected net change; assert `diff(H9, H2)` is its exact inverse;
assert `diff(Hn, Hn)` is empty.

**Acceptance Scenarios**:

1. **Given** revisions `H2` and `H9`, **When** `diff(H2, H9)` is computed twice,
   **Then** both results are identical, ordered by a documented total order
   over (entity kind, entity identity, attribute), and contain the **net**
   change only (a property set and later removed within the range yields no
   entry).
2. **Given** the same revisions, **When** `diff(H9, H2)` is computed, **Then**
   it is the exact inverse of `diff(H2, H9)`.
3. **Given** a relationship deleted at `H4` and a relationship with the same
   `(source, type, target, graph)` created at `H6`, **When** `diff(H3, H7)` is
   computed, **Then** the result shows a deletion of the first statement
   identity and a creation of the second, not "no change".
4. **Given** adjacent revisions `Hn` and `Hn+1`, **When** diffed, **Then** the
   result equals the net effect of `Hn+1`'s mutation records.
5. **Given** any revision `Hn`, **When** `diff(Hn, Hn)` is computed, **Then**
   the result is empty.
6. **Given** node `valve-3` deleted at `H5` and re-created at `H7` with
   identical labels and properties, **When** `diff(H4, H8)` is computed,
   **Then** the result contains a deletion and a creation of `valve-3`, not an
   empty entry.

---

### User Story 8 - Reconstruct the Structural Graph at a Revision (Priority: P2)

An analyst needs the governed graph exactly as it stood at revision `H4`, for
example to reproduce a decision that was made against that state. The result
must not disturb the live head.

**Why this priority**: Reconstruction is the proof that the ledger is a
complete history. It is bounded and foundational, not a query language.

**Independent Test**: Commit a known sequence; reconstruct at genesis, at an
intermediate revision, and at head; compare each to an independently maintained
expected structural graph.

**Acceptance Scenarios**:

1. **Given** a history `G, H1 … H8`, **When** the graph is reconstructed at
   `H4`, **Then** the result contains exactly the nodes, labels, node
   properties, relationships (with statement identities and named-graph
   membership), and qualifiers that were live at `H4`, and neither the head
   nor the materialized view is modified.
2. **Given** the same history, **When** reconstructed at genesis, **Then** the
   result equals the state described by genesis's mutation records.
3. **Given** the same history, **When** reconstructed at head, **Then** the
   result is structurally equal to the materialized view (provided no
   unrecorded writes occurred).
4. **Given** a node deleted at `H5`, **When** reconstructed at `H4` and at
   `H6`, **Then** the node and its then-live incident relationships are present
   at `H4` and absent at `H6`.
5. **Given** a reconstruction whose size exceeds the configured bound (default
   250,000 entities), **When** requested without streaming, **Then** the call
   is refused with an error stating the bound and estimated size; **When**
   requested with streaming, **Then** results are delivered incrementally; it
   never exhausts memory silently.
6. **Given** a request to export a reconstruction to a file, **When**
   performed, **Then** the live head and default view are unchanged, the file
   contains the reconstructed nodes, labels, properties, relationships with
   statement identities and named-graph membership, and qualifiers, and
   importing that file into an empty graph store yields a structural graph
   equal to the reconstruction.

---

### User Story 9 - Verify Materialized View Against Replay (Priority: P2)

An operator runs a verification job that replays history from genesis and
compares the result to the materialized current view, to prove the graph the
system is serving equals the graph the ledger says it should be.

**Why this priority**: This is the integrity check that makes the ledger
trustworthy and that surfaces bypass writes and drift.

**Independent Test**: On a clean ledger the report is "equal"; perform one
legacy write and one raw-SQL write; the report is "diverges" with the affected
entities classified as unrecorded writes.

**Acceptance Scenarios**:

1. **Given** a ledger-enabled graph on which every structural mutation since
   adoption was committed through the ledger, **When** verification runs,
   **Then** it reports equality between replayed head and materialized view.
2. **Given** a graph on which one legacy API write occurred after adoption,
   **When** verification runs, **Then** it reports divergence, lists the
   differing entities, and classifies the cause as unrecorded writes.
3. **Given** verification detects divergence, **When** the caller requests
   adoption of the divergence, **Then** a new revision is committed whose
   mutation records are exactly the divergence, with actor type `system` and a
   message identifying it as an adoption, after which verification reports
   equality.
4. **Given** verification runs on a large graph, **When** it completes,
   **Then** it never modifies head, history, or the materialized view unless
   adoption was explicitly requested.

---

### User Story 10 - Entity Lifecycle History (Priority: P2)

A compliance user follows a single entity through time: a node's property
changes across several revisions, a relationship's qualifiers evolve, a node is
deleted, and the user reconstructs the graph before and after each event.

**Why this priority**: These are the concrete shapes of "history" users will
actually ask for and they exercise identity rules under change and deletion.

**Independent Test**: Drive one node and one relationship through the sequences
below; assert history, diff, and reconstruction agree at every step.

**Acceptance Scenarios**:

1. **Given** node `pump-7` with property `status = "ok"` at `H1`, **When** three
   further changesets set `status` to `"warn"`, `"fault"`, and `"ok"`, **Then**
   retrieving each revision shows the prior and new value, reconstruction at
   each revision shows the correct value, and `diff(H1, H4)` shows no net
   change to `status`.
2. **Given** relationship `pump-7 -[FEEDS]-> tank-2` created at `H2` with
   qualifier `capacity = "100"`, **When** later changesets set `capacity` to
   `"120"`, add qualifier `verified = "true"`, and remove `verified`, **Then**
   the relationship keeps one statement identity throughout, each revision
   records the qualifier change, and reconstruction at each revision shows the
   correct qualifier set.
3. **Given** node `pump-7` with two incident relationships, **When** a
   changeset deletes it in detach mode at `H6`, **Then** revision `H6`
   contains two relationship-delete records followed by one node-delete
   record, reconstruction at `H5` shows all three entities, and reconstruction
   at `H6` shows none of them.
4. **Given** the same node, **When** a changeset deletes it in strict mode
   while it has incident relationships, **Then** the changeset is rejected and
   history is unchanged.
5. **Given** node `pump-7` deleted at `H6`, **When** a later changeset creates
   a node with identifier `pump-7`, **Then** history shows two lifecycles of
   that identifier, and reconstruction at `H6` still shows it absent.

---

### User Story 11 - Coexistence with the Temporal Property Graph (Priority: P3)

An observability workload keeps writing timestamped temporal edges, purging raw
windows, and rolling up aggregates on the same IRIS namespace where a governed
structural graph is versioned. Neither feature disturbs the other.

**Why this priority**: Both features share physical storage. Confusing event
time with transaction time, or letting one feature's maintenance destroy the
other's data, would be a regression in the style of the earlier sync() data
loss.

**Independent Test**: Interleave temporal inserts, raw purges, aggregate purges,
adjacency rebuilds, and ledger commits; assert each feature's invariants hold
independently.

**Acceptance Scenarios**:

1. **Given** a ledger-enabled graph, **When** temporal edges are inserted and
   later purged by the existing retention operations, **Then** no revision is
   created, the head is unchanged, and temporal behaviour (window queries,
   aggregates, label sets, retention) is unchanged from the previous release.
2. **Given** a ledger with committed history, **When** the existing adjacency
   rebuild or full sync runs, **Then** ledger storage is untouched, head and
   history are unchanged, and verification afterwards still reports equality.
3. **Given** a revision committed at system time `T`, **When** its metadata is
   inspected, **Then** its commit timestamp is `T` as assigned by the system,
   is not caller-supplied, and is not derived from any temporal edge `ts`.
4. **Given** a temporal edge between two governed nodes, **When** the ledger
   reconstructs or verifies, **Then** the temporal edge and its adjacency
   shadow are not counted as structural relationships, because they are not
   part of the canonical structural graph.
5. **Given** a temporal insert that names a graph and therefore mirrors a
   structural row, **When** the ledger is in default mode, **Then** verification
   reports that row as an unrecorded write; **When** the ledger is in strict
   mode, **Then** the temporal insert succeeds, temporal storage is written,
   and no structural row is produced.

---

### Edge Cases

- **Empty changeset**: a changeset with zero operations MUST be rejected, not
  recorded as an empty revision.
- **Duplicate operations within one changeset**: setting the same property twice
  in one changeset is permitted; the revision records both in order and the
  net effect is the last.
- **Create then delete within one changeset**: permitted; the revision records
  both; the entity is absent after commit; a statement identity is consumed.
- **Reference to an entity created earlier in the same changeset**: permitted
  and MUST resolve.
- **Reference to an entity deleted earlier in the same changeset**: MUST fail
  the changeset.
- **Delete of a nonexistent entity**: MUST fail the changeset (no silent no-op).
- **Upsert-style create on an existing node**: permitted only via the explicit
  upsert operation; a plain create on an existing node identifier fails the
  changeset.
- **Extremely large changeset**: a caller changeset above the configured
  maximum (default 50,000 operations) is rejected before any operation is
  applied; genesis and adoption revisions are exempt.
- **Idempotency key collision across different graphs or namespaces**: keys are
  scoped to one ledger; the same key in two ledgers is unrelated.
- **Clock skew or non-monotonic wall clock**: ordering is by sequence position,
  never by commit timestamp; timestamps are UTC milliseconds, informational,
  and MAY be non-monotonic.
- **Process crash between canonical writes and derived-index maintenance**:
  the materialized view MUST either fully reflect the revision or not at all;
  if derived indexes cannot be brought current in the same atomic unit, the
  existing staleness signal MUST be set so existing readers behave as they do
  today after a bypass write.
- **Two ledgers in one IRIS instance** (different namespaces): fully
  independent heads, sequences, and idempotency scopes.
- **Ledger enabled twice**: idempotent; no second genesis.
- **Ledger disabled twice, or disabled when never enabled**: idempotent no-op.
- **Commit while disabled**: rejected with a ledger-disabled error distinct from
  strict-mode and stale-head errors.
- **Reconstruct at a revision on a different ledger**: not-found error.
- **Verification while writers are active**: verification MUST evaluate a
  consistent revision (the head it observed at start) and report which head it
  verified.
- **Changeset references an unrecorded relationship by tuple**: permitted; the
  operation resolves the live relationship, the revision assigns it a statement
  identity, and the record notes that the identity was assigned on first ledger
  touch. Verification still reports the original creation as an unrecorded
  write until adopted.
- **Changeset sets a reserved property name** (`id`, `__graph`): rejected
  before any operation is applied (FR-014b).
- **Statement identity exhaustion or reuse**: identities are never reused; the
  identity space MUST be large enough that exhaustion is not a practical
  concern over the ledger's lifetime.
- **Values that stringify ambiguously** (numeric vs string, or the two existing
  string encodings): the ledger records and compares the exact stored
  representation (FR-014a). A legacy write that changes only the encoding of an
  otherwise identical value is a real change to the ledger and will surface in
  verification as an unrecorded write.

## Requirements _(mandatory)_

### Functional Requirements

#### Ledger lifecycle and head

- **FR-001**: The system MUST allow a caller to enable a revision ledger on a
  graph store. Enabling is idempotent and MUST NOT change the materialized
  view.
- **FR-001a**: A caller MUST be able to disable an enabled ledger. While
  disabled: no revision is created; head, history, diff, and reconstruction
  remain readable; changeset commits are rejected with a ledger-disabled error;
  strict mode is not enforced. Disabling MUST NOT delete or alter any revision.
- **FR-001b**: Re-enabling a disabled ledger MUST create an adoption revision
  (actor type `system`) whose mutation records are exactly the structural
  changes made while disabled, so that replay equality (FR-038) holds
  afterwards. If nothing changed, no revision is created. Disable and re-enable
  MUST each be recorded in the statistics view (FR-051). Structural changes
  that land between the state flip and the adoption commit are covered by
  that same adoption, so the window is invisible to callers.
- **FR-002**: On enablement the system MUST create a genesis revision with no
  parent whose mutation records fully describe the structural graph at that
  moment (empty if the graph is empty).
- **FR-003**: The system MUST expose the current head: revision identifier,
  parent identifier, sequence position, and metadata. Reading the head MUST
  NOT create a revision or modify state.
- **FR-004**: Revision identifiers MUST be immutable, unique within a ledger,
  and MUST NOT be reused. Each revision MUST have a sequence position that is
  a strictly increasing, gap-free integer within its ledger.

#### Changeset commit

- **FR-005**: The system MUST accept a changeset containing an ordered list of
  one or more structural mutation operations plus metadata, and apply it
  all-or-nothing.
- **FR-006**: A successful commit MUST produce exactly one revision whose parent
  is the head at serialization time, and MUST advance the head to that
  revision.
- **FR-007**: A failed or rejected commit MUST create no revision, MUST NOT
  advance the head, MUST leave the materialized view unchanged, and MUST leave
  the derived-index staleness signal unchanged.
- **FR-008**: The commit error for a failed operation MUST identify the
  zero-based operation index and the reason.
- **FR-009**: Supported operations MUST include: create node; upsert node;
  delete node (strict or detach mode); add label; remove label; set node
  property; remove node property; create relationship; upsert relationship;
  delete relationship; set relationship qualifier; replace all relationship
  qualifiers; remove relationship qualifier. Relationship operations MUST
  accept named-graph membership where the existing relationship API does.
- **FR-009a**: Upsert node and upsert relationship MUST use merge semantics:
  they create the entity if absent, set exactly the supplied labels,
  properties, or qualifiers, and MUST NOT remove or alter attributes not
  supplied. An upsert that changes nothing MUST still succeed and MUST record
  no mutation record for the unchanged attributes.
- **FR-009b**: Relationship weight is the qualifier key `weight`. It is set,
  replaced, and removed through the qualifier operations and recorded as a
  qualifier change. After a successful commit the adjacency projection of the
  weight MUST reflect the committed value; the adjacency value itself is
  derived and never canonical.
- **FR-009c**: Attribute-level idempotence: adding a label the node already
  has, or setting a property or qualifier to a value identical to its current
  stored representation, MUST succeed and MUST produce no mutation record.
  Removing a label, property, or qualifier that is not present MUST fail the
  changeset with the operation index.
- **FR-010**: Within one changeset, later operations MUST be able to reference
  entities created by earlier operations in the same changeset.
- **FR-011**: A node delete in strict mode MUST fail the changeset if the node
  has incident live relationships at the point of application. In detach mode
  the system MUST delete incident relationships first and MUST record each
  such deletion as its own mutation record in the revision, in a deterministic
  order, before the node-delete record.
- **FR-012**: Dependent records that the existing delete paths cascade today
  (relationship reifications and node embeddings) MUST be removed in the same
  atomic unit. Reifier nodes are structural nodes and MUST be recorded as
  mutation records; embeddings are derived state and MUST NOT be.
- **FR-013**: An empty changeset MUST be rejected. A caller changeset
  exceeding the ledger's maximum operation count MUST be rejected before any
  operation is applied. The default maximum is 50,000 operations and is
  configurable per ledger. Genesis and adoption revisions are system-generated
  and exempt from this limit.
- **FR-014**: Every mutation record MUST capture the fully-resolved effect,
  including prior value where one existed, so that replay does not depend on
  re-evaluating caller input, query text, or generated identifiers.

- **FR-014a**: Prior and new values in mutation records, and value comparison
  in diff and verification, MUST use exact equality of the stored
  representation. No type inference, numeric coercion, or whitespace
  normalization is applied. Two values that differ only in representation are
  different values.

- **FR-014b**: The system MUST maintain a documented list of reserved property
  names (at minimum `id` and `__graph`). Reserved properties MUST NOT appear in
  mutation records, genesis, diffs, or reconstructions, MUST be ignored by
  verification, and a changeset that sets or removes a reserved name MUST be
  rejected with an error naming the operation index.

#### Optimistic concurrency

- **FR-015**: A caller MAY supply `expected_head`. If supplied and it does not
  equal the head at serialization time, the commit MUST be rejected with a
  stale-head error that reports the current head, and nothing is applied.
- **FR-016**: An `expected_head` naming a revision that does not exist MUST be
  rejected with an error distinct from stale-head.
- **FR-017**: Concurrent commits MUST be serialized so that revision ordering
  is deterministic and total, each revision has exactly one parent, no two
  revisions share a parent, and no lost updates occur. This MUST hold across
  multiple processes and connections, not only within one process.

#### Idempotency

- **FR-018**: A caller MAY supply an idempotency key. On a successful commit
  the key MUST be bound to the resulting revision and stored in its metadata.
- **FR-019**: A subsequent commit with a bound key and an identical payload
  fingerprint MUST return the original outcome, MUST NOT create a revision, and
  MUST NOT reapply any mutation. The payload fingerprint covers the ordered
  operations, the actor identifier, and the actor type only; message,
  source/provenance, correlation identifier, and `expected_head` are excluded.
  Idempotency evaluation MUST take precedence over `expected_head`
  evaluation: a replay returns the original outcome even if the retried
  changeset carries an `expected_head` that is now stale.
- **FR-020**: A subsequent commit with a bound key and a different payload
  fingerprint MUST
  be rejected with an error distinct from all other failures.
- **FR-021**: Keys bind only on success; a key from a rejected commit is free
  for reuse. Concurrent submissions of the same key and payload MUST yield
  exactly one revision. Keys are scoped to one ledger.

#### Revision metadata

- **FR-022**: Each revision MUST record: actor identifier (required); actor
  type from at least {human, agent, system, ingest} (required); commit
  timestamp assigned by the system at serialization time in UTC with
  millisecond precision (never caller-supplied); optional message; optional source/provenance metadata;
  optional correlation or agent-run identifier; idempotency key if supplied.
- **FR-022a**: Actor identifier and actor type are caller-asserted and MUST
  NOT be treated as authenticated. The system MUST additionally record the
  database connection user under which the commit was serialized as
  system-observed context, distinct from the asserted actor. Documentation
  MUST state that revision attribution reflects caller assertion.
- **FR-023**: Revision metadata and mutation records MUST be immutable after
  commit. No public interface may alter or delete them in this release. The storage MUST
  reject in-place update or deletion of committed revision rows and mutation
  records through the SQL and object paths, and a test MUST demonstrate the
  rejection.

#### History and retrieval

- **FR-024**: The system MUST enumerate revisions in strictly increasing
  sequence order, with paging, and MUST return identical results for identical
  inputs.
- **FR-025**: History enumeration MUST support filtering by actor, actor type,
  and commit-timestamp range without changing the ordering guarantee.
- **FR-026**: The system MUST return one revision by identifier with its
  metadata and its ordered mutation records. Unknown identifiers MUST yield a
  not-found error.

#### Diff

- **FR-027**: The system MUST compute `diff(R1, R2)` for any two revisions of
  the same ledger as the net structural change from `R1` to `R2`, ordered by a
  documented total order over (entity kind, entity identity, attribute).
- **FR-028**: `diff(R2, R1)` MUST be the exact inverse of `diff(R1, R2)`, and
  `diff(R, R)` MUST be empty.
- **FR-029**: Diff MUST distinguish a relationship deleted and re-created with
  the same `(source, type, target, graph)` as a deletion of one statement
  identity and a creation of another.

- **FR-029a**: Diff MUST be lifecycle-aware for nodes as well: a node deleted
  and later re-created with the same identifier within the range appears as a
  deletion followed by a creation, with the creation carrying the attributes
  live at `R2`. Net-change collapsing (FR-027) applies only to attribute
  changes within a single lifecycle of an entity.

#### Relationship and statement identity

- **FR-030**: Every structural relationship created through the ledger MUST be
  assigned a statement identity that is unique within the ledger's history,
  never reused, stable across qualifier changes, and preserved across snapshot
  save/restore, reconstruction, and replay. Genesis MUST assign a statement
  identity to every relationship live at adoption, and an adoption revision
  MUST assign one to every relationship it adopts. A relationship written
  outside the ledger has no statement identity until adopted and is
  addressable only by tuple.
- **FR-031**: Statement identity MUST NOT be the storage surrogate integer that
  is regenerated on snapshot restore.
- **FR-032**: Callers MUST be able to address a relationship in an operation by
  either its statement identity or by `(source, type, target[, graph])`. The
  tuple form resolves to the single live relationship with that tuple, or
  fails the changeset if none is live.
- **FR-033**: The uniqueness rule of the existing structural graph (at most one
  live relationship per `(source, type, target, graph)`) is preserved in this
  release. Parallel relationships are an extension point, not a capability.
- **FR-034**: Node identity remains the caller-supplied node identifier. Delete
  followed by create of the same node identifier MUST appear in history as two
  lifecycles of that identifier.

#### Reconstruction

- **FR-035**: The system MUST reconstruct the structural graph as of any
  revision, returning nodes, labels, node properties, relationships with
  statement identities and named-graph membership, and qualifiers that were
  live at that revision, without modifying head or the materialized view.
- **FR-036**: Reconstruction MUST enforce a per-ledger size bound counted in
  entities (nodes plus relationships), default 250,000. A reconstruction
  larger than the bound MUST be refused with an error stating the bound and
  the estimated size unless the caller requests streaming, in which case
  results are delivered incrementally without materializing the whole graph in
  memory.
- **FR-037**: The system MUST be able to export a reconstruction to a
  caller-designated file in the existing snapshot export format, including
  statement identities and named-graph membership, without altering the
  default view or head. In-database materialization of a reconstruction is not
  provided in this release (see Extension Points).

#### Verification

- **FR-038**: The system MUST verify that the materialized view equals replay
  of history from genesis to the head observed at verification start, and MUST
  report the verified head, an equal/diverges result, and on divergence the
  differing entities and a cause classification of at least {unrecorded
  writes, ledger inconsistency}.
- **FR-039**: Verification MUST be read-only unless the caller explicitly
  requests adoption, in which case the divergence is committed as a new
  revision with actor type `system` and an identifying message.

#### Compatibility and coexistence

- **FR-040**: With no ledger enabled, all existing public read and write
  interfaces MUST behave and perform exactly as in the prior release and no
  ledger data (rows or globals) MUST be created; empty tables created by
  class compilation are permitted.
- **FR-041**: With a ledger enabled in default mode, all existing public
  mutation interfaces (Python node/edge/bulk APIs, Cypher write clauses,
  snapshot import, bulk loader) MUST continue to function unchanged. Such
  writes are unrecorded writes and MUST be detectable by FR-038.
- **FR-042**: The system MUST offer a strict mode in which structural
  mutations that bypass the ledger are rejected with an error directing the
  caller to commit a changeset. Strict mode MUST NOT affect reads, temporal
  writes, or derived-index maintenance.
- **FR-043**: Ledger storage MUST survive every existing maintenance operation
  (adjacency rebuild, full sync, interned-index rebuild, temporal purges,
  index rebuilds) and MUST be included in snapshot save and restore such that
  head and history remain consistent with the restored structural state.
- **FR-044**: The ledger MUST NOT read, write, or interpret temporal-graph
  storage (timestamped edges, aggregate buckets, raw retention, label-set
  interning, temporal edge attributes) and MUST NOT use any event-time `ts` as
  a commit timestamp.
- **FR-044a**: The structural relationship row that a temporal insert writes
  when given a named graph is an unrecorded structural write: verification MUST
  report it. On a ledger in strict mode the temporal insert MUST still succeed
  and write temporal storage, but MUST NOT write the structural mirror.
- **FR-045**: The ledger MUST NOT treat any derived acceleration structure as
  canonical history. Reconstruction and verification MUST be computed against
  canonical structural state and recorded history only.
- **FR-046**: The temporal adjacency shadow (structural adjacency entries
  written by temporal inserts) is not part of the governed structural graph
  and MUST NOT appear in reconstruction, diff, or verification results.

#### Observability

- **FR-049**: The system MUST emit one structured log record per commit
  attempt with outcome (success, stale head, idempotent replay, idempotency
  conflict, failed operation, strict-mode block, size limit), revision
  identifier when created, asserted actor, operation count, and duration.
- **FR-050**: The existing engine status report MUST include ledger counters:
  enabled flag, strict flag, head sequence position, total commits, rejections
  by kind, last verification time and result.
- **FR-051**: The system MUST expose the same counters as a queryable
  in-database statistics view scoped per ledger, readable through the existing
  SQL access path, updated atomically with each commit outcome.
- **FR-052**: The system MUST provide a metrics-exporter hook through which the
  counters in FR-050 can be published to the instance's existing
  Prometheus-style monitoring endpoint without modifying ledger code. The hook
  MUST be optional and MUST NOT affect commit atomicity or latency targets when
  unused.

#### Execution modes

- **FR-047**: All atomicity guarantees (FR-005 to FR-007, FR-017) MUST hold in
  both the external DB-API execution mode and the embedded-Python execution
  mode. Where an execution mode cannot provide the guarantee, the commit MUST
  be refused before any operation is applied.
- **FR-048**: Ledgers MUST be scoped to the namespace-aware graph store
  introduced in the previous release; two namespaces have independent ledgers.

### Key Entities _(include if feature involves data)_

- **Ledger**: The per-graph-store history container. Attributes: state
  (never-enabled, enabled, disabled),
  genesis revision, head, strict-mode flag, maximum changeset size (default
  50,000 operations), reconstruction size bound (default 250,000 entities). One per namespace-aware graph store.
- **Revision**: Immutable. Attributes: identifier, parent identifier (absent
  for genesis), sequence position, actor identifier and actor type
  (caller-asserted), connection user (system-observed), commit timestamp
  (system-assigned, UTC, millisecond precision), message, source/provenance metadata,
  correlation identifier, idempotency key, ordered mutation records.
- **Changeset**: Caller-submitted, transient. Attributes: ordered operations,
  actor identifier, actor type, message, source, correlation identifier,
  optional `expected_head`, optional idempotency key.
- **Mutation Record**: One resolved change. Attributes: ordinal within
  revision, operation kind, entity kind (node or relationship), entity identity
  (node identifier or statement identity), attribute (label name, property key,
  qualifier key, or none), prior value, new value, named graph where relevant.
- **Statement Identity**: Ledger-assigned relationship identity. Attributes:
  identity value, `(source, type, target, graph)` at creation, creating
  revision, deleting revision (absent while live).
- **Head**: The current revision pointer of a ledger; updated only by a
  successful commit.
- **Idempotency Binding**: Key → revision identifier plus a fingerprint of the
  committed payload (ordered operations, actor identifier, actor type), scoped
  to one ledger.
- **Diff**: Ordered list of net changes between two revisions; each entry has
  entity kind, entity identity, attribute, before value, after value.
- **Reconstruction**: Read-only logical structural graph at a revision: node
  set with labels and properties; relationship set with statement identities,
  named-graph membership, and qualifiers. May be exported to a file; never
  materialized into the live store in this release.
- **Verification Report**: Verified head, result (equal or diverges), list of
  differing entities, cause classification, optional adoption revision.

## Success Criteria _(mandatory)_

### Measurable Outcomes

Targets are measured on the project's enterprise test container on the
reference developer hardware already used for the published benchmarks, and are
grounded in existing measured behaviour: single Cypher writes execute as one
transaction in single-digit milliseconds per statement; per-row edge creation
sustains roughly three thousand edges per second; bulk deferred ingestion
sustains twenty to forty-six thousand edges per second.

- **SC-001 Atomicity**: Across a fault-injection suite of at least 200
  changesets that fail at a random operation index (invalid reference,
  uniqueness violation, injected error), zero partial applications are
  observed: head, history length, materialized view, and staleness signal are
  identical before and after every failed commit, in both execution modes.
- **SC-002 Concurrency correctness**: Eight concurrent writers performing fifty
  commits each (four hundred attempted commits) produce a ledger with a
  contiguous sequence, exactly one revision per successful commit, zero lost
  updates, and a materialized view equal to replay. Repeated ten times with
  zero failures.
- **SC-003 Idempotency**: One thousand retried commits with bound keys produce
  zero additional revisions and zero duplicate mutations; one thousand
  concurrent same-key races produce exactly one revision each.
- **SC-004 Commit latency**: A changeset of 100 operations commits in at most
  500 ms at the 95th percentile; a changeset of 5,000 operations commits in at
  most 10 s at the 95th percentile. Commit overhead relative to an equivalent
  non-ledger transactional write of the same operations is at most 2× at the
  median.
- **SC-005 Head read**: Reading the head completes in at most 10 ms at the 95th
  percentile and performs no writes.
- **SC-006 Reconstruction**: For a graph of up to 10,000 nodes and 50,000
  relationships with a history of up to 1,000 revisions, reconstruction at any
  revision completes in at most 30 s and reconstruction at head equals the
  materialized view exactly.
- **SC-007 Diff**: `diff` between adjacent revisions completes in at most 100
  ms at the 95th percentile; `diff` across the full 1,000-revision history in
  SC-006 completes in at most 10 s; every diff is byte-identical on repeat and
  every reverse diff is the exact inverse.
- **SC-008 Verification**: Verification on the SC-006 graph completes in at
  most 60 s, reports equality on a clean ledger, and reports divergence with
  correct classification after one legacy write and after one raw-SQL write in
  100% of trials.
- **SC-009 Backward compatibility**: With the ledger disabled, the entire
  existing unit and integration suite passes with no new failures and median
  runtime within 5% of the prior release. With the ledger enabled in default
  mode, the existing suite still passes.
- **SC-010 Coexistence**: A test that interleaves temporal inserts, raw and
  aggregate purges, adjacency rebuilds, full sync, and ledger commits passes
  every existing temporal-graph assertion and every ledger invariant, and
  ledger storage survives every maintenance operation in 100% of trials.
- **SC-011 Adoption**: Enabling the ledger on a pre-populated graph of the
  SC-006 size produces a genesis whose replay equals the pre-existing
  structural graph, in at most 60 s.
- **SC-012 Test-first discipline**: Every user story has at least one live E2E
  test against the project's enterprise container that fails before
  implementation and passes after, per the constitution.
- **SC-013 Observability**: For every commit outcome kind in FR-049, a test
  produces the outcome and asserts the log record, status counters, and the
  statistics view agree; the exporter hook, when registered, receives every
  counter change, and when unregistered adds no measurable latency to SC-004.

## Assumptions

Facts established by inspecting the repository at v2.15.0 (`main` at
`457b08f`). Each corrects or grounds a premise in the feature brief. Paths are
repository-relative; line numbers are as of inspection and are provided for
verification, not as normative design.

**A1 — Canonical structural state lives in five SQL tables.** `Graph_KG.nodes`,
`rdf_labels`, `rdf_props`, `rdf_edges`, and `rdf_reifications`
(`iris_vector_graph/schema.py:55-132`). Node properties are single-valued per
key. Relationship qualifiers are a JSON blob column on the relationship row.
Named-graph membership is a nullable `graph_id` column on relationships only;
node graph membership is emulated by a `__graph` property, which the ledger
treats as reserved (FR-014b); a real node graph dimension is deferred to spec 214. The engine's `create_node` also injects an `id` pseudo-property
(`nodes_edges.py:661-665`); both names are reserved and excluded from the
ledger (FR-014b). The constitution
requires explicit approval for any schema change; the plan must document
whichever storage it chooses for ledger records.

**A2 — Relationship identity today.** The live table is DDL-created (the
`Graph.KG.Edge` persistent class and its functional index are intentionally
undeployed dead code; `docs/index-maintenance-architecture-review.md:14-23`,
`schema.py:958`). Uniqueness is `(s, p, o_id, graph_id)` after migration
(`schema.py:322-330`). `edge_id BIGINT IDENTITY` exists but is stripped on
snapshot export and regenerated on restore (`_engine/snapshot.py:322, 575`),
breaking `rdf_reifications` references; Cypher `id(r)` resolves to a node
column and no `elementId` exists (`cypher/translator.py:13130-13136`); the Bolt
server fabricates relationship ids as a hash of the triple
(`bolt_server.py:808-811`). Hence FR-030/FR-031 require a ledger-assigned
statement identity. Weight has no column: it lives in the adjacency global and
optionally as `qualifiers.weight`, and only the latter survives a rebuild
(`nodes_edges.py:758-787`, `TraversalBuild.cls:43-49`); FR-009b makes the
qualifier form canonical.

**A3 — No atomic unit spans canonical rows and adjacency globals.** Python
`create_edge` commits the SQL row and then calls adjacency maintenance over a
separate Native-API connection, swallowing failure with a warning
(`_engine/nodes_edges.py:733-755`). `delete_node` and `bulk_delete_nodes` have
no rollback path (`nodes_edges.py:1151-1153, 1194`). Cypher writes never touch
adjacency globals and never set the staleness flag (`cypher/translator.py`,
`stores/iris_sql_store.py:426-524`). The functional index that would have made
adjacency transactional was measured 6.5–14.9× slower for bulk and rejected by
design. FR-007 and the "process crash" edge case are written against this
reality.

**A4 — One Cypher statement is already one SQL transaction.** All Cypher DML
funnels through a single store method that runs `START TRANSACTION`, the
ordered statement list, then `COMMIT`, with `ROLLBACK` on error
(`stores/iris_sql_store.py:426-528`). Semicolon-chained statements are separate
transactions; Bolt `BEGIN`/`COMMIT` are acknowledged but not mapped to
transactions (`bolt_server.py:484-494`). Node identifiers for `CREATE` without
an explicit id are minted in Python at translate time
(`cypher/translator.py:3599-3606`), so Cypher query text is not replayable;
FR-014 requires resolved records.

**A5 — Embedded-Python mode has no working transaction control.**
`START TRANSACTION`, `COMMIT`, `ROLLBACK`, and `BEGIN` are treated as no-ops by
the embedded cursor (`iris_vector_graph/embedded.py:192-201`) and
`commit()`/`rollback()` swallow all exceptions (`embedded.py:317-327`). The
existing `create_node` rollback is therefore ineffective in that mode. FR-047
requires fail-closed behaviour rather than partial application.

**A6 — Engine is declared single-threaded, and the staleness flag is
per-process.** Spec 205 assumption A3 states a single-engine, single-thread
assumption. `_nkg_dirty` is an in-memory boolean lost on reconnect and never
seen by a second client (`docs/index-maintenance-architecture-review.md:179-183`).
The existing adjacency version counter is reset by rebuilds and is a change
counter, not an identifier. Server-side monotonic allocation is the only
existing pattern for durable sequencing (`^EmbedQueue("$seq")`). FR-017's
multi-process guarantee cannot rely on Python-side locking.

**A7 — Deletion is hard and non-atomic across stores; there are no
tombstones.** `delete_edge` deletes across all named graphs because it takes no
graph parameter (`nodes_edges.py:790-808`). Cypher `DELETE` raises
`ConstraintVerificationFailed` for connected nodes; `DETACH DELETE` removes
relationships by `s OR o_id` and does not clean reifications
(`translator.py:3862-3888`). Python `delete_node` cascades reifier nodes and
embeddings (`nodes_edges.py:1112-1136`). FR-011 and FR-012 make both modes
explicit and complete.

**A8 — Five write APIs produce divergent physical state for the same logical
mutation.** The store's `write_nodes` JSON-quotes string properties while the
engine writes them raw (`stores/iris_sql_store.py:313` vs
`nodes_edges.py:671`); the store's `write_edges` discards weight and
qualifiers and attempts an insert into a table that does not exist
(`iris_sql_store.py:334-352`); `store_edge` writes no adjacency and sets no
staleness flag (`nodes_edges.py:1291-1309`). The ledger's mutation records
therefore define the canonical logical value; the plan must choose one
physical encoding and document it.

**A9 — Temporal storage is canonical-in-globals with no SQL backing and a
permanent structural shadow.** Temporal inserts write `^KG("tout"/"tin")`,
buckets, aggregates, edge attributes, and label sets, and also write
structural adjacency `^KG("out",0,…)`/`("in",0,…)` and increment degree
(`iris_src/src/Graph/KG/TemporalIndex.cls:23-30, 79-81`). No purge removes the
shadow (`TemporalIndex.cls:292-413`); spec 204 declares this "reachability
must survive raw purge". However, the full adjacency rebuild kills and
rebuilds `out/in/deg` **from SQL only** (`TraversalBuild.cls:10, 35-55`), so
shadows without a SQL mirror vanish on every `sync()`. The two behaviours are
inconsistent today. FR-044 and FR-046 keep the ledger out of this: the
governed graph is the canonical SQL structural state, and the shadow is
derived. The optional SQL mirror written when a temporal insert names a graph
(`_engine/temporal.py:60-83`, exceptions swallowed) is a structural row and is
handled by FR-044a.

**A10 — The sync() data-loss bug is fixed but adjacent hazards remain.**
v2.10.0 replaced a bare `Kill ^KG` with five explicit subscript kills
(`TraversalBuild.cls:10`; `CHANGELOG.md:203-207`). Spec 206 requires any new
`^KG` subscript to be added to that kill-list guard. Residual: the kill precedes
`TStart`, so a rebuild failure cannot restore adjacency; `^KG("degp")` is not
killed but is re-incremented, double-counting across rebuilds; the undeployed
functional index's purge method would `Kill ^KG` and `Kill ^NKG` if ever
compiled. FR-043 requires ledger storage to survive all of these paths; the plan
must either avoid `^KG` entirely for ledger storage or extend the guard.

**A11 — Provenance today covers temporal edges only.** PROV-O export maps
temporal edges to activities with start time; there is no agent, association,
attribution, generation, invalidation, or revision vocabulary, and structural
mutations record nothing (`_engine/prov.py:3-16, 253-265`). `nodes.created_at`
is the only timestamp on canonical data. Spec 063 (change data capture) is
referenced by spec 064 and by a `^IVG.CDC` global in the snapshot export list
(`_engine/snapshot.py:405`) but was never written and nothing writes that
global. This feature occupies that gap; PROV-O export of revisions is an
extension point.

**A12 — Snapshot/restore is the closest existing "reconstruct" primitive and
is unsuitable.** It exports tables one at a time without a consistent cut,
restores by delete-then-insert with separate commits, regenerates surrogate
ids, and omits temporal, degree, and label/prop mirror globals
(`_engine/snapshot.py:266-716`). FR-035 to FR-037 define reconstruction as a
read-only logical result, not a restore.

**A13 — Constitutional constraints.** Compatibility-First (II) motivates
FR-040/FR-041 and the default non-strict mode. Test-First (III) and IRIS E2E
(IV) motivate SC-012; the primary test container is `ivg-iris-enterprise` on
host port 31972 per constitution v1.2.0 and `tests/conftest.py`. Any change to
the Cypher translator or a SQL-generating mixin triggers the direction-symmetry
gate (VII); this feature avoids translator changes by leaving Cypher DML as an
unrecorded write path. The Additional Constraints section requires explicit
approval for schema changes; the plan must request it.

## Dependencies

- Spec 212 (namespace-aware engine, v2.15.0): ledgers are scoped per
  namespace-aware graph store (FR-048).
- Spec 206 (engine critical fixes, v2.10.0): the `BuildKG` kill-list guard and
  its assumption that new `^KG` subscripts must be registered (FR-043).
- Spec 204/205/207 (temporal index and engine): define the temporal storage
  the ledger must leave untouched (FR-044, FR-046).
- `docs/index-maintenance-architecture-review.md`: the documented contract that
  SQL is canonical and globals are derived (FR-045).
- Enterprise test container `ivg-iris-enterprise` (port 31972) for all E2E.
- Explicit schema-change approval (constitution, Additional Constraints) for
  whatever storage the plan selects for ledger records.

## Out of Scope

- Branches, merges, and conflict-resolution algorithms.
- Git-compatible object formats or content-addressed storage.
- Full bitemporal valid-time semantics.
- Using event timestamps as commit timestamps.
- Versioning raw temporal observations, temporal aggregate buckets, label
  sets, or temporal edge attributes.
- Versioning embeddings, BM25, HNSW, IVF, PLAID, interned adjacency, degree
  counters, or any other derived index as independent historical state.
- General Cypher `AS OF` or version-aware `MATCH` syntax.
- Routing Cypher write clauses through changesets.
- Version-aware graph algorithms.
- User interface or visualization.
- Distributed multi-primary revision ordering.
- Automatic semantic reconciliation by an LLM.
- Wholesale migration of every existing deployment; adoption is per graph
  store and opt-in.
- Parallel relationships sharing `(source, type, target, graph)`.
- A named-graph dimension for nodes and in-database materialization of
  reconstructions (deferred to spec 214).
- History retention, compaction, or deletion of revisions, including dropping a
  ledger.
- Repairing the pre-existing inconsistencies catalogued in A7 to A10 beyond
  what is required for the ledger's own guarantees.

## Extension Points

The design MUST leave clean seams for, without implementing:

- **Branches and merge**: revisions already carry a single parent; a branch is
  a second head over the same revision graph. Nothing in this release may
  assume a single head is a global invariant of storage, only of the API.
- **Bitemporal claims**: mutation records carry transaction time; a future
  release adds valid-time intervals to records without changing revision
  structure.
- **In-database materialization of a reconstruction into a named graph**:
  requires nodes to gain a named-graph dimension (spec 214, named graphs for
  nodes). Nothing in this release may assume node identity is anything other
  than the caller-supplied identifier, so 214 can add the dimension without
  rewriting ledger records; the reconstruction export format (FR-037) is the
  input 214 would materialize.
- **Version-aware Cypher**: reconstruction (FR-035) is the read model a future
  `AS OF` would target; the single Cypher DML choke point (A4) is the write
  hook.
- **First-class Claim, PolicyClause, Decision, and Evidence entities**:
  statement identity (FR-030) is the anchor such entities attach to.
- **Cryptographic or content-addressed revision verification**: revision
  identifiers are opaque here; a hash chain can be layered on the immutable
  record set.
- **PROV-O export of revision history**: revision metadata maps naturally to
  `prov:Activity`, `prov:Agent`, `wasAssociatedWith`, `wasGeneratedBy`, and
  `wasInvalidatedBy`.
- **Agent authorization and policy enforcement**: actor identifier and type are
  captured; policy hooks evaluate before serialization.
- **Subscriptions to committed changes**: the ordered, gap-free sequence is a
  change feed; a consumer tracks its last-seen position.
- **Compact snapshots and retention policies**: reconstruction cost bounds
  (SC-006) are the trigger; a periodic materialized checkpoint per revision is
  the natural optimization.
