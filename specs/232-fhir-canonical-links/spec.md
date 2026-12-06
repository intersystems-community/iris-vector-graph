# Feature Specification: Canonical and JSON-sourced links in the FHIR graph

**Feature Branch**: `232-fhir-canonical-links`
**Created**: 2026-09-23
**Status**: Draft
**Input**: Spec 232 decision summary from the 2026-09-23 grilling session (canonical
edges, resolution rule, bookkeeping, `library` split, `json_links`, link report,
tests). Lands in 4.1.0 on top of spec 231.

## Context

Spec 231 projects a FHIR repository as a named graph. Its edges come only from
the repository's reference search parameters. Canonical references (a url with an
optional `|version`) are skipped, so every link between knowledge artifacts is
missing: PlanDefinition `definition` and the relatedArtifact parameters
(`composed-of`, `depends-on`, `derived-from`, `predecessor`, `successor`),
`instantiates-canonical`, MeasureReport `measure`, QuestionnaireResponse
`questionnaire`. Two more gaps sit outside the search index entirely: `library`
is indexed only as part of `depends-on`, and links carried in extensions such as
`cqf-library` have no search parameter at all.

This feature adds those links. 4.1.0 is unreleased, so there is no upgrade
migration.

## User Scenarios & Testing _(mandatory)_

### User Story 1 - Knowledge artifacts are linked by canonical url (Priority: P1)

A knowledge engineer loads PlanDefinitions, Libraries, ActivityDefinitions and
Measures into a FHIR repository that is registered as a graph. After sync, the
graph has an edge from each artifact to every local definition it names by
canonical url, and the same rule applies to patient-side resources that
reference definitions (CarePlan `instantiates-canonical`, MeasureReport
`measure`). When a canonical cannot be tied to exactly one local resource, the
graph records why instead of guessing.

**Why this priority**: Without canonical edges the knowledge half of a FHIR
repository is a set of disconnected nodes. Every other story builds on these
edges.

**Independent Test**: Load the knowledge fixture through the FHIR service, sync,
and check each canonical reference ends as either one edge or one unresolved row
with the expected reason.

**Acceptance Scenarios**:

1. **Given** Library L exists at versions 1.0.0 and 2.0.0, **When** a resource
   references `L|1.0.0` and another references `L|2.0.0`, **Then** each gets one
   edge to the matching version.
2. **Given** the same Library L, **When** a resource references `L|3.0.0`,
   **Then** no edge is created and the reference is recorded as
   `version-not-found`.
3. **Given** the same Library L, **When** a resource references `L` with no
   version, **Then** no edge is created and the reference is recorded as
   `ambiguous`.
4. **Given** Library M exists at a single version, **When** a resource
   references `M` with no version, **Then** it gets one edge to M.
5. **Given** no local resource carries a url, **When** a resource references it
   (for example an `http://hl7.org/fhir/...` core url), **Then** the reference is
   recorded as `no-definition`.
6. **Given** a CarePlan with `instantiates-canonical` pointing at a local
   PlanDefinition, **When** the graph syncs, **Then** the CarePlan has an edge to
   that PlanDefinition, unless `CarePlan.instantiates-canonical` is on the
   graph's denylist, in which case no edge and no unresolved row appear.
7. **Given** L 2.0.0 is deleted while a versionless reference to L is recorded
   as `ambiguous`, **When** the graph syncs, **Then** the same sync turns that
   reference into an edge to L 1.0.0.
8. **Given** M's url is edited from U1 to U2 and another resource already
   carries U1, **When** the graph syncs, **Then** references to U1 that were
   `ambiguous` resolve to the remaining carrier, and references to U2 re-resolve
   in the same sync.
9. **Given** a graph built only from the spec 231 demo cohort (no canonical
   references), **When** it is rebuilt with this feature, **Then** its nodes,
   edges and demo results are unchanged.

---

### User Story 2 - Links the search index cannot see (Priority: P2)

The same knowledge engineer expects `library` links to appear as `library`
edges, not folded into `depends-on`, and expects links carried in extensions
such as `cqf-library` on a PlanDefinition action to show up too. A graph owner
can add further links of the two supported shapes when registering the graph.

**Why this priority**: `library` and `cqf-library` are how CDS artifacts tie
logic to definitions. Without them, the dependency picture is wrong even after
User Story 1.

**Independent Test**: Load a PlanDefinition that has `library`, a relatedArtifact
`depends-on`, and a `cqf-library` extension on an action. Sync, then check edge
labels and each edge's recorded origin.

**Acceptance Scenarios**:

