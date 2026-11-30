<!-- markdownlint-disable MD013 -->

# Spec 264: PROV-O export of ledger revisions

**Status**: draft, decisions D1 to D3 settled by Tom (2026-11-26). Local only, no release assigned.
**Builds on**: spec 213 (revision ledger, "Out of Scope: PROV-O export of revision history"), spec 256 and ADR-0013 (redaction), spec 263 (byte-stable export).

## Why

IVG's PROV-O export (`_engine/prov.py`) describes temporal edges only. The ledger records who changed the graph, when,
with what message and source, and which nodes and relationships each revision created or deleted, but nothing exports
that as provenance. A tool that wants "the history of this requirement" as W3C PROV-O has to project `history()` and
`get_revision()` itself. This spec adds that projection, read-only, over data the ledger already holds.

## Decisions

- **D1 (scope): revisions plus what each touched.** Each revision becomes a `prov:Activity` with its `prov:Agent`; each
  node or relationship it created or deleted is linked to it. No property values, labels or qualifier values are
  exported, so the export cannot show content that redaction later removes.
- **D2 (redacted revisions): keep and mark.** A revision whose message, source, correlation id and idempotency key were
  cleared by redaction stays in the export with those fields absent and one marker, `ivg:redacted true`.
- **D3 (format): sorted N-Triples is the contract.** The same history gives the same bytes on any platform. Turtle is
  offered as a readable convenience with no stability promise.

## Requirements

- **FR-001** `engine.ledger.export_prov(path, *, nodes=None, since=None, until=None, format="nt")` writes the file and
  returns the counts (revisions, entities, triples). `nodes` is one node id or a list, and keeps only revisions that
  created, deleted or changed one of them and the relationships incident to them; `since` and `until` are revision ids
  that bound the range (inclusive). With none given it exports the whole history.
- **FR-002** Each revision is one `prov:Activity`. Its IRI is `urn:ivg:revision:<revision_id>`. Properties: `rdf:type
prov:Activity`, `prov:startedAtTime` and `prov:endedAtTime` both set to the commit time as `xsd:dateTime` in UTC with
  millisecond precision, `ivg:seq` (integer), `ivg:kind` (the revision kind), `ivg:opCount`.
- **FR-003** The actor of a revision is a `prov:Agent` with IRI `urn:ivg:agent:<actor_type>:<actor>` (percent-encoded),
  linked by `prov:wasAssociatedWith`. `ivg:actorType` carries the actor type. The connection user is not exported.
- **FR-004** `message`, `source` (as the JSON text), `correlation_id` and `idempotency_key` are exported as `ivg:message`,
  `ivg:source`, `ivg:correlationId`, `ivg:idempotencyKey` when present. A revision the redaction cleared carries none of
  them and `ivg:redacted "true"^^xsd:boolean`. A revision with no content cleared never carries the marker.
- **FR-004a** (added by spec 265 story 8, FR-048) A revision that still holds an observation also carries `ivg:instance`
  (the label), `ivg:readAtTime` (`xsd:dateTime`, UTC, millisecond precision, the time the caller read the state),
  `ivg:connectionKind` and `ivg:connectionEndpoint` (the connection descriptor's `kind` and `endpoint`), each when
  present, and nothing else of the descriptor. A part that looks like a credential is not written, whatever the stored
  column holds. A revision with no observation, or one a redaction cleared, carries none, and its other triples are
  unchanged byte for byte.
- **FR-005** A node a revision created is a `prov:Entity` `urn:ivg:entity/<node_id>` (the same IRI the temporal export uses),
  with `prov:wasGeneratedBy` the revision. A node it deleted gets `prov:wasInvalidatedBy`. A relationship is the entity
  `urn:ivg:rel:<s>:<p>:<o>:<graph>` (each part percent-encoded, graph empty for the default graph; `:` and not `|`, which an N-Triples IRI cannot hold), never the ledger's
  statement counter. It gets `prov:wasGeneratedBy` or `prov:wasInvalidatedBy` the same way. A label, property or
  qualifier change links the entity with `prov:wasInfluencedBy` the revision and exports no value.
- **FR-006** A record that redaction replaced by a tombstone names no entity and adds no link. The revision it belonged
  to is still exported (FR-004).
- **FR-007** N-Triples: UTF-8, `\n` on every platform, one triple per line, lines sorted by code point, no blank nodes,
  no duplicates, literals escaped per the N-Triples grammar. The file ends with one `\n` and has no header.
- **FR-008** Turtle (`format="turtle"`) needs the `[rdf]` extra and says so when it is missing. The N-Triples path needs
  no extra and imports no `rdflib`.
- **FR-009** A range that does not exist, or `since` after `until`, raises `ValueError` naming the argument; nothing is
  written. An empty ledger writes an empty file and returns zero counts.
- **FR-010** The export only reads. A before-and-after snapshot of the ledger tables and `^IVG.Ledger` is identical.
- **FR-011** Documentation: USER_GUIDE and SEMANTIC_LAYER describe the call and the mapping table; CHANGELOG entry under
  "Unreleased"; the existing temporal-edge export is untouched.

## Out of scope

- Property, label and qualifier values (D1). A hash chain over revisions (item 3 of 4.8.0). AS OF reads. SHACL at commit.
- Exporting the connection user or the idempotency key to a reader who has no business with it: both are exported only as
  FR-004 says; the connection user never.
- Changing `prov_export()` for temporal edges.

## Test plan

Tests first, answers worked out by hand.

- **Unit (no IRIS)**: a hand-built list of revisions and records (create, delete, set_prop, a redacted tombstone, two
  agents, a non-ASCII id, an id with `|` and `%`) gives an exact expected N-Triples text written in the test; shuffling
  the input gives the same bytes; the file is opened as UTF-8 with LF newlines; a cleared revision has the marker and no
  fields; a tombstone adds no link; a bad range raises before writing; no `rdflib` is imported on the N-Triples path.
- **Integration**: a ledger with three revisions by two actors exports the expected triples; scoping by node keeps the
  right revisions only; read-only snapshot check (FR-010).
- **E2E**: the same ledger exported twice, from a second connection and with a history page size of 1, gives identical bytes; two builds plus a third with operations in reverse order match once each revision's id and commit time (a random id and the wall clock, so never equal across builds) are replaced by the revision's position;
  a redacted revision still exports as marked and `verify()` still passes; the N-Triples file loads in `rdflib` and the
  triples match.
- **Gates**: affected unit files, the new integration and E2E files, existing ledger export tests; full unit suite
  before the commit; TCK not required (no translator change).

## Notes after the build

- `ivg:` is `urn:ivg:vocab/`. `ivg:source` is written as canonical JSON (sorted keys, compact).
- `ivg:redacted true` is written when the revision has at least one tombstone among its records; its free text is then withheld.
- Same bytes means the same ledger exported again, not the same history rebuilt: revision ids are random and commit times are wall clock.
