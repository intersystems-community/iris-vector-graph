<!-- markdownlint-disable MD013 -->

# Feature Specification: Version control for graphs

**Feature Branch**: `265-graph-version-control`
**Created**: 2026-11-29
**Status**: Draft, three open questions for the maintainer (see "Open questions")
**Release**: IVG 4.8.0 (planned; no date until this spec is sized)
**Extends**: spec 213 (revision ledger), spec 215 (diff entry shape), spec 216 (history filters), spec 256 and ADR-0013
(redaction), spec 263 (byte-stable export), spec 264 (PROV-O export of revisions)
**Input**: Design input from applications that keep their state in IVG and want the ledger to behave like version
control for a graph: a history that proves it has not been altered, reads of the past, a review-grade diff, a gate on
what may be committed, and a record of where a state came from. The ranked themes are listed under "Themes and how they
map to stories". Branches, tags and merge are named non-goals.

## Overview

The revision ledger (spec 213) already gives IVG a numbered, immutable, atomic history of the structural graph: commit,
head, history, diff, reconstruction, and `verify()`, which replays the history and compares the result with the live
tables. What it cannot do is prove that the history itself is intact. `verify()` checks the store against the history;
nothing checks the history against itself, and ADR-0013 says so in as many words: "There is no hash chain over
records." It also has no way to say "this item could not be read": a failed read and an absent item both end up as
"nothing there". The past can be reconstructed but not queried. A commit has no gate. Recording the same observed state
twice is only deduplicated when the caller supplies the same idempotency key. And a revision does not say which
instance a state was read from.

This spec closes those gaps, in this order of importance:

1. **A hash chain over revisions with a working `verify()`**, and a published, language-neutral way to compute the root
   hash of a graph state, so a tool outside IVG can recompute and check it.
2. **"Could not look" as a stored value**, carried through history, reads and diffs, never turned into "absent".
3. **As-of reads in Cypher**: read the graph as of a revision or a time.
4. **Revision-to-revision diff** reported as changed, added and missing, plus the two states "unreadable" introduces.
5. **SHACL validation at commit**: a commit that breaks a registered shape is rejected with a report.
6. **Idempotent re-record**: recording a state that is already the head state creates no revision.
7. **Append-only history and what redaction does to it**, stated and tested.
8. **Revision metadata that says which instance, and over which connection, a state was read.**

Branches, tags and merge are not part of this release (Non-goals).

## What exists today (read from 4.7.2, 2026-11-29)

| Spec or ADR                                                   | What it already delivers                                                                                                                                                                                                                                                                                                              | What this spec does with it                                                                                                                                                                                                                                               |
| ------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 213 revision ledger                                           | Atomic changesets, one revision each; `seq`, `revision_id`, `parent_id`; `expected_head`; idempotency by key and fingerprint; `history`, `get_revision`, `diff` (net, lifecycle-aware), `reconstruct` (bounded, streamable), `export_reconstruction`; `verify()` (replay equals tables) and adoption; strict mode; immutability triggers | Extends it. The hash chain is the "cryptographic or content-addressed revision verification" 213 left as an extension point. Reconstruction is the read model for as-of reads (213 "Extension Points"). 213's "Out of Scope: general Cypher AS OF" becomes story 3.      |
| 213 FR-009c                                                   | An operation that changes nothing produces no mutation record                                                                                                                                                                                                                                                                         | Story 6 (idempotent re-record) builds on it: a changeset whose operations all change nothing creates no revision. What 4.7.2 does today for such a changeset is not stated in 213 and is the first test of story 6.                                                       |
| 215 diff entry shape                                          | `DiffEntry.rel_info` (subject, predicate, object, graph) for relationship entries; fingerprint scope documented                                                                                                                                                                                                                       | Story 4 reuses the entry shape. The changed / added / missing report is a grouping over `DiffEntry`, not a new wire format.                                                                                                                                               |
| 216 history filters                                           | `history()` filters by actor, actor type, time range, `correlation_id`, `source`                                                                                                                                                                                                                                                      | Story 8 adds the observation fields to the same filter set.                                                                                                                                                                                                               |
| 256 and ADR-0013 redaction                                    | A record becomes a tombstone holding a SHA-256 digest of its canonical JSON, in its own `(seq, ordinal)`; free text of a touched revision is cleared; the redaction is itself a revision; `verify()` stays `equal`                                                                                                                    | The chain and the state root must survive redaction. The record digest the chain uses is the digest the tombstone already keeps, so a redaction changes no chain link. The interaction with historical state roots is stated in story 7 and is the one place it costs something. |
| 263 byte-stable export                                        | Header line, no `stmt_id`, canonical lines, version refusal                                                                                                                                                                                                                                                                           | The state root is computed over the same identity (no `stmt_id`), so a 263 file and a ledger give the same root. An export that carries an unreadable item needs export version 2 (story 2).                                                                              |
| 264 PROV-O export                                             | Revisions as `prov:Activity`, agents, entities touched; redacted revisions marked                                                                                                                                                                                                                                                     | Story 8's observation fields join the export for revisions that still hold them. The chain hash is not exported by default.                                                                                                                                               |
| `validate_shacl` (spec 198, `_engine/shacl.py`)               | SHACL Core validation of the live graph on demand, with a report                                                                                                                                                                                                                                                                      | Story 5 runs the same kind of validation at commit and ties it to a ledger.                                                                                                                                                                                               |
| ADR-0004 (erasure) and ADR-0013 (redaction)                   | Erasure removes live content, redaction removes history content, both keep the history's shape                                                                                                                                                                                                                                        | Unchanged. This spec only adds what must hold alongside them.                                                                                                                                                                                                             |

Two findings from reading the code, both bearing on the stories below:

- `verify()` in `iris_vector_graph/ledger/replay.py` reads each statement's identity through a helper that returns
  "none" when the read raises, and records its own outcome in a `try` whose `except` passes. A read that failed is
  indistinguishable from a read that found nothing. That is the defect story 2 names in general.
- Revision ids are random, and the links between revisions are `parent_id` strings. Nothing computed from the content of
  a revision exists, so editing a stored record, or removing a revision from the middle, is found only if the edit
  also makes the live tables disagree.

## Themes and how they map to stories

| Rank | Theme                                          | Story | Priority |
| ---- | ---------------------------------------------- | ----- | -------- |
| 1    | Hash chain, working `verify()`, published root | 1     | P1       |
| 2    | "Could not look" as a stored value             | 2     | P1       |
| 3    | As-of reads in Cypher                          | 3     | P2       |
| 4    | Revision-to-revision diff                      | 4     | P2       |
| 5    | SHACL validation at commit                     | 5     | P2       |
| 6    | Idempotent re-record                           | 6     | P3       |
| 7    | Append-only history and redaction              | 7     | P3       |
| 8    | Instance and connection metadata               | 8     | P3       |