1. **Given** a PlanDefinition whose `library` names Library A and whose
   relatedArtifact `depends-on` names Library B, **When** the graph syncs,
   **Then** it has a `library` edge to A and a `depends-on` edge to B, and no
   `depends-on` edge to A.
2. **Given** a url that appears in both `library` and relatedArtifact
   `depends-on`, **When** the graph syncs, **Then** both a `library` edge and a
   `depends-on` edge exist.
3. **Given** a `cqf-library` extension on a nested PlanDefinition action,
   **When** the graph syncs, **Then** an edge exists from the PlanDefinition to
   the named Library, and its recorded origin is the extension link.
4. **Given** a graph registered with an extra link entry in either supported
   form, **When** the graph syncs, **Then** matching links become edges resolved
   by the User Story 1 rule.
5. **Given** a registration with a link entry in any other form, **When**
   registration runs, **Then** it fails with a message naming the bad entry and
   the two allowed forms.
6. **Given** a registered graph whose link list is changed, **When** the new
   list is applied, **Then** the graph is rebuilt.
7. **Given** a link entry that matches nothing in the repository, **When** the
   graph status is read, **Then** that entry's match count reads 0.

---

### User Story 3 - See how every canonical reference resolved (Priority: P3)

A graph owner debugging a missing link asks for a report of every canonical
reference in the graph, or for one source resource: which parameter or link it
came from, the url and version, and whether it became an edge (and to which
resource) or why not. The same report is available from the command line.

**Why this priority**: The resolution rules deliberately refuse to guess, so
owners need a way to see what was refused and why. Useful, but the graph is
correct without it.

**Independent Test**: After the User Story 1 fixture syncs, request the report
for the whole graph and for one source and compare rows and totals to the
fixture's expected outcomes.

**Acceptance Scenarios**:

1. **Given** a synced graph, **When** the owner requests the link report,
   **Then** each canonical reference appears once with source, parameter, url,
   version, origin and status, where status is the target resource or the
   unresolved reason.
2. **Given** a synced graph, **When** the owner requests the report for one
   source, **Then** only that source's references appear.
3. **Given** a synced graph, **When** the owner requests the report, **Then**
   totals are included per parameter and per link entry.
4. **Given** the command line, **When** the owner runs the links command with
   table or json output, **Then** it shows the same rows and totals as the
   library call.

---

### Edge Cases

- A definitional resource that declares no url: it is a node but no canonical
  resolves to it.
- Two resources carry the same url and the same version: a versioned reference
  to that pair is `ambiguous`, not an arbitrary pick.
- A new version of a definition lands while versionless references point at the
  only existing version: those edges disappear and the references become
  `ambiguous` in the same sync. An edge is never moved to a different target.
- A canonical reference whose url is local but whose resource type does not
  match what the parameter expects: resolution uses url and version only, as the
  repository's own canonical search does.
- Two urls that differ only after character 220: the repository index keeps 220
  characters, so they are treated as one url.
- The same canonical appears twice on one source under one parameter: one edge.
- A `cqf-library` extension whose value is a Reference rather than a canonical:
  it resolves as a normal reference.
- A source is deleted: its canonical references, edges and unresolved rows go
  with it.
- A graph is rebuilt: all canonical bookkeeping for that graph is cleared and
  recomputed; other graphs in the namespace are untouched.
- A graph is erased: canonical bookkeeping for that graph is removed with it.
- A sync that fails partway leaves the graph and its canonical bookkeeping as
  they were before that sync.

## Requirements _(mandatory)_

### Functional Requirements

#### Canonical edges

- **FR-001**: The graph MUST create edges from the repository's canonical search
  parameters, alongside reference search parameters, for every registered FHIR
  graph, with no opt-in setting.
- **FR-002**: The existing per-graph denylist MUST apply to canonical parameters
  exactly as it applies to reference parameters.
- **FR-003**: A versioned canonical `url|version` MUST resolve to an edge only
  when exactly one live resource in the repository carries that url and version;
  when none does, the reference MUST be recorded as `version-not-found`.
- **FR-004**: A versionless canonical MUST resolve to an edge only when exactly
  one live resource carries that url; when more than one does, the reference
  MUST be recorded as `ambiguous`.
- **FR-005**: When no live resource carries the url, the reference MUST be
  recorded as `no-definition`.
- **FR-006**: An existing canonical edge MUST NOT be redirected to a different
  target. It is kept, or removed and replaced by an unresolved row with a named
  reason.
- **FR-007**: When a resource that carries a canonical url is created, updated or
  deleted, the same sync MUST re-resolve every reference that names its previous
  url or its new url.
