<!-- markdownlint-disable MD013 -->

# Feature Specification: Byte-stable ledger export

**Feature Branch**: `263-byte-stable-ledger-export`
**Created**: 2026-11-26
**Status**: Draft, D1 settled; worker w263-export started 2026-11-26
**Release**: IVG 4.8.0 (planned; no date until this spec is sized)
**Input**: The ledger's NDJSON export (`ledger.export_reconstruction`) is meant to be a text form of a graph that a
version-control system can diff. Two ledgers that hold the same graph should write the same bytes. Today they do not,
because every relationship line carries `stmt_id`, a counter the ledger assigns (`^IVG.Ledger("stmtNext")`).

## Findings behind this spec (read from 4.7.1, 2026-11-26)

- `iris_vector_graph/ledger/export.py` already sorts nodes by id, relationships by `(s, p, o, graph, stmt_id)`, and
  writes labels, props and quals sorted, with `sort_keys=True` and compact separators. The only value that depends on
  how a ledger was built is `stmt_id`.
- `stmt_id` is assigned from a counter in `LedgerApply.cls` (line 162). It identifies a relationship across revisions
  inside one ledger and survives qualifier changes. It means nothing outside that ledger.
- `import_graph_ndjson` (`iris_vector_graph/_engine/snapshot.py`) never reads `stmt_id`. It also warns and skips a line
  whose `type` it does not know, so a header line needs an import change.
- The contract `specs/213-graph-revision-ledger/contracts/changeset.schema.json` (`ExportLine`) lists `stmt_id` as
  required on a `rel` line. That contract changes with this spec.
- The file is opened without `newline=`, so on Windows `\n` is written as `\r\n`: the same graph would differ between
  operating systems.
- The sort key falls back on `stmt_id` to order two statements that share `(s, p, o, graph)`. Spec 213 puts parallel
  relationships out of scope for the ledger, but the order must still not depend on a counter if one appears.

## User Scenarios & Testing

### User Story 1 - The same graph exports to the same bytes (Priority: P1)

A person keeps a graph's text form in version control. They rebuild the graph in a fresh IVG instance, export it, and
expect `git diff` to show nothing when the graph has not changed.

**Why this priority**: the whole value of a text form is a diff that shows only real changes.

**Independent Test**: build one graph three ways in three fresh instances (one changeset per operation; one changeset
for all operations; all operations in a different order), export each, compare the files byte for byte.

**Acceptance Scenarios**:

1. **Given** three fresh ledgers built from the same graph in different ways, **When** each is exported, **Then** the
   three files are byte-identical.
2. **Given** a graph exported, imported into a fresh graph and exported again, **When** the two files are compared,
   **Then** they are byte-identical.
3. **Given** a graph that changes one property, **When** it is exported before and after, **Then** the files differ on
   that node's line only.
4. **Given** two statements with the same subject, predicate, object and graph and different qualifiers, **When** the
   graph is exported twice in different build orders, **Then** the two lines appear in the same order both times.

---

### User Story 2 - The file says what format it is (Priority: P1)

A tool that reads the export, now or after a later change, needs to know which format it holds.

**Independent Test**: read the first line of an export and of a file written by 4.7.1 with the current importer.

**Acceptance Scenarios**:

1. **Given** an export, **When** its first line is read, **Then** it is a header line naming the format and its version.
2. **Given** a file with a header whose version the importer does not know, **When** it is imported, **Then** the
   import refuses with a message naming the version, and writes nothing.
3. **Given** a file written by 4.7.1 (no header, `stmt_id` on each relationship), **When** it is imported, **Then** it
   imports as before.

---

### User Story 3 - Redaction and erasure elsewhere do not change this graph's bytes (Priority: P2)

A deployment redacts or erases one tenant. Another tenant's export must not change.

**Acceptance Scenarios**:

1. **Given** two graphs in one ledger, **When** one is erased and redacted, **Then** the other graph's export is
   byte-identical to its export before.

### Edge Cases

- A property or label with non-ASCII text, an empty string, or a newline inside a value.
- An empty graph: the file holds the header line only.
- A statement in a named graph and the same tuple in the default graph.
- An export written on one operating system and compared on another.

## Requirements

### Functional Requirements

- **FR-001**: Two exports of the same graph state are byte-identical, whichever ledger holds it, however many revisions
  or batches built it, and in whatever order the operations ran.
