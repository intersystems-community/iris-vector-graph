<!-- markdownlint-disable MD013 -->

# Research: Canonical and JSON-sourced links in the FHIR graph

Facts below were probed live in `IVGFHIR` on `ivg-iris-enterprise` (31972), repository
`HSFHIR.X0001`, on 2026-09-23. Decisions from the grilling session are not repeated
here; this file records what the probes changed about how they are carried out.

## R1. Which search columns are canonical

**Finding**: `SearchColumn` for RepoKey 1 has 73 rows with `Type='reference'` and
`DataType='canonical'`, and one `uri`/`canonical` row (`Resource._profile`). The
231 filter `%UPPER(Type)='REFERENCE' AND %UPPER(DataType)='REFERENCE'` admits 440
reference columns.

**Decision**: `LoadColumns` admits `%UPPER(Type)='REFERENCE' AND %UPPER(DataType) IN
('REFERENCE','CANONICAL')` and stores the data type as a fifth list piece, so
`ResyncKey` knows which rule resolves a value. `Resource._profile` (a `uri` param) stays
out: a profile is a StructureDefinition, not a link between resources in the
repository.

**Alternatives**: admitting every `DataType='canonical'` row, including `_profile`.
Rejected. Every resource carrying `meta.profile` would link to one StructureDefinition
hub, and there is no search param to denylist it under.

## R2. Where the url and version of a canonical value live

**Finding**: canonical columns use the same storage shape as reference columns. For a
multi-value column the child table is `"<SSchema>_<Type>"."<column>"`, with
`value_Reference` (the url, without `|version`) and `value_Version` (the version, or
NULL). `value_RelativeRef` is NULL. Single-value columns (for example
`MeasureReport.measure`) are `<col>_Reference` / `<col>_Version` on
`"<SSchema>"."<Type>"`. Probe: a PlanDefinition with
`library: ["http://ex.org/Library/probe|1.0.0"]` and a relatedArtifact `depends-on`
of `http://ex.org/Library/other` gave two `dependsOn` rows, one
(`.../probe`, `1.0.0`) and one (`.../other`, NULL).

**Decision**: the canonical out-query reads `(Reference, Version)` from the same
table and column the reference query uses. The query is built once per
`(type, param)`.

## R3. Where a definitional resource's url and version live

**Finding**: 31 resource types have a `url` search param (`Type='uri'`), with a `url`
column on the type's main search table. `version` is a token param, read from the
`version_Value` column. Probe: `Library/…probeLib` gave `url=http://ex.org/Library/probe`
and `version_Value=1.0.0`.