## Terminology

| Term                | Meaning in this specification                                                                                                                                                                                                                                                                                               |
| ------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Record digest       | SHA-256 of a mutation record's canonical JSON (`Ledger.CanonicalRecord`). ADR-0013 already computes it for tombstones.                                                                                                                                                                                                      |
| Chain hash          | A revision's hash: SHA-256 over the previous revision's chain hash and the facts of this revision that redaction leaves in place (see FR-004).                                                                                                                                                                              |
| Anchor              | The pair (head `seq`, head chain hash). A caller who keeps an anchor outside IVG can later prove the history was not rewritten or cut short.                                                                                                                                                                                |
| State root          | A SHA-256 over a graph state, built as the published construction describes (FR-008). Two equal graph states have the same root, whichever ledger holds them and however they were built.                                                                                                                                  |
| Unreadable          | The value of an item that someone tried to read and could not (the read failed, timed out, or was refused). It is a third state beside "has a value" and "is absent". The reason is metadata, not part of the state.                                                                                                       |
| Item                | Any of: a node, a node's label set, a node property, a relationship, a relationship qualifier.                                                                                                                                                                                                                             |
| Observation         | Where a recorded state was read from: an instance label, a connection descriptor and the time the caller read it. Caller-asserted.                                                                                                                                                                                          |
| Shape               | A SHACL shape registered on a ledger. The shapes in force at a revision are part of its record.                                                                                                                                                                                                                             |
| Transaction time    | When the ledger recorded a change (spec 213). As-of reads by time use it. The temporal graph's event time is untouched.                                                                                                                                                                                                     |

## User Scenarios & Testing _(mandatory)_

### User Story 1 - A history that proves it is intact (Priority: P1)

An operator wants to know, without trusting anyone, that the history IVG holds is the history that was written: no
record edited, no revision removed, none inserted. They run `verify()` and either get a pass or get the exact revision
and record that fail. A person outside IVG, holding only the published construction and an exported graph, recomputes
the state root and gets the same value.

**Why this priority**: it is the property the word "ledger" promises and 4.7.2 does not keep. Everything else in this
spec, a diff someone signs off on, a read of the past someone relies on, is worth only as much as this.

**Independent Test**: build a ledger with ten revisions, run `verify()`: pass. Change one stored value in revision 6's
fourth record by a raw write that bypasses the triggers: `verify()` names revision 6, record 4. Remove revision 7's row:
`verify()` names the gap at 7. Separately, load a graph with the bulk loader, enable the ledger and run `verify()`: pass.

**Acceptance Scenarios**:

1. **Given** an untouched ledger of any size, **When** `verify()` runs, **Then** it reports that the chain is intact
   and the store equals the replay.
2. **Given** a ledger on a graph that was loaded with the bulk loader (nodes, labels, properties and edges written
   without index maintenance), **When** the ledger is enabled and `verify()` runs, **Then** it passes. This depends on
   the separate genesis-versus-`verify()` fix for bulk-loaded edges (Dependencies).
3. **Given** a stored record whose content was altered after commit, **When** `verify()` runs, **Then** the report names
   the revision (`seq` and `revision_id`) and the record ordinal, says what kind of failure it is (the record no longer
   matches its digest), and gives the digest found and the digest expected.
4. **Given** a revision removed from the middle of the history, a revision inserted, or two revisions swapped, **When**
   `verify()` runs, **Then** the report names the first revision whose link to its predecessor fails and says whether a
   revision is missing, extra or out of order.
5. **Given** a revision's actor, actor type, commit time or kind altered after commit, **When** `verify()` runs,
   **Then** the report names that revision and the field class (a chained field).