- **FR-002**: The first line is a header: `{"format":"ivg-ledger-export","type":"header","version":1}` (keys sorted, as every line is by FR-005). It holds no
  time, host, namespace, revision id, sequence number or actor.
- **FR-003**: A `rel` line carries no `stmt_id` (decision D1). A relationship is identified in the file by
  `(s, p, o, graph)`.
- **FR-004**: Lines are ordered nodes first, by id, then relationships by `(s, p, o, graph, canonical quals)`, with
  `graph` null before any named graph. Ordering is by Unicode code point, not by database collation.
- **FR-005**: Every line is canonical JSON: sorted keys, compact separators, no escaping of non-ASCII. The file is
  UTF-8 without a byte-order mark, and every line ends in `\n` on every operating system.
- **FR-006**: `import_graph_ndjson` reads the header line without a warning, accepts version 1, and refuses a version it
  does not know before it writes anything. It still reads files without a header and files whose `rel` lines carry
  `stmt_id`.
- **FR-007**: `ledger.reconstruct`, `ledger.diff` and the streaming reconstruction keep `stmt_id` as their identity.
  Only the export changes.
- **FR-008**: The `ExportLine` contract, `docs/USER_GUIDE.md` section 10, `docs/setup/DATA_FORMATS.md` and the CHANGELOG
  state the new format. The CHANGELOG names the removal of `stmt_id` and what to do (nothing, for IVG's own importer;
  a reader of the file that used `stmt_id` takes `(s, p, o, graph)`).
- **FR-009**: `export_reconstruction` reports the same `nodes` and `rels` counts as before. The header is not counted.

### Key Entities

- **Export file**: header line, node lines, relationship lines. Text. Derived from one reconstruction.
- **Export line**: one JSON object per line, canonical form.

## Success Criteria

- **SC-001**: Three exports of one graph built three ways are byte-identical (US1 scenario 1), in a unit test over
  reconstructed state and in an E2E test over two fresh scratch namespaces.
- **SC-002**: Export, import into a fresh graph, export again: byte-identical.
- **SC-003**: 4.7.1 export files import with the same node and relationship counts as before.
- **SC-004**: The full unit suite, the TCK (3896 of 3896) and the existing ledger E2E tests pass unchanged except where
  they asserted `stmt_id` in an export.

## Assumptions

- The ledger holds no two statements with the same `(s, p, o, graph)` (spec 213, Out of Scope). The sort rule in FR-004
  keeps the output stable if one ever appears.
- Values in nodes and statements are strings (`_str_value`), so no number formatting enters the file.

## Out of Scope

- `export_rdf` (Turtle, N-Quads, JSON-LD) has no sort step today. Its byte-stability is a follow-up, measured first
  (decision D2).
- The engine-level `export_ndjson` in `_engine/snapshot.py` and `_engine/temporal.py`.
- A hash chain, PROV-O of revisions and SHACL at commit: separate specs.
- Putting the ledger's revision history in the file. The file holds a graph state, not its history.

## Decisions

- **D1 (Tom, 2026-11-26, "yes" to option A): drop `stmt_id` from the export.** Nothing in IVG reads it back, the
  tuple already identifies a relationship, and a content-derived id would repeat the tuple. Alternative: derive it, for
  example from a hash of `(s, p, o, graph)`.
- **D2: `export_rdf` stays out of this spec.** Measure its order stability first, then decide.
- **D3: an unknown header version, or a header of another format, is refused.** The alternative, reading what it can and warning, risks a silent
  misread of a future format.

## Test plan (test first)

1. Unit, `tests/unit/test_263_ledger_export_stable.py`: header first; no `stmt_id`; same state with different
   `stmt_id` values and insertion orders gives equal bytes; same-tuple statements order by quals; `\n` endings (open the
   file in binary); non-ASCII, empty and newline values; empty graph is the header only.
2. Unit: the importer reads a header, refuses an unknown version before writing, and reads a 4.7.1-style file.
3. E2E, two fresh scratch namespaces: build one graph three ways, export, compare bytes (SC-001); round trip (SC-002);
   erase and redact another graph in the same ledger, the first graph's export is unchanged (US3).
4. Gates: unit suite, TCK on both drivers, the existing ledger E2E files.