**Decision**: the definitional types are the 28 types whose main search table has
both a single-value `url` param (Type and DataType `uri`) and a single-value `version`
token param. Contract, Device and Subscription have a `url` but no `version` (and
Subscription's `url` is DataType `url`, an endpoint), so they are not definitions.
`LoadColumns` loads the set into `DefTypes`, data-driven, on every call. Pass 1 of
`RunBatch` reads `url` and `version_Value` for each definitional key in the batch
and upserts `fhir_definitions`. A NULL url, or a key that is not live, has no row.
Resolution queries `fhir_definitions`, never the 28 type tables.

**Alternatives**:

- Read `url`/`version` from the Rsrc JSON. Rejected: the search table already has them.
  JSON is parsed only when a json link or the split needs it (R6).
- A `UNION` across the 31 search tables at resolve time. Rejected: one query per
  definitional type per reference, and no record of the old url after an edit.

## R4. The `library` split: the expression is on SearchColumn

**Finding**: `SearchColumn.Definition` holds the SearchParameter canonical, for
example `http://hl7.org/fhir/SearchParameter/PlanDefinition-depends-on|4.0.1`.
`SearchColumn.FHIRPath` (MAXLEN 500) holds the expression itself, with no spaces
around `|`. For R4 4.0.1 the `depends-on` expression is
`<Type>.relatedArtifact.where(type='depends-on').resource|<Type>.library` on
ActivityDefinition, Measure, PlanDefinition, ResearchDefinition and
ResearchElementDefinition. `Library-depends-on` has no `.library` branch. The
expression is also in `HS_FHIRMeta_Storage.Rsrc`; that lookup is not needed.

The indexer (`HS.FHIRServer.Storage.JsonAdvSQL.Indexer`, from Perforce) evaluates the
union with deduplication. A url in both `library` and relatedArtifact gives one index
row. The same url in two relatedArtifact entries, with no union involved, gives two
rows. `fhir_canonical_refs` dedupes to distinct rows either way.

**Decision**: decision 6 holds as written. `LoadColumns` reads `FHIRPath` with the
column. A column is a split column when a `|`-separated branch of its expression,
trimmed, equals `<ResourceType>.library`. No type list is hard-coded.

**Split rule** (per source key, per split column):

- `lib` = canonicals in the JSON `library` array;
- `ra` = canonicals in `relatedArtifact[type='depends-on'].resource`;
- the `depends-on` edges keep an index value when it is in `ra`, or not in `lib`;
- the `library` edges come from the json link `<Type>.library`.

A url in both arrays gets both edges. The split applies only while `<Type>.library`
is in the graph's json links. When an owner removes that entry, `depends-on` keeps
the merged set, so no url is lost.

**Alternatives**: counting duplicate index rows per url, so that two rows mean both
branches. Rejected: the union dedups, so a url in both branches is one row.

## R5. json_links grammar, parsing, and default

**Decision**: an entry is either

- `Type.element`, matching `^[A-Z][A-Za-z]+\.[a-z][A-Za-z0-9]*$`, or
- `extension:<url>`, where `<url>` is an absolute `http(s)://` or `urn:` url with no
  whitespace.

Anything else fails `Register` with `json link '<entry>' is not 'Type.element' or
'extension:<url>'`. Duplicates are rejected, and so is a non-array or non-string
value.

The ObjectScript parser `ParseJsonLinks` is authoritative. The engine checks the same
grammar before the round trip, as it does for the denylist (231 `_DENY_ENTRY`), with
`iris_vector_graph/fhir_links.py:parse_json_links`. One case table,
`tests/fixtures/fhir_json_links_cases.json`, drives the Python unit test and the E2E
test of the ObjectScript parser, so the two cannot drift.

**Default**: when `json_links` is not given (`None` in Python, `""` in ObjectScript),
`Register` computes

- `<Type>.library` for each split column from R4, in sorted order, then
- `extension:http://hl7.org/fhir/StructureDefinition/cqf-library`.

It stores the resolved list. An explicit list, including `[]`, replaces the default.

**Change and rebuild**: `Register` compares the stored list with the new list, as
arrays of strings in order. When the graph already existed and the lists differ,
`Register` releases no lock and calls `Rebuild` itself. It replies with
`"rebuilt": true` and the rebuild counts. A denylist change keeps the 231 behaviour
(it takes effect at the next rebuild).

## R6. Extraction from the body

**Decision**: the JSON is parsed once per resync, only when the key's type has a
`Type.element` entry or a split column, or when any `extension:` entry exists.
`%DynamicObject.%FromJSON(ResourceString)`.

- `Type.element`: the top-level property. A string is one canonical; an array
  contributes each string member. Anything else is ignored.
- `extension:<url>`: a depth-first walk over every object and array. Each object in an
  `extension` or `modifierExtension` array whose `url` equals `<url>` contributes its
  `valueCanonical` (a canonical) or `valueReference.reference` (a Reference, resolved
  by the 231 `Classify`). The walk is bounded to depth 64 and 10,000 matches per
  resource. Either limit fails the batch with an error that names the key.

**Predicate** (the edge `p` and the `param` column):

- `Type.element`: the element name, for example `library`.
- `extension:<url>`: the url's last segment after `/` or `:`, for example
  `cqf-library`, or `1.2.3.4` for `urn:oid:1.2.3.4`.

Two element entries on different types may share a predicate
(`PlanDefinition.library`, `Measure.library`). An extension applies to every type, so
an extension entry may share its predicate with no other entry; `Register` rejects the
second of such a pair, naming both.

The denylist applies to these predicates as `Type.predicate`.

**Qualifiers**: index edges keep `{"searchParam": Definition}`. Body edges get
`{"jsonLink": "<entry>"}`.

## R7. Resolution rule and "never re-points"

**Decision**: `Resolve(pUrl, pVersion, .pTarget) As %String` is a pure classmethod.
It returns `resolved`, `version-not-found`, `ambiguous` or `no-definition`. It reads
only its candidates, which the caller passes from `fhir_definitions` as
`cand(key)=version`:

- no candidates → `no-definition`;
- a version is given → the candidates with that exact version: one gives `resolved`,
  none gives `version-not-found`, more than one gives `ambiguous`;
- no version → one candidate gives `resolved`, more gives `ambiguous`.

Canonical values from the index carry the version separately. Values from the body
split on the **first** `|`, as the indexer's `IndexCanonical` does, and a value
starting with `#` (a contained reference) is skipped. Both url and version are then
cut to 220 characters (below) before `Resolve` or `SplitKeep` sees them.

**Truncation**: `value_Reference`, `value_Version` and the definitional `url` column
are `DataType.String` with `MAXLEN=220` and `TRUNCATE=1`. The index therefore holds
only the first 220 characters of a url. Body values are cut the same way so both
sides compare equal. Two urls that differ only past character 220 collide; this is
documented as a limit, not handled.

**Contrast with the server's own search**: the FHIR server matches the url exactly,
matches the version by prefix (`%STARTSWITH`), and lets a versionless search match
every version. Our rule is deliberately stricter: an exact version, and refusal
rather than a pick when there are several candidates. A graph edge is a claim of
one target; a search result is a list.

An edge is a pure function of the current definitions. A new version never moves an
edge; it makes the versionless reference `ambiguous`, which deletes the edge and
writes an unresolved row. In one batch, an edit can remove the edge to A and create
one to B. These are two diff operations, never an update of `o_id`.

## R8. Sync ordering, and dependants by url

**Decision**: `RunBatch` runs in two passes inside its one transaction.

1. **Definitions**: for each key in the batch whose type is definitional, record the
   old url from `fhir_definitions`, upsert or delete the row from the search table,
   and collect `affected += {old url, new url}`.
2. **Edges**: resync every key in the batch, and every source in
   `fhir_canonical_refs` with `url IN affected` that is not already done
   (`..Done`).

`Rebuild` clears both tables for the graph, runs pass 1 over every live key, then
runs pass 2. Referrers therefore always resolve against the definitions as of this
batch. This covers the U1→U2 edit and the L 2.0.0 delete in one sync (SC-002). The
231 follow of `fhir_unresolved` rows by target key excludes the canonical reasons.

## R9. Bookkeeping and outcome storage

**Decision**:

- `fhir_canonical_refs` keeps the decision 5 columns and adds `kind`:
  - `canonical` for index and body canonicals;
  - `reference` for a `valueReference` matched by an `extension:` entry.

  It holds one row per distinct `(source, param, url, version)`. Denylisted
  `(Type.param)` values are not stored.

- **Report status**: nothing is stored. `LinkReport` recomputes each outcome with
  `Resolve` over `fhir_definitions`, and with `Classify` for `kind='reference'`. The
  graph was written by the same functions, so the report and the edges agree. When
  changes are pending, both describe the state as of the last sync.
- **Unresolved rows**: an unresolved canonical also writes a `fhir_unresolved` row,
  with `target` = `url` or `url|version` and `reason` = the new reason, so
  `Status.unresolved` counts it. `reason` widens from `VARCHAR(16)` to
  `VARCHAR(32)`, because `version-not-found` is 17 characters. 4.1.0 is unreleased
  and 231 is in 4.1.0, so this is a DDL edit with no migration.
- **Versionless values** are stored as NULL and matched with `IS NULL`. Dynamic SQL
  binds `""` as NULL (memory: `iris_embedded_sql_empty_host_var`), so the code never
  compares `version = ''`.

## R10. Erase

**Finding**: `Eraser.EraseFHIRGraphRows` deletes `fhir_unresolved` and resets the
watermarks, and tolerates SQLCODE -30.

**Decision**: add `fhir_definitions` and `fhir_canonical_refs` to it with the same
tolerance.

## R11. Where the rule tests run

**Decision**:

- **Grammar**: the case table runs twice. It is a pure-Python unit test against
  `fhir_links.parse_json_links`, and the same rows run over TCP against
  `ParseJsonLinks`.
- **Resolution and split**: ObjectScript classmethods with no SQL (`Resolve`,
  `SplitKeep`, `ExtractLinks`), tested table-driven over TCP in
  `tests/e2e/test_232_fhir_link_rules_e2e.py`. These are unit tests of those methods.
  They need the container because the code is ObjectScript. Keeping the rules in one
  language avoids a second copy that could drift.