6. **Given** the caller kept an anchor taken earlier, **When** `verify(anchor=...)` runs after the tail of the history
   was cut off, or after the whole history was rewritten consistently, **Then** it reports the anchor as not found in
   the chain, and says which of the two it saw (the chain is shorter than the anchor, or the chain hash at the
   anchor's `seq` differs).
7. **Given** a graph state, **When** a tool outside IVG, written from the published construction without importing IVG,
   reads the byte-stable export of that state (spec 263) and computes its root, **Then** it equals the state root IVG
   reports for that revision.
8. **Given** a ledger created before 4.8.0, **When** `initialize_schema()` runs on 4.8.0 (or, where setup has not
   sealed it, at its first commit), **Then** its history is sealed (FR-006):
   one revision of kind `seal` computes the chain over the existing history and records the anchor, and `verify()`
   reports from which `seq` the chain is original and which part was sealed.
9. **Given** any of the failures above, **When** `verify()` reports them, **Then** the live-store comparison (the
   existing replay check) is still reported separately, so a broken chain and a divergent store are two findings, not
   one.

---

### User Story 2 - "Could not look" is a value (Priority: P1)

An application records the state of a system it reads from. For some items the read fails: a timeout, a refusal, an
unreachable instance. It must be able to record exactly that: "I looked, and could not read this". Later readers of the
history, the as-of reads, the diffs and the exports must see "could not read", and must never see "nothing there".

**Why this priority**: "absent" and "unknown" lead to opposite decisions. An item that is recorded as absent when it was
merely unreadable looks like a deletion, and a diff, an alert or a person acts on it. The existing code already
flattens one into the other (see "What exists today"), so this is a fix to a live defect class as well as a feature.

**Independent Test**: commit a changeset that sets one property to a value, one to the empty string, one to
unreadable, and leaves one absent. Read all four back through `reconstruct`, an as-of read, a diff against the empty
graph and an export. Each reader must show four different things.

**Acceptance Scenarios**:

1. **Given** a changeset marking an item unreadable (with a reason code and optional detail), **When** it commits,
   **Then** the item is recorded as unreadable in that revision, and a revision whose only change is that an item
   became unreadable is a normal revision (the item changed state).
2. **Given** an unreadable item, **When** the history is reconstructed at or after that revision, **Then** the item is
   returned as unreadable, not omitted and not as an empty value.
3. **Given** revision A with a value for an item and revision B where the same item is unreadable, **When** the two are
   diffed, **Then** the entry says the item became unreadable. It does not say missing, and it does not say changed to
   an empty value.
4. **Given** revision A where an item is unreadable and revision B where it has a value or is absent, **When** diffed,
   **Then** the entry says the item was resolved, with the value or the absence it resolved to.
5. **Given** an unreadable item and a later changeset that sets a value on it, **When** it commits, **Then** the
   revision records the change from unreadable to the value, and the earlier unreadable state stays in history.
6. **Given** an as-of read (story 3) whose answer depends on an unreadable item, **When** it runs, **Then** it fails
   with an error naming the item, unless the caller opted in to receive the marker (FR-013). It never returns fewer
   rows as though the item were not there.
7. **Given** `verify()` or any ledger read that fails to read part of what it needs (the statement-identity lookup, the
   statistics record, a revision row), **When** the failure happens, **Then** the call raises or reports a result that
   says it could not verify, naming what it could not read. It never reports `equal`, and never reports an empty
   result for the failed part.
8. **Given** a state with unreadable items, **When** exported (spec 263), **Then** the file carries them as unreadable
   under export format version 2, and an importer that only knows version 1 refuses the file rather than reading it
   as a graph without those items.
9. **Given** a state with unreadable items, **When** its state root is computed, **Then** the root differs from the
   root of the same state with those items absent and from the root with those items set to the empty string, and two
   unreadable items with different reasons give the same root.

---

### User Story 3 - Read the graph as of a revision or a time (Priority: P2)

An analyst reproduces a decision by asking a Cypher question of the graph as it stood at revision 41, or as it stood at
noon on a given day, without leaving the query language and without disturbing the live graph.

**Why this priority**: reconstruction (213) can return the past as a Python object or a file. Asking the past a
question needs a query.

**Independent Test**: build a ledger with a known history. Run the same `MATCH` as of three revisions and as of the
head. Each answer equals the hand-worked answer for that revision. The live graph is unchanged afterwards.

**Acceptance Scenarios**:

1. **Given** a revision id or a `seq`, **When** a read-only Cypher statement is run as of it, **Then** the rows are the
   rows the same statement returns on the graph as it stood at that revision, and the result says which revision served
   the read.
2. **Given** a time, **When** a statement is run as of it, **Then** it is served by the revision just before the first
   revision, in sequence order, whose commit time is later than that time. The result says which revision that was and
   what commit time it carries. A clock that ran backwards does not change this rule.
3. **Given** a time before the genesis revision's commit time, **When** a statement is run as of it, **Then** it fails
   with an error that says there was no graph yet. It does not return no rows.
4. **Given** a revision id that does not exist in the ledger, **When** a statement is run as of it, **Then** it fails
   with an unknown-revision error.
5. **Given** a write clause (`CREATE`, `MERGE`, `SET`, `DELETE`, `REMOVE`) in a statement run as of a revision,
   **When** it runs, **Then** it is refused before anything is written.
6. **Given** a graph larger than the reconstruction bound (default 250,000 entities, spec 213 FR-036), **When** a
   statement is run as of a revision, **Then** it is refused with the bound and the estimated size. It is never
   answered from a truncated graph.
7. **Given** no as-of scope, **When** any existing statement runs, **Then** it behaves exactly as in 4.7.2: the
   openCypher conformance suite passes with the same count, and no ledger storage is touched.
8. **Given** a statement as of a revision that precedes a redaction, **When** it runs after the redaction, **Then** the
   redacted content is absent from the answer, as reconstruction already shows (ADR-0013), and the result says that
   redaction touched revisions at or before the one served.
9. **Given** an as-of read of a revision on a graph with an unreadable item the statement depends on, **When** it runs,
   **Then** story 2 scenario 6 applies.

---

### User Story 4 - What changed between two revisions, in review terms (Priority: P2)

A reviewer asks what is different between revision 12 and revision 19 and gets a list in the terms they decide with:
what was **added**, what **changed** (with before and after), what is **missing** (was there, now gone), and, because of
story 2, what became **unreadable** and what was **resolved**.

**Why this priority**: spec 213's diff is correct and complete but speaks in create, set and delete records. Review,
approval and automated checks want a stable vocabulary.

**Independent Test**: commit a known sequence by hand, work out the five groups for two revisions on paper, and compare
with the report. Compare the report for (A, B) with the report for (B, A).

**Acceptance Scenarios**:

1. **Given** two revisions, **When** the diff report is requested, **Then** each net change is in exactly one of
   `added`, `changed`, `missing`, `unreadable`, `resolved`, ordered by the diff's existing total order.
2. **Given** the report for (A, B) and for (B, A), **Then** `added` and `missing` swap, `changed` swaps before and
   after, and `unreadable` and `resolved` swap with each other where the item had a value or absence on the other side.
3. **Given** the report for (R, R), **Then** every group is empty.
4. **Given** a node deleted and re-created with the same identifier between A and B, **Then** the report keeps 213's
   lifecycle rule: it appears as `missing` and `added`, not as `changed`.
5. **Given** a relationship entry, **Then** it carries `rel_info` (spec 215), so the report is readable without parsing
   the entry's before and after.
6. **Given** a diff over history that includes a redaction, **Then** redacted records contribute nothing and the report
   says how many records in the range were redacted, so a reader knows the report may be incomplete by design.
7. **Given** the same two revisions diffed twice, **Then** the two reports are byte-identical.

---

### User Story 5 - A commit that breaks a shape is rejected (Priority: P2)

An application registers a shape on its ledger: "an edge of type `T` must have a source of class `A` and a target of
class `B`". A commit that would create such an edge between the wrong classes is rejected, with a report that says which
operation, which entity and which shape, and nothing is recorded.

**Why this priority**: a history that anyone can fill with anything is a log, not a controlled record. A gate at the
commit is where a constraint costs least.

**Independent Test**: register the shape above. Commit a changeset with a conforming edge: it commits. Commit one with a
target of the wrong class: rejected, head unchanged, report names the operation index and the shape. Commit a changeset
that removes class `B` from the target of an existing `T` edge: rejected too.

**Acceptance Scenarios**:

1. **Given** a registered shape and a conforming changeset, **When** it commits, **Then** it commits as before and the
   revision records which shape set (by content digest) it was validated against.
2. **Given** a changeset that leaves a registered shape violated, **When** it commits, **Then** it is rejected with a
   validation error carrying the report (shape, focus entity, constraint, message, and the operation index that
   produced the violating state where it can be named), no revision is created, the head is unchanged, and the
   materialized view and the derived-index staleness signal are unchanged (spec 213 FR-007).
3. **Given** a change to one end of an edge (a label removed from a target) that makes an existing edge violate an edge
   shape, **When** it commits, **Then** it is rejected. Validation covers the entities a changeset touches and the
   entities that shapes tie to them, not only the entities it names.
4. **Given** existing content that already violates a shape when the shape is registered, **When** it is registered,
   **Then** registration succeeds and reports the existing violations. Later commits that do not touch the violating
   entities are not blocked by them.
5. **Given** a ledger with a shape registered and the optional SHACL validator not installed, **When** a changeset
   commits, **Then** the commit is refused with an error saying so. It is not allowed to pass unvalidated.
6. **Given** validation that itself fails to run (an error in the validator, a malformed shape), **When** a changeset
   commits, **Then** the commit is rejected with an error that says validation could not be performed, which is a
   different error from a violation (story 2: could not look is not "conforms").
7. **Given** the system's own revisions (genesis, adoption, seal, redaction), **When** they commit, **Then** they are
   not rejected by shapes. An adoption that records content breaking a shape succeeds and carries the violation report in
   its record.
8. **Given** shapes registered, changed or removed, **When** that happens, **Then** it is recorded in the ledger, so the
   shapes in force at any revision can be read back, and an as-of read or a verification of that revision uses them.
9. **Given** two writers, one committing a changeset that conforms to the shapes at head `H` and another committing at
   `H` as well, **When** both commit with `expected_head = H`, **Then** exactly one wins, as in spec 213, and the loser
   is re-validated against the new head when it retries. Validation is never run against a head that moved.

---

### User Story 6 - Recording the same state again creates nothing (Priority: P3)

An application re-reads a system on a schedule and records what it finds. Most runs find the same state as before. A run
that finds nothing new must not add a revision, or the history fills with identical entries and the diffs get noisy.

**Why this priority**: spec 213's idempotency covers a retry of the same request. This covers the same state arriving
as a new request, with a different key or none, which is what a scheduled reader does.

**Independent Test**: commit a changeset, then commit a differently-keyed changeset that sets the same labels,
properties and qualifiers and creates the same relationships. The head and the history length are unchanged.

**Acceptance Scenarios**:

1. **Given** a changeset every operation of which leaves the graph as it is (spec 213 FR-009c), **When** it commits,
   **Then** no revision is created, the head is unchanged, the call returns the current head and says the state was
   unchanged, and the observation metadata of that call (story 8) is not stored.
2. **Given** a changeset where some operations change something and some do not, **When** it commits, **Then** one
   revision is created, holding records for the changes only (as in 213).
3. **Given** a changeset that marks an item unreadable which is already unreadable, **When** it commits, **Then** it is
   unchanged. Marking an unreadable item unreadable again with a different reason is also unchanged, because the reason
   is not state.
4. **Given** unchanged commits, **When** the statistics view is read, **Then** a counter of unchanged commits has risen
   and the revision count has not.
5. **Given** an unchanged commit with an idempotency key, **When** the same key is submitted again, **Then** it is
   again unchanged. A key binds only to a revision that was created (spec 213 FR-021).
6. **Given** an unchanged commit while another writer changes the graph, **When** the other writer's commit lands
   first, **Then** the unchanged commit is evaluated against the new head, so a state that was the head state a moment
   ago and no longer is does produce a revision.

---

### User Story 7 - History stays append-only, and redaction is honest about what it touches (Priority: P3)

A compliance owner needs the guarantee stated and tested: no operation edits or deletes a revision, the single
exception is the redaction ADR-0013 defines, and a redaction leaves the chain valid. Where redaction does cost
something (a historical state root that can no longer be recomputed), the cost is stated.

**Why this priority**: the chain makes append-only checkable; this story makes sure the one allowed exception does not
quietly break it.

**Independent Test**: erase and redact one of two tenants in a ledger with a chain. Chain hashes of every revision are
byte-identical to their values before. `verify()` reports the chain intact and the store equal.

**Acceptance Scenarios**:

1. **Given** the public ledger interfaces, **When** every one is examined, **Then** none edits, reorders or deletes a
   revision or a record, and a test attempts each of SQL update, SQL delete, object save and object delete against
   committed revisions and records and sees each refused (spec 213 FR-023, extended to the new chain and digest
   fields).
2. **Given** a ledger with a chain, **When** a tenant is redacted (ADR-0013), **Then** no revision's chain hash changes,
   because the chain covers only what redaction leaves in place and a tombstone keeps the record digest.
3. **Given** the same redaction, **When** `verify()` runs, **Then** it reports the chain intact and the store equal.
4. **Given** a revision whose state root was recorded before the redaction and whose state included the redacted
   content, **When** `verify()` runs after the redaction, **Then** it reports that root as `redacted`: it is still
   covered by the chain, so it is proven unaltered, but it cannot be recomputed from the history that remains. It is
   neither a pass nor a failure of the recomputation.
5. **Given** the roots of revisions committed after the redaction, **When** `verify()` runs, **Then** they recompute and
   pass.
6. **Given** a redaction, **Then** the redaction revision records which seqs now hold roots that cannot be recomputed,
   so the fact is in the history and not only in the verifier's output.
7. **Given** the only exception to immutability (ADR-0013), **When** this feature is added, **Then** it is still the only
   one: the new digest and chain columns are as immutable as the columns they sit beside, including under redaction.

---

### User Story 8 - A revision says where its state was read from (Priority: P3)

An application records a state it read from another IRIS instance, over a particular connection. Months later, the
ledger must say which instance and which connection the state came from, and when it was read.

**Why this priority**: provenance is the other half of "where did this come from". The ledger records who committed
(actor) and under which database user (`conn_user`, spec 213 FR-022a); it does not record where the content was read.

**Independent Test**: commit with an observation (instance label, connection descriptor, read time); read the revision
back; filter history by instance; export PROV-O for the range and find the fields.

**Acceptance Scenarios**:

1. **Given** a changeset with an observation, **When** it commits, **Then** the revision carries the instance label, a
   connection descriptor (a short structured value naming how the state was reached: for example the kind of
   connection, the endpoint label and the namespace) and the read time the caller supplied.
2. **Given** a revision, **Then** the read time is separate from the commit time. The commit time stays
   system-assigned (spec 213 FR-022) and is the only time used to order history or serve as-of reads. The read time
   is never used for either.
3. **Given** `history()`, **When** filtered by instance label, **Then** only revisions with that label are returned, in
   sequence order, with the filter applied in the query (as 216 does for `source`).
4. **Given** a revision with no observation, **Then** it reads as having none. It is never defaulted to the committing
   connection, because the committing connection is `conn_user` and says something else.
5. **Given** a redaction that clears a revision's free text (ADR-0013), **When** it runs, **Then** it clears the
   observation fields too, since an instance label can name a tenant.
6. **Given** the PROV-O export (spec 264), **When** it is written, **Then** a revision that still holds an observation
   carries it, and one that was cleared carries none. The connection descriptor is exported only as its kind and
   endpoint label, never a credential. A descriptor that holds a secret is refused at commit.
7. **Given** two revisions that differ only in observation, **When** diffed, **Then** the diff is empty: observation is
   revision metadata, not graph state.

---

### Edge Cases

- **Empty ledger and genesis only**: the chain has one link; `verify()` passes; the state root of an empty graph is a
  defined value in the published test vectors.
- **A ledger enabled before 4.8.0**: sealed once (FR-006); the sealing is a revision, never a rewrite of an earlier one.
- **A revision row present but its records missing** (or records present and the row missing): named by `seq`, as a
  missing-record or missing-revision failure, never as a successful chain with fewer items.
- **A record whose digest was never stored** (written by 4.7.x): the seal computes it. After the seal no record lacks
  one; a record that lacks one afterwards is a failure.
- **A tombstone**: contributes its stored digest to the chain, as the original record would; the chain does not need
  the content to verify.
- **Unreadable under a relationship whose endpoint is unreadable**: the relationship's own state is unaffected; the
  endpoint is unreadable.
- **A node marked unreadable, then a property set on it**: the property set is recorded; the node's unreadable state
  covers what is not otherwise known and ends when a changeset resolves it. The plan states the exact rule; the spec
  requires only that a state with both is representable and hashes deterministically.
- **As-of read at the head while a commit is in flight**: it serves the head observed when the read started and says
  which.
- **As-of read by time when several revisions share a millisecond**: ordered by `seq`; the rule in story 3 scenario 2
  applies.
- **Shapes and unreadable items**: a shape that needs an item that is unreadable cannot be shown satisfied. The commit
  is rejected with a could-not-validate error naming the item (story 5 scenario 6), unless the shape is registered with
  an explicit allowance for unreadable. [Plan decision; default rejects.]
- **Idempotent re-record racing a changing graph**: story 6 scenario 6.
- **An observation whose connection descriptor contains a credential**: refused at commit.
- **Large state root update**: a one-entity change in a graph of 100,000 entities must not rehash the graph (SC-005).
- **Two ledgers (two namespaces)**: independent chains, anchors and shapes.
- **A backup restore that returns an older ledger**: a held anchor then reports "chain shorter than the anchor", which
  is the correct finding.

## Requirements _(mandatory)_

### Functional Requirements

#### Hash chain and verification (story 1)

- **FR-001**: Every mutation record MUST have a stored record digest: SHA-256 of its canonical JSON, computed by the
  function ADR-0013 already uses for tombstones. A tombstone MUST keep the same digest the record had.
- **FR-002**: Every revision MUST have a chain hash, computed at commit under the head lock, from the previous revision's
  chain hash and the revision's chained facts (FR-004). The genesis revision's previous hash is a defined constant.
- **FR-003**: The chain hash MUST be a function of content only. It MUST NOT depend on the revision id, which is random.
- **FR-004**: The chained facts MUST be exactly the facts that redaction leaves in place: `seq`, kind, commit time,
  actor, actor type, connection user, operation count, the record digests in ordinal order, and, if recorded (FR-009),
  the state root. Fields redaction clears (message, source, correlation id, idempotency key, observation fields) MUST NOT
  be chained. A test MUST assert that a redaction leaves every chain hash unchanged. [Open question 1.]
- **FR-005**: `verify()` MUST check, and report separately: (a) the chain (record digests against records, links against
  stored hashes, order and completeness of `seq`); (b) recorded state roots against recomputation (FR-010); (c) the store
  against replay, as today. Its report MUST name, for each failure, the `seq` and `revision_id`, the record ordinal where
  the failure is in a record, the failure kind, and the value found and the value expected.
- **FR-006**: A ledger that has history from before the chain existed MUST be sealed by one revision of kind `seal`,
  committed once, which computes record digests and chain hashes for the existing revisions and records the anchor at
  the seal. The seal MUST NOT edit any earlier revision's existing columns beyond filling the new digest and chain
  columns, once. `verify()` MUST report the first `seq` from which the chain is original and the span that was sealed.
  [Open question 3.] The seal MUST be made by `initialize_schema()`, the upgrade step run once per namespace, after the
  classes are deployed (decided 2026-12-03), with actor `system:ledger-seal`; setup's status MUST report it as
  `ledger_seal` (`sealed`, `none`, or `skipped` with a warning when the ledger is disabled, its chain damaged or the
  chain class missing), `initialize_schema(dry_run=True)` MUST report `would_seal` and write nothing, and a seal that
  fails MUST raise after the rest of setup is committed. A second setup and `ledger.seal()` MUST write nothing on a
  sealed ledger. The first commit or redaction on a ledger setup has not sealed MUST seal it in the same transaction.
- **FR-007**: The system MUST expose an anchor (head `seq` and chain hash) and accept one in `verify(anchor=...)`. A
  mismatch MUST be reported as one of: the chain is shorter than the anchor, or the hash at the anchor's `seq` differs.
- **FR-008**: The construction of the state root MUST be published as a standalone document in `docs/` with test vectors,
  and MUST be a language-neutral SHA-256 construction with these properties:
  - every node of the tree is a tagged value; the leaf, the interior node, and the unreadable leaf carry different tags;
  - an interior node's children are sorted by name, by the UTF-8 bytes of the name (code point order, never database
    collation), and each child contributes its length-prefixed name and its hash;
  - an item that could not be read has one defined leaf value, distinct from the leaf of every readable value
    (including the empty string) and from the absence of the child, and independent of the reason it was unreadable;
  - the tree is built from graph state only: node ids, labels, properties, and relationships by
    `(subject, predicate, object, graph)` with their qualifiers. It uses no ledger statement counter (as 263 D1), no
    revision id and no time.