- **FR-008**: Canonical resolution MUST run inside the same transaction as the
  rest of a sync batch, so a failed batch changes nothing.

#### Links from the resource body

- **FR-009**: Where a search parameter's definition includes a resource's
  `library` element, urls found in `library` MUST become `library` edges and
  MUST be removed from that parameter's edges, unless the same url also comes
  from the parameter's other sources. The decision MUST come from the
  repository's parameter definitions, not a fixed list of resource types.
- **FR-010**: Each graph MUST have a list of link entries, set at registration.
  An entry is either `Type.element` (a top-level canonical or list of canonicals
  on that resource type) or `extension:<url>` (every extension with that url at
  any depth, taking its canonical or reference value).
- **FR-011**: Registration MUST reject any entry not in one of the two forms,
  naming the entry.
- **FR-012**: The default list MUST contain the `library` entries implied by
  FR-009 and `extension:http://hl7.org/fhir/StructureDefinition/cqf-library`.
- **FR-013**: Changing a graph's link list MUST force a rebuild of that graph.
- **FR-014**: Links found from the resource body MUST resolve by FR-003 to FR-006.
- **FR-015**: Every canonical and body-sourced edge MUST record where it came
  from: the search parameter, or the link entry.
- **FR-016**: Graph status MUST report, for each link entry, how many links it
  matched, including 0.

#### Bookkeeping

- **FR-017**: For each graph, the system MUST record the url and version each
  definitional resource declared at its last sync.
- **FR-018**: For each graph, the system MUST record every canonical reference a
  source carries, resolved or not, with its parameter, url, version and origin.
- **FR-019**: Rebuild MUST clear and recompute both records for that graph only.
- **FR-020**: Erasing a graph MUST remove both records for that graph, along with
  the spec 231 per-graph tables if erase does not already remove them.

#### Report

- **FR-021**: A library call MUST return, for a graph and optionally one source,
  one row per canonical reference (source, parameter, url, version, origin,
  status) plus totals per parameter and per link entry.
- **FR-022**: A command-line `links` command under the existing `fhir` command
  group MUST show the same report as a table or as JSON, optionally for one
  source.

#### Compatibility

- **FR-023**: Graphs with no canonical references MUST produce the same nodes and
  edges as under spec 231, and the spec 231 demo tests MUST pass unchanged.

### Key Entities

- **Canonical reference**: one link a source resource carries to a url, with an
  optional version, the parameter or link entry it came from, and its outcome
  (an edge to one resource, or an unresolved reason).
- **Definition record**: the url and version a definitional resource declared at
  its last sync. Needed to find references to its old url after an edit.
- **Link entry**: one `Type.element` or `extension:<url>` rule in a graph's link
  list, with a match count.
- **Unresolved reason**: spec 231 has `external`, `deleted` and `missing`. This
  feature adds `version-not-found`, `ambiguous` and `no-definition`.

## Success Criteria _(mandatory)_

### Measurable Outcomes

- **SC-001**: In the knowledge fixture, 100% of canonical references end in the
  expected edge or the expected unresolved reason, with no reference unaccounted
  for.
- **SC-002**: After each fixture mutation (url edit, version delete), the
  affected references reach their new state in one sync, with no second sync
  needed.
- **SC-003**: The spec 231 FHIR demo end-to-end tests pass with no changes.
- **SC-004**: For every edge, a user can tell from the graph alone whether it came
  from a search parameter or a body link, and which one.
- **SC-005**: On a published CPG example IG loaded into the repository, the link
  report accounts for every canonical reference, and totals per parameter are
  reported. This check reports counts and does not gate the release.
- **SC-006**: A misspelled link entry is caught at registration, or shows a match
  count of 0 in graph status. It never fails silently.

## Assumptions

- Canonical resolution uses url and version only, as the repository indexes them.
  It is stricter than the repository's own canonical search, which matches a
  version by prefix and lets a versionless url match every version. It does not
  use status, date, or "latest" ordering. A versionless reference
  with several candidates is `ambiguous` by design.
- Knowledge artifacts and the patient data that references them live in one
  namespace. Splitting them across namespaces is out of scope.
- The FHIR sync still does not write IVG's revision ledger. The repository's own
  history is the record of past versions.
- Body-sourced links use a fixed JSON read of the two forms above. Full FHIRPath
  is out of scope.
- Out of scope: a knowledge demo page, links with no search parameter beyond the
  default link list (for example ActivityDefinition `profile` or
  `*Requirement`), which users can add as link entries.
- Tests are written first. The end-to-end gate runs against the enterprise test
  container with a hand-built knowledge fixture loaded through the FHIR service,
  so the repository's search tables are real.