- **FR-009**: Each revision SHOULD record the state root of the graph as it stands after the revision, computed
  incrementally from the previous root and the revision's records. If the budget (SC-005) cannot be met without
  checkpoints, the plan MAY record the root every N revisions and at the head, provided `state_root(revision)` can still
  compute any revision's root on demand from reconstruction. [Risk 1.]
- **FR-010**: The system MUST provide `state_root(revision)` for any revision and a documented way to compute the same
  root from a spec 263 export file, so that equality of the two is a test (SC-003).
- **FR-011**: Commits, redactions, adoptions and seals MUST keep the chain; no path may create a revision without a
  chain hash.

#### Could not look (story 2)

- **FR-012**: A changeset MUST be able to mark any item unreadable, with a reason code from a small closed set and an
  optional detail string. An item's unreadable state is distinct from a value (including the empty string) and from
  absence. The reason and detail are stored with the record and are not part of the state, the diff or the root.
- **FR-013**: Reconstruction, streaming reconstruction, replay, `compare` (the verification comparison), diff and export
  MUST carry unreadable through as a state of the item. None may drop an unreadable item or turn it into an empty value
  or an absent one. A read that returns a graph or rows MUST be able to report the unreadable items it depends on; a
  Cypher read that depends on one MUST fail naming it, unless the caller asks for the marker to be returned.
- **FR-014**: A ledger or verification read that fails MUST raise or return a result that says it could not look,
  naming what it could not read. This applies to the statement-identity lookup and the recording of verification
  results that `verify()` performs today, and to every reader added by this spec. No ledger code path may catch a read
  failure and continue as though nothing was found.
- **FR-015**: The spec 263 export MUST carry unreadable items under export format version 2. An importer that does not
  know version 2 MUST refuse the file before writing anything (263 FR-006). A reconstruction with unreadable items MUST
  NOT be written as version 1.
- **FR-016**: The current-view tables hold values only. What a plain, non-as-of read of the live graph shows for an
  unreadable item, and how it is made visible there, is Open question 2; whichever answer is chosen, as-of reads of the
  head (story 3) MUST be strict, and `verify()` MUST compare the live view with the replay with unreadable taken into
  account (a live value where the ledger says unreadable is a divergence).

#### As-of reads (story 3)

- **FR-017**: A read-only Cypher statement MUST be runnable as of a revision id, a `seq`, or a time, through `execute_cypher`
  and the equivalent engine call. The surface syntax is a plan decision. It MUST NOT change the meaning of any
  statement without the scope.
- **FR-018**: A time resolves to a revision by this rule: the revision just before the first revision, in sequence
  order, whose commit time is later than the given time. A time before the genesis commit fails; a time after the head
  resolves to the head. The result MUST report the revision that served the read.
- **FR-019**: A write clause in an as-of statement MUST be refused before anything is written.
- **FR-020**: The reconstruction size bound (213 FR-036) applies. Over it, the read is refused with the bound and the
  estimate, which is the largest the replayed graph got (a count of its entities, not the bound plus one). It MUST NOT
  answer from a truncated graph.
- **FR-021**: An as-of read MUST NOT modify the head, the history, the live graph or the staleness signal, and MUST NOT
  require the ledger to be enabled for reads without the scope.
- **FR-022**: As-of reads use transaction time. The temporal graph (event time, spec 213 FR-044) is not read through the
  scope; a statement that touches temporal edges under an as-of scope MUST be refused with a clear error rather than
  mixing the two times. Temporal edges are not in the ledger (temporal writes create no revision), so a statement that
  reads any relationship, in any form (`r.ts`, `r['ts']`, `properties(r)`, `count(r)`, a bare pattern), is refused when
  the namespace holds a temporal edge; a statement that reads nodes only is answered.

#### Diff (story 4)

- **FR-023**: The diff report MUST group every net change into exactly one of `added`, `changed`, `missing`,
  `unreadable`, `resolved`, ordered by 213's total order, and MUST keep 213's lifecycle rule for nodes and
  relationships.
- **FR-024**: The report MUST be a view over `DiffEntry` (spec 215), with no change to the existing wire format.
  `diff(A, B)` and `diff(B, A)` MUST be inverses under the swaps in story 4 scenario 2; `diff(R, R)` MUST be empty.
- **FR-025**: A report over a range containing redacted records MUST state how many records were redacted.
- **FR-026**: Two reports of the same pair MUST be byte-identical.

#### SHACL at commit (story 5)

- **FR-027**: A ledger MUST accept registered shapes (SHACL Core). Registering, changing and removing them MUST be
  recorded in the ledger, and the set in force at any revision MUST be retrievable.
- **FR-028**: A changeset MUST be validated against the shapes in force before it is recorded. A violation MUST reject
  the whole changeset with a report, and leave head, history, view and staleness signal as they were (213 FR-007). The
  report names the shape, focus entity, constraint and message, and the operation index where it can be determined.
- **FR-029**: Validation MUST cover the entities the changeset touches and the entities that shapes tie to them, so a
  change to one end of an edge is caught by an edge shape.
- **FR-030**: Validation MUST be performed against the head the commit will be serialized after. If the head moved, the
  commit MUST be re-validated or rejected as stale (213 FR-015); it MUST NOT be recorded on the strength of a
  validation made against an earlier head.
- **FR-031**: If shapes are registered and validation cannot run (the validator is not installed, it errors, a shape is
  malformed), the commit MUST be rejected with a could-not-validate error, distinct from a violation. It MUST NOT
  pass unvalidated.
- **FR-032**: Genesis, adoption, seal and redaction revisions MUST NOT be rejected by shapes. An adoption or genesis that
  records content breaking a shape MUST carry the report in its record.
- **FR-033**: Registering a shape on content that already violates it MUST succeed and report the violations;
  violations on entities a later changeset does not touch MUST NOT block that changeset.
- **FR-034**: A revision MUST record the content digest of the shape set it was validated against, or that none was in
  force.

#### Idempotent re-record (story 6)

- **FR-035**: A changeset that changes nothing (every operation leaves the graph as it is) MUST create no revision, MUST
  NOT move the head, and MUST report that the state was unchanged along with the current head. A changeset that changes
  something MUST create one revision recording the changes only.
- **FR-036**: Unchanged is decided against the head at serialization time, under the head lock, never against an earlier
  read of it.
- **FR-037**: Marking an item unreadable that is already unreadable, with any reason, MUST be unchanged.
- **FR-038**: The statistics view and the engine status MUST count unchanged commits separately from revisions.
- **FR-039**: A key supplied with an unchanged commit MUST NOT bind (213 FR-021: keys bind to created revisions only).

#### Append-only and redaction (story 7)

- **FR-040**: No public interface may edit, reorder or delete a revision or a record. The storage MUST refuse in-place
  update and delete of committed revisions and records, including the new digest and chain columns, through the SQL
  and object paths, with a test for each (213 FR-023).
- **FR-041**: The redaction of ADR-0013 MUST remain the only exception, and MUST NOT change any chain hash.
- **FR-042**: After a redaction, `verify()` MUST report the chain intact and the store equal, and MUST report each
  recorded state root it can no longer recompute as `redacted`, not as pass or fail.
- **FR-043**: The redaction revision MUST record which seqs hold roots that can no longer be recomputed.

#### Observation (story 8)

- **FR-044**: A changeset MAY carry an observation: an instance label, a connection descriptor and the time the caller
  read the state. All are caller-asserted. The commit time stays system-assigned and is the only time used for order and
  as-of reads.
- **FR-045**: A revision without an observation MUST read as having none; nothing is defaulted from the committing
  connection.
- **FR-046**: `history()` MUST filter by instance label in the query, alongside the filters of spec 216.
- **FR-047**: Redaction MUST clear a revision's observation fields along with its free text. They are not chained
  (FR-004).
- **FR-048**: A connection descriptor MUST be refused at commit if it contains a credential. The PROV-O export
  (spec 264) MUST carry the instance label, read time and descriptor kind and endpoint label for revisions that hold
  them, and MUST NOT carry anything else from the descriptor.
- **FR-049**: Observation is revision metadata. It MUST NOT enter the state, the diff or the state root.

#### Compatibility

- **FR-050**: With no ledger enabled, all existing interfaces and storage behave as in 4.7.2 and no ledger data is
  created. With a ledger enabled and none of the new features used, existing commits, reads and idempotency behave as
  in 4.7.2, except that revisions now carry the chain.
- **FR-051**: The changes to the wire contract (`changeset.schema.json`, the ledger API contract, and the export format)
  MUST be documented in the contract files, the user guide section on the ledger, the data-formats document and the
  changelog, and MUST keep every 4.7.x reader working on files and calls that do not use the new features.

### Key Entities _(include if feature involves data)_

- **Record digest**: per mutation record, SHA-256 of its canonical JSON. Survives redaction.
- **Chain hash**: per revision. Content-only.
- **Anchor**: (head `seq`, chain hash); held by the caller.
- **State root**: per revision (or computed on demand), over graph state only.
- **Unreadable marker**: an item's third state, with a reason code and detail kept as metadata.
- **Diff report**: five groups over `DiffEntry`.
- **Shape set**: registered SHACL shapes, recorded in the ledger, identified by content digest.
- **Validation report**: shape, focus entity, constraint, message, operation index.
- **Observation**: instance label, connection descriptor, read time; revision metadata, redactable.
- **Seal revision**: the once-only revision that gives a pre-4.8.0 ledger a chain.

## Success Criteria _(mandatory)_

### Measurable Outcomes

- **SC-001 Chain, tamper and loss**: On a ledger of at least 1,000 revisions, an unmodified ledger passes `verify()` in
  100% of trials, and each of these injected faults is reported with the exact `seq` (and ordinal for a record fault):
  one altered record value, one altered chained revision field, one revision row removed from the middle, one
  revision inserted, two revisions swapped. 100% detection and 100% correct naming over at least 50 trials per fault
  kind at random positions.
- **SC-002 Bulk-loaded graphs**: A ledger enabled over a bulk-loaded graph verifies `equal` with the chain intact, in
  100% of trials over graphs with edges, edges in named graphs, and qualifiers. Fails until the dependency lands.
- **SC-003 Published construction**: An independent implementation written from the published document alone, without
  importing IVG, reproduces every state root in the published test vectors (including the empty graph, a value equal to
  the empty string, an unreadable item, non-ASCII and newline values, and sort-order cases) and the root IVG reports for
  a 1,000-node, 5,000-relationship graph, computed from its spec 263 export file. 100% equality.
- **SC-004 Redaction keeps the chain**: Erase and redact one of two tenants in a ledger of at least 1,000 revisions: every
  chain hash is byte-identical before and after; `verify()` reports chain intact and store equal; every historical state
  root that cannot be recomputed is reported `redacted`, and every other root passes.
- **SC-005 Cost of the chain** (a budget test, not a benchmark): committing a one-entity change to a graph of 100,000
  entities hashes a number of tree nodes bounded by the depth of the changed path plus the width the construction
  allows, not by the graph's size; the test asserts the count of hash operations per commit. Commit latency for a
  100-operation changeset stays within spec 213 SC-004 (95th percentile at most 500 ms), and the median overhead over
  4.7.2 for the same changeset is at most 25%. [The 25% is a starting ceiling, set from the first measurement and
  ratcheted.]
- **SC-006 Unreadable never becomes absent**: A test over the four items in story 2's independent test (value, empty
  string, unreadable, absent) shows four different results from each of `reconstruct`, an as-of read at the revision,
  a diff against the empty graph, an export, and the state root. A fault-injection run in which the ledger's own
  reads fail at random (statement-identity lookup, verification record, a revision row) never reports `equal`: 0
  false `equal` results in at least 200 injected failures.
- **SC-007 As-of correctness**: Over a ledger of at least 200 revisions with mixed creates, updates and deletes, the
  same ten fixed queries are run as of every 20th revision and as of ten times drawn at random. Each answer equals the
  answer computed independently from the hand-kept expected state for that revision. The live graph and head are
  byte-identical before and after. The openCypher conformance suite passes with the same count as 4.7.2.
- **SC-008 Diff**: For 100 random pairs of revisions, the report equals the hand-computed groups; `diff(B, A)` is the
  swap of `diff(A, B)`; repeated reports are byte-identical.
- **SC-009 SHACL gate**: Over 200 changesets (half conforming, half violating the edge-class shape in story 5, in both
  the direct way and the one-end-changed way), 0 violating changesets are recorded and 0 conforming ones are rejected;
  every rejection leaves head, history length, view and staleness signal unchanged. With the validator absent,
  100% of commits to a ledger that has shapes are refused.
- **SC-010 Re-record**: 1,000 repeats of one changeset under distinct keys create 0 revisions after the first; 1,000
  concurrent identical changesets create exactly one revision.
- **SC-011 Append-only**: Every attempted update or delete of a committed revision or record through the SQL and object
  paths is refused, for the old columns and the new digest and chain columns, except the one redaction path of
  ADR-0013, whose use leaves every chain hash unchanged.
- **SC-012 Observation**: A commit with an observation reads back with all three fields; `history()` filtered by
  instance label returns exactly the matching revisions with no Python-side filtering; a redacted revision returns none
  of the three; a descriptor containing a credential is refused in 100% of a fixed set of at least 10 credential
  shapes.
- **SC-013 Compatibility**: With no ledger, the unit suite, the openCypher conformance suite and the existing ledger
  end-to-end files pass with no new failures. With a 4.7.x ledger sealed by setup, the full history verifies and
  the existing read APIs return what they returned.
- **SC-014 Test-first**: Every user story has at least one end-to-end test against the project's enterprise container
  that fails before the work and passes after. The answers in these tests come from the hand-kept expected state, not
  from the system's own output.

## Assumptions

- The ledger's existing guarantees (atomic commit under the head lock, immutability triggers, ADR-0013's single
  exception) are in force and are not redefined here.
- SHA-256 is the digest throughout, as in ADR-0013. No signing or key management is in scope: the chain detects any edit
  that is not accompanied by recomputing every later link, and an anchor held outside IVG detects a full rewrite. It does
  not prove who wrote a revision (actor stays caller-asserted, spec 213 FR-022a).
- The shape language is SHACL Core and the validator is the optional one the project already declares in its extras. It
  is not made a hard dependency; story 5 scenario 5 is what happens without it.
- Unreadable reasons come from a small closed set (for example: error, timeout, refused, unavailable). The plan fixes
  the set; the root does not depend on it.
- An as-of read is served from a reconstruction, so it is bounded by the reconstruction bound. Serving large graphs
  from checkpoints is a later optimization (213 "Compact snapshots").
- Spec 263 and spec 264 are building in 4.8.0 as well; this spec amends them only where stated (export version 2,
  observation fields in the PROV-O export).
- The number 265 was the next free in the main checkout's `specs/` on 2026-11-29. Renumber at merge if another draft took it.

## Risks

1. **Cost of the state root.** A tree whose interior nodes hold every child, sorted by name, rehashes a whole level when
   one child changes. For a graph of 100,000 nodes that is a hash over 100,000 child entries per commit. The
   construction is published once and changes every root if it changes later, so a fan-out layer (grouping children by
   a fixed-width prefix of the name, for example) must be decided before publication, not after. SC-005 is the test
   that decides it. The fallback is FR-009's checkpointed roots.
2. **Validation inside a commit.** The head lock lives in the server's transaction; the SHACL validator is a Python
   library. Validating against a projected state and then committing with the head as `expected_head` (FR-030) keeps
   the guarantee without a Python callback in the transaction, at the price of a retry when the head moves. The plan
   confirms it.
3. **Unreadable and the live tables.** The live tables hold values only; the stories above keep the live view's meaning
   unchanged (Compatibility-First) and make as-of reads of the head the strict way to see unreadable. Open question 2.
4. **Sealing an old ledger** puts a revision in an existing history without rewriting it. Anyone comparing a ledger
   across the upgrade sees one extra revision of kind `seal`.

## Dependencies

- **The bulk-load fix (separate work, not part of this spec).** The bulk loader's edge phase writes rows without
  index maintenance, and today the ledger's genesis and `verify()` disagree on them. Story 1 scenario 2 and SC-002 pass
  only after that defect is fixed. They are written here so that they fail until then.
- Spec 263 (header line, version refusal, identity without `stmt_id`): the state root and export version 2 build on it.
- Spec 264 (PROV-O revisions): story 8 adds fields to it.
- The reconstruction of spec 213 (FR-035 to FR-037) and its bound.
- The enterprise test container for end-to-end tests, per the repository testing rules. No scratch namespace is created
  by this draft.

## Out of Scope

- **Branches, tags and merge.** Named non-goals for 4.8.0. Nothing here may assume a single head is a global invariant of
  storage (spec 213 "Extension Points"); the chain is linear.
- Digital signatures, key management, and proof of authorship.
- Cross-instance replication of the chain, or a service that holds anchors.
- Bitemporal valid time; event time through as-of scopes (FR-022).
- Serving as-of reads from checkpoints for graphs above the reconstruction bound.
- A procedure call (`CALL db.labels()`, `CALL ivg.vector.search(...)`) in an as-of statement. Procedures run in the
  engine over the live graph (its `^KG` indexes, its vector indexes, its Python code); the scratch tables hold only the
  four data tables and the translator is given no procedures, so no procedure can be pointed at them. They are refused
  by name. A subquery `CALL { ... }` is not a procedure and is answered.
- A shortest-path pattern (`shortestPath`, `allShortestPaths`) and a `DISTINCT` aggregate over a variable-length walk in
  an as-of statement. The engine answers them by a walk over the live adjacency indexes. They are refused by name. A
  variable-length pattern that SQL expands over the reconstruction (`CY_VLP_PATHS` reads the edge table it is given,
  which is the scratch one) is answered.
- Version-aware graph algorithms and as-of reads through interfaces other than `execute_cypher` and its engine call.
- A user interface.
- SHACL beyond Core; shapes over temporal edges.
- Changing the redaction design of ADR-0013 beyond what story 7 states.

## Open questions

Three, for the maintainer. All three are decided, each as recommended. Question 1 was decided on 2026-11-29: no, the chain does not cover a revision's free text. Question 2 was decided the same day: a plain live read keeps showing an unreadable item as absent. Question 3 was decided the same day: one `seal` revision.

1. **Does the chain cover a revision's free text (message, source, correlation id, idempotency key, observation)?**
   **Decided 2026-11-29: no.** Recommended: no. Chain only what redaction leaves in place, so a redaction never changes a chain hash. Cost: the
   free text of a revision is not tamper-evident. Alternative: chain a digest of it, which a redaction then has to keep,
   and which lets a guesser confirm a low-entropy value (ADR-0013 already accepts this for records, not for text).
2. **What does a plain, non-as-of read of the live graph show for an unreadable item?** **Decided 2026-11-29: as today, absent.** Recommended: today's behaviour
   (the item reads as absent) with the strict read being an as-of read at the head and a `ledger.unreadable_items()`
   listing, because the live tables hold values only and changing every existing read is a compatibility break. This is
   the one place "could not look" still looks like "absent", and the spec says so. Alternative: a warning on every live
   read that touches a node with an unreadable item.
3. **How is a ledger from before 4.8.0 given a chain?** **Decided 2026-11-29: one `seal` revision.** Recommended: one `seal` revision, the chain is computed over
   the existing history once, and the report states the sealed span as covered only from the seal on. Alternative:
   require a rebuild into a new ledger, which keeps the chain original throughout and loses the old revision ids.

## Estimate (rough, for sizing; one engineer, in working days)

| Story                                    | Estimate                                                                                                                                                                                      |
| ---------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1 Chain, `verify()`, published root      | 10 to 15 days. New columns and digests, chain at commit and in redaction, seal, rebuilt `verify()`, construction document, vectors, independent implementation. The root's cost decides the top of the range. |
| 2 Could not look                         | 8 to 10 days. Touches the record format, replay, compare, reconstruct, diff, export (version 2), and the removal of the silent catches in `verify()`.                                         |
| 3 As-of reads in Cypher                  | 7 to 10 days. A scope in the translator and engine call over reconstruction, the direction-symmetry gate and the conformance suite.                                                           |
| 4 Diff report                            | 2 to 4 days. A view over the existing diff plus the two unreadable groups.                                                                                                                    |
| 5 SHACL at commit                        | 6 to 9 days. Shape registration as ledger records, validation scope across edge ends, the validate-then-commit-with-head flow, could-not-validate handling.                                    |
| 6 Idempotent re-record                   | 2 to 3 days, after the first test pins today's behaviour for an all-no-op changeset.                                                                                                          |
| 7 Append-only and redaction              | 3 to 5 days. Mostly tests and the redaction revision's note; the chain was designed for it.                                                                                                   |
| 8 Observation                            | 3 to 4 days. Fields, filter, redaction clearing, PROV-O amendment, credential refusal.                                                                                                        |

About 41 to 60 working days in all. Stories are independent in the order of the table with two exceptions: story 7 needs
story 1, and the unreadable groups of story 4 need story 2. A cut that ships 1, 2, 4, 6, 7 and 8 first and leaves 3 and
5 for a following release is about 28 to 41 days.
