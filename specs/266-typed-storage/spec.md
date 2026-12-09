# Feature Specification: Typed storage for property values

**Feature Branch**: `266-typed-storage`
**Created**: 2026-12-06
**Status**: Draft
**Release**: 4.9.0 (plan item 3c, `specs/release-4.9.0/plan.md` section 3)
**Input**: Tom, 2026-11-11: "typed storage (type marker for all writers + migration)", with relationship property
types, ledger typed changesets and the boolean legacy-spelling match. Planned for 4.8.0, not shipped; Tom, 2026-12-06:
it ships in 4.9.0.

## Clarifications

### Session 2026-12-06

- Q: After an upgrade to 4.9.0, what happens if IVG 4.8.0 or earlier is pointed at the namespace again? → A: The older
  IVG still works. The stored text stays as it is and the type sits beside it; values the older IVG writes are
  unmarked until 4.9.0 marks them again (FR-017).
- Q: When does the migration that marks existing values run? → A: Automatically inside `initialize_schema()`,
  resumable and per graph, with a dry run; unmarked values read by 4.8.0's rules until it finishes (FR-013, FR-014).
- Q: How does the migration type the pre-4.1.0 boolean spellings `'1'`/`'0'`/`'True'`/`'False'`? → A: As strings,
  with an opt-in call that retypes named properties' spellings as booleans, documented in the UPGRADE notes (FR-012).

### Session 2026-12-08

- Q: Every typed read function checks the caller's SQL SELECT privilege (4.6.0 R280), and a passing check costs about
  200 ns per value even when cached. How does 4.9.0 handle that cost? → A: Keep the check. A passing check is cached
  for the process for at most 1 second, so a REVOKE takes effect on a live connection within 1 second; a refusal is
  never cached. SC-005 is split: within 5% for a caller holding %All, within 15% for one without it, documented in the
  UPGRADE notes (FR-010, SC-005).
- Q: Temporal edge attributes (`^KG("edgeprop")`) are written by 4.8.0's `Graph.KG.TemporalIndex`, which FR-026 keeps
  unchanged, and typing them in place changes three stored forms 4.8.0 reads. What does 4.9.0 do with them? → A: They
  keep 4.8.0's typing in 4.9.0, documented in KNOWN_ISSUES and the UPGRADE notes; typing them moves to the release
  after (FR-002, Out of Scope).
- Q: 5 of the 261 pinned ledger-bytes tests commit strings that spell numbers (`"1"`, `"2"`), which 4.9.0 records as
  typed strings (contracts/ledger-format.md), so their records and exports change bytes. What happens to them? → A:
  Repin those 5, each with the reason written beside it; the other 256 stay byte for byte, 4.8.0 chains still
  verify, and the state-root oracle learns export version 3 (SC-007).

### Session 2026-12-09

- Q: The native query path (`Graph.KG.Cypher.Exec` and `Graph.KG.Cypher.Gen`) reads values by 4.8.0's rules, and
  sending typed plans through SQL instead costs 4 to 10 times as much (ORDER BY with LIMIT +391%, a 1-hop ORDER BY
  +536%, group and count +983%). How does 4.9.0 type the native path? → A: Exempt those two classes from FR-026: their
  value reads become typed in place, with every method signature unchanged. The exemption holds only while the FR-017
  tests that run the released 4.8.0 wheel's native queries against an upgraded namespace pass. A 4.8.0 client then
  reads unmarked values as before. Exec answers a marked value with its marked text, and the 4.8.0 client decodes
  that text by its own rules, so it reads a 4.9.0 string `'true'` as a boolean, as 4.8.0 reads any `'true'`
  (FR-026, FR-017).

## Background

A stored property value does not always read back as the type it was written with. The two stores hold values
differently:

- **Node properties** are the text column `rdf_props.val`. IRIS keeps a number written as a number (an integer, a
  decimal, a `$DOUBLE`) as that number, so node numbers keep their type from 4.6.4. A boolean is stored as the text
  `true` or `false`, a list or map as its JSON text, and the empty string as `$Char(0)`: the same bytes as the strings
  `'true'`, `'[1, 2]'` and `"\u0000"`.
- **Relationship properties** are leaves of the `rdf_edges.qualifiers` JSON. `create_edge` writes JSON numbers and
  booleans, but a Cypher `CREATE`, `SET` or `MERGE` writes a number as a JSON string (`{"p": "0.95"}`), the same bytes
  as the string `'0.95'`. The readers therefore read every number-shaped string on a relationship as a number.
- **The ledger** (spec 213) sends every value as its text: 30 is recorded and written as `"30"`, `True` as `"true"`.

The readers guess the type from the text, so they guess wrong for a string that spells another type. The
`docs/KNOWN_ISSUES.md` entries this spec closes (lines as of 357c8c06):

| Entry                                                                                           | Line |
| ----------------------------------------------------------------------------------------------- | ---- |
| A Cypher-written relationship number is stored as JSON text                                     | 265  |
| A property cannot tell a number from a string that spells it (relationship half; ORDER BY; `+`) | 317  |
| A string `'inf'` is an infinity to a number filter                                              | 425  |
| A value written through the ledger is stored as its text                                        | 441  |
| A stored string that spells a boolean, a list or a map reads as one, and `"\u0000"` as `''`     | 498  |
| A boolean in an equality also matches a stored `'1'` or `'True'`                                | 799  |
| `+` of a number-looking string and a list read from a stored property (the stored-string half)  | 203  |

Each of them says "typed storage, planned for 4.8.0" or points at one that does.

## User Scenarios & Testing _(mandatory)_

### User Story 1 - A string reads back as a string (Priority: P1)

An application stores user text in a property: a note that says `true`, a code `'[1]'`, a JSON snippet `'{"a": 1}'`,
a score typed as `'0.95'`, the one-character string `"\u0000"`. Whatever writer stored it and whatever reader reads it,
the application gets back the string it wrote, as openCypher does.

**Why this priority**: it is a silent wrong answer on every read path, and the reason the type marker exists. Tom
ranks silent wrong answers above loud failures (2026-11-10).

**Independent Test**: write each value kind below through each writer, on a node and on a relationship, in the default
graph and a named graph, then read it through each reader and compare the value and its type with openCypher's answer
for the same query.

**Acceptance Scenarios**:

1. **Given** a node written by `create_node(..., properties={"t": "true", "l": "[1, 2]", "m": '{"a": 1}', "z": "\u0000"})`,
   **When** `MATCH (n {id: ...}) RETURN n.t, n.l, n.m, n.z` runs, **Then** it answers the four strings, not `True`,
   `[1, 2]`, `{"a": 1}` and `''`.
2. **Given** the same values written by Cypher `CREATE`, `SET`, `MERGE`, `bulk_create_nodes`, `store_node`, the NDJSON
   import, `BulkLoader` and a ledger changeset, **When** each reader reads them, **Then** every one answers the
   string.
3. **Given** a node holding the boolean `true`, the list `[1, 2]`, the map `{a: 1}` and the empty string, **When** the
   same reads run, **Then** they answer the boolean, the list, the map and `''`.
4. **Given** a relationship holding the string `'0.95'` and another holding the number 0.95, both written by Cypher,
   **When** `RETURN r.p` and `properties(r)` run, **Then** the first answers `'0.95'` and the second `0.95`.
5. **Given** any of the values above, **When** it is read by `get_node()`, `properties(x)`, a whole node or
   relationship (`RETURN n`, `RETURN r`), `collect()`, a `WITH` column, an element of a returned list or map, REST,
   Bolt and GraphQL, **Then** each answers the same value and type as `RETURN x.p`.

---

### User Story 2 - Relationship property types survive a Cypher write (Priority: P1)

A pipeline writes edge weights and flags with Cypher (`CREATE ()-[:R {w: 0.95, ok: true}]->()`, `SET r.w = $v`). The
weight reads back as a number and compares as one, and a string `'0.95'` written next to it stays a string.

**Why this priority**: relationship filters match the wrong rows today (`WHERE r.p = 0.95` also matches `'0.95'`, `'.95'`), a
silent wrong answer in every query that filters on an edge property.

**Independent Test**: write number, string, boolean, list and map values onto relationships through every relationship
writer; run each filter shape and read; compare the matched rows and the values with openCypher.

**Acceptance Scenarios**:

1. **Given** relationships with `p` = 0.95 (number), `'0.95'`, `'.95'` (strings), **When** `WHERE r.p = 0.95` runs,
   **Then** it matches only the number; `WHERE r.p <> 0.95` matches the two strings; `WHERE r.p = '0.95'` matches only
   the string `'0.95'`.
2. **Given** the shapes `= $v`, the inline `{p: 0.95}`, a `WITH r.p AS s WHERE s = 0.95`, and `<`, `<=`, `>`, `>=`,
   **When** each runs, **Then** it matches by type as openCypher does (an ordering comparison of a string with a
   number is null).
3. **Given** `SET r.w = 1.0`, `SET r.w = 1e20`, `SET r.w = 1e-07`, NaN and an infinity, **When** `RETURN r.w` runs,
   **Then** it answers the float `1.0`, `1e+20`, `1e-07`, NaN and the infinity, not an integer or a string.
4. **Given** `SET r.total = r.a + r.b` on numeric relationship properties, **When** it runs, **Then** it stores the
   sum with its type (an integer sum an integer, a float sum a float).

---

### User Story 3 - Filters, sorts and arithmetic read the stored type (Priority: P2)

A query that filters, sorts or computes on a stored property treats a string as a string, a number as a number and a
boolean as a boolean, on nodes and relationships alike.

**Why this priority**: the same wrong guess reaches filters, `ORDER BY` and arithmetic; fixing reads alone leaves
`WHERE`, `ORDER BY` and `+` disagreeing with `RETURN`.

**Independent Test**: one fixture holding each kind under one property name; each operator; compare with openCypher.

**Acceptance Scenarios**:

1. **Given** strings `'10'`, `'9'`, `'P1D'`, `'[1]'`, **When** `ORDER BY x.p` runs, **Then** they sort as text
   (`'10'`, `'9'`, `'P1D'`, `'[1]'` in openCypher's string order), and numbers sort before strings as openCypher
   orders mixed kinds.
2. **Given** a stored string `'7'`, **When** `x.p + 1` runs, **Then** it answers `'71'`, and `x.p * 2` raises
   TypeError, as openCypher does.
3. **Given** a stored string `'inf'`, **When** `WHERE x.p >= $v` runs with `v = float('inf')`, **Then** it does not
   match; a stored infinity does.
4. **Given** a stored boolean `true` and strings `'1'`, `'True'`, `'true'`, **When** `WHERE x.p = true`, `{p: true}`,
   `= $b` or an `UNWIND` element `true` is compared, **Then** only the boolean matches (rows written before 4.1.0 are
   strings after the upgrade, FR-012).
5. **Given** a stored string `'[1, 2]'`, **When** `size(x.p)` and `x.p + 1` run, **Then** they answer 6 and
   `'[1, 2]1'`.

---

### User Story 4 - The ledger records and writes typed values (Priority: P2)

A caller commits `Changeset().set_property("n1", "age", 30).set_property("n1", "ok", True)`. The node then holds the
integer 30 and the boolean true, the revision's records show 30 and `true` with their types, and setting 30 over a
stored string `'30'` is a change the ledger records and writes.

**Why this priority**: the ledger is the audited write path (spec 213, 265); a revision that cannot say what type it
wrote cannot be replayed or diffed faithfully.

**Independent Test**: commit each value kind through each changeset operation; read the node, the revision records,
a diff and a replay into an empty namespace; check each value and type. Verify every existing chain.

**Acceptance Scenarios**:

1. **Given** a changeset that sets 30, 0.5, `True`, `"30"`, `"true"`, `[1, 2]`, `"[1, 2]"`, `{"a": 1}` and `""`,
   **When** it commits, **Then** each node property reads back as that value and type, and each revision record's
   new value carries the same type.
2. **Given** a stored string `'30'`, **When** a changeset sets the integer 30, **Then** the ledger writes the number
   and records the change (old `'30'` string, new 30 integer); setting the string `'30'` over it again is a change
   too.
3. **Given** a namespace whose chain was committed by 4.8.0, **When** 4.9.0 verifies it, **Then** every revision
   verifies, and the revisions 4.8.0 wrote hash as they did.
4. **Given** a chain with revisions from 4.8.0 and 4.9.0, **When** it is exported (spec 263) twice, **Then** the two
   exports are byte-identical, and the 4.8.0 revisions' lines are the bytes 4.8.0 exported.
5. **Given** a diff or replay over a range that spans both versions, **When** it runs, **Then** each value keeps the
   type its revision recorded; an untyped (4.8.0) record's value is the text it holds, and a replay writes that text
   unmarked, so it reads by FR-014.

---

### User Story 5 - An existing namespace upgrades, and the release says what an older IVG sees (Priority: P2)

An operator upgrades a namespace that 4.8.0 (or 4.6, 4.7, a 3.x or 2.x install) wrote, and runs `initialize_schema()`.
Afterwards every value reads with a definite type (existing values with the type 4.8.0 read them as), the readers stop
guessing for new writes, and `status()` says the namespace is typed. The
release notes say what happens if an older IVG reads the namespace afterwards.

**Why this priority**: Tom's decision says "+ migration"; without it the old guesses stay for every row written before
4.9.0, which is most data.

**Independent Test**: build legacy namespaces from frozen DDL (`tests/e2e/test_upgrade_dry_run_2x.py` pattern) and from
4.8.0's writers holding every value kind and every legacy spelling; upgrade; read every value; check `status()`; run
the dry run and prove it read-only by a before/after snapshot.

**Acceptance Scenarios**:

1. **Given** a 4.8.0 namespace, **When** it is upgraded, **Then** every node and relationship value reads back as 4.8.0
   read it through `RETURN x.p` (FR-011), and from then on new writes keep their own type.
2. **Given** the upgrade's dry run, **When** it runs, **Then** it reports the typed-storage step it would take
   (install the triggers, turn typed storage on, record the class fingerprint) and writes no marker, and a
   before/after snapshot of the whole namespace is identical.
3. **Given** an upgrade interrupted after some of its steps, **When** `initialize_schema()` runs again, **Then** it
   finishes the remaining steps and repeats none; reads during and after the interruption answer as 4.8.0 read them.
4. **Given** an upgraded namespace, **When** `status()` runs, **Then** it reports typed storage on, the typed classes
   deployed, and the number of type markers per graph.
5. **Given** an upgraded namespace and IVG 4.8.0, **When** 4.8.0 reads it, **Then** it reads and writes as it did before the upgrade, and a value it writes reads in 4.9.0 as unmarked
   until 4.9.0 marks it (FR-017).

---

### User Story 6 - ObjectScript callers get the same types (Priority: P3)

An ObjectScript caller runs `##class(IVG.CypherEngine).Execute(...)` or a `Graph.KG.*` method and gets each value with
the type the Python surface answers.

**Why this priority**: AGENTS.md hard rule 1: types must come out of IRIS SQL, so ObjectScript callers see them; only
the Python surface strips marks today.

**Independent Test**: the User Story 1 matrix run through `IVG.CypherEngine.Execute` from ObjectScript, comparing each
value and its kind with the Python answer.

**Acceptance Scenarios**:

1. **Given** the User Story 1 fixture, **When** `IVG.CypherEngine.Execute` returns `n.t`, `n.l`, `n.z`, **Then** an
   ObjectScript caller can tell the string `'true'` from the boolean true, the string `'[1, 2]'` from the list, and
   `"\u0000"` from `''`, by a documented rule of the result.

### Edge Cases

- A string that begins with `$Char(1)` (today's in-row mark) or with whatever byte sequence the marker uses.
- Values of 40 characters or more (the type test in `CY_TYPED` treats them as strings), up to the column limit
  (`VARCHAR(64000)` on `rdf_props.val`; the `qualifiers` JSON's limit on relationships).
- A number written as a decimal whose text equals an integer (`1.0`, `Decimal('1')`); `1e20`; `-0.0`; NaN; infinities.
- An empty list `[]`, an empty map `{}`, a list holding NaN (not JSON), nested lists and maps.
- `SET x.p = <same text, other type>` (30 over `'30'`, `true` over `'true'`): the write must happen. IRIS skips a write
  whose new text equals the old (`Graph_KG.Prop_Set` exists for this).
- `MERGE (n:L {p: 6})` over a node holding `'6'`: no match, creates a node.
- `SET n.p = null` and `REMOVE n.p`: no type row or mark is left behind.
- A property moved between graphs, a node re-keyed, a graph deleted: the marker moves or goes with the value.
- `val_key` (the computed first 128 characters), `idx_props_key_val` and the opt-in iFind index
  `idx_props_val_ifind` (4.9.0 item 5): lookups by value and the text index still find a string by its own text.
- Snapshot restore and NDJSON import of a file 4.8.0 exported (no types) into a 4.9.0 namespace, and of a 4.9.0
  export into an empty namespace.
- A namespace without the adjacency index, multigraph mode on and off, a named graph and the default graph (the
  "new dimension, a case per existing write and delete path" rule).
- Two engines on one namespace, one 4.8.0 and one 4.9.0, during a rolling upgrade.
- The `'1'` / `'0'` / `'True'` / `'False'` rows written before 4.1.0 (FR-012).

## Requirements _(mandatory)_

### Functional Requirements

#### Type marker

- **FR-001**: Every property value IVG writes MUST carry its type (null, boolean, integer, float, string, list, map)
  in storage, so a reader never infers a type from the value's text.
- **FR-002**: The marker MUST be written by every writer in the same statement or transaction as the value:
  `create_node`, `create_edge` (all `on_exists` modes), `bulk_create_nodes`, `bulk_create_edges`, `store_node`,
  `BulkLoader` (`load_nodes`, `load_edges`, `bulk_ingest_edges` and the server-side loader), the NDJSON import,
  snapshot restore, Cypher `CREATE`, `SET` (`=`, `+=`, map replace), `MERGE` and its `ON CREATE` / `ON MATCH` sets,
  the ledger's apply and its `post_commit_properties`, reification properties, and the ObjectScript writers in `Graph.KG.*` (`PropWrite`, including `SetVal`'s direct
  global write, `LedgerApply`, the bulk classes).
- **FR-003**: A write MUST happen when only the type changes (same text, other type), on every writer.
- **FR-004**: Relationship property values MUST keep their type through Cypher writes: a number is stored as a
  number, a boolean as a boolean, a float with its float type (`1.0`, `1e20`, NaN, infinities included), the same as
  `create_edge` stores them.
- **FR-005**: The marker MUST be decided in IRIS (a SQL function, a column or the stored form), so a query's SQL
  answers the type without Python post-processing (AGENTS.md hard rule 1), and ObjectScript callers get it.

#### Reads

- **FR-006**: Every reader MUST answer a value with the type it was stored with: `RETURN x.p`, `get_node()`,
  `properties(x)`, `keys(x)`, a whole node or relationship, `collect()`, a `WITH` column, list and map elements, a
  path's elements, a `CALL` procedure's yielded properties, REST, Bolt, GraphQL, `IVG.CypherEngine.Execute` and the
  `Graph.KG.*` read methods that return property values.
- **FR-007**: Equality, inequality, `IN`, ordering comparisons, `ORDER BY`, `DISTINCT`, grouping, arithmetic, `+`
  concatenation, `size()`, `toString()`, `toInteger()`, `toFloat()`, `toBoolean()` and the list predicates MUST use
  the stored type on nodes and relationships, as openCypher does.
- **FR-008**: The boolean legacy-spelling match MUST go: an equality with a boolean matches only a stored boolean.
- **FR-009**: The `'inf'` rule MUST go: a node string that spells an infinity or NaN, and any string 4.9.0 writes
  that spells one, is a string to every filter (FR-014 states the unmarked relationship case).
- **FR-010**: Reads and filters MUST cost no more than the budgets in SC-004 and SC-005.

#### Existing data and upgrade

- **FR-011**: The upgrade MUST give every existing value the type 4.8.0's `RETURN x.p` reads it as, so no value's
  reading changes on upgrade. A caller can retype a value afterwards by writing it again (FR-003).
- **FR-012**: The upgrade MUST type rows holding the pre-4.1.0 boolean spellings (`'1'`, `'0'`, `'True'`, `'False'`)
  as strings, as 4.8.0's `RETURN x.p` reads them, so an equality with a boolean stops matching them (FR-008). IVG MUST
  ship an opt-in call that retypes those spellings as booleans for the properties (and graphs) a caller names, with a
  dry run and a count of the rows it changes. The UPGRADE notes and CHANGELOG MUST say that a `= true` filter over
  such rows stops matching, and name the call.
- **FR-013**: The upgrade MUST run automatically inside `initialize_schema()`, as earlier migrations do, and it MUST be
  resumable, idempotent, and have a dry run that a before/after snapshot proves read-only. A marker
  is needed only where a value's type differs from the type 4.8.0 reads from its bytes (research R1), so by FR-011 the
  upgrade writes no marker for existing values: it installs what keeps markers honest (FR-017) and turns typed
  storage on for the whole namespace (all graphs).
- **FR-014**: A value without a marker (every value written before the upgrade, a value an older IVG writes, and any
  4.9.0 value whose bytes already say its kind) MUST be read by every reader **and every filter, sort and
  comparison** as 4.8.0's `RETURN` reads it, so no read answers worse than 4.8.0 did and a filter always agrees with
  `RETURN`. On a node, 4.8.0's `RETURN` reads `'1'`, `'True'` and `'inf'` as strings, so FR-008, FR-009 and FR-012
  follow. On a relationship, 4.8.0's `RETURN` reads an unmarked JSON string that spells a number, or `"INF"`, as the
  number: that is how 4.8.0's Cypher stored numbers, and it stays the reading; a string 4.9.0 writes there carries a
  marker and is a string everywhere.
- **FR-015**: `status()` MUST report whether typed storage is on, whether the deployed classes are the typed ones
  (FR-026), and the number of type markers, per graph.
- **FR-016**: `verify()` MUST report a value whose marker contradicts the stored value (a marker saying number over
  text that is no number, a list marker over text that is no JSON list), as a drift kind with a repair.
- **FR-017**: An older IVG (4.8.0 or earlier) MUST keep working on an upgraded namespace: it reads and writes with its
  own rules and gets the answers it gave before the upgrade. So the stored value keeps the bytes 4.8.0 writes and
  reads, and the type is held beside it, where an older IVG, a plain SQL caller, `val_key`, `idx_props_key_val` and
  the iFind index do not see it. A value an older IVG writes or rewrites MUST read in 4.9.0 as unmarked (FR-014),
  never with the marker of the value it replaced, and so it reads as 4.8.0 meant it. The one exception is a write
  that runs no statement and so changes nothing in storage: the 4.8.0 ledger's skip of an identical text, and
  `bulk_create_nodes`' merge over an existing value. Such a value keeps its 4.9.0 type, and the docs say so.

- **FR-026**: Typed behaviour MUST live behind new SQL function, procedure and method names. Every existing name keeps
  4.8.0's behaviour, because a 4.8.0 `initialize_schema()` puts 4.8.0's bodies back under the shared names. Before a
  typed write, 4.9.0 MUST check that its own classes are deployed, and redeploy them or refuse with an error naming
  the cause. Two classes are exempt: `Graph.KG.Cypher.Exec` and `Graph.KG.Cypher.Gen` read values typed in place,
  with their method signatures unchanged, as long as the FR-017 tests that run the released 4.8.0 wheel's native
  queries against an upgraded namespace pass. The deploy fingerprint covers both, so a 4.8.0 redeploy over them makes
  4.9.0 refuse or redeploy as for any other class.

#### Ledger

- **FR-018**: A changeset MUST accept typed values (Python `int`, `float`, `bool`, `str`, `list`, `dict`, `None`) and
  write each with its type.
- **FR-019**: A revision record MUST carry each value's type, in a canonical form that hashes deterministically; the
  record format MUST carry a version so 4.8.0's untyped records keep their canonical bytes and their hashes.
- **FR-020**: Every chain a 4.8.0 (or earlier spec-213/265) ledger committed MUST verify under 4.9.0, and a chain mixing
  both record versions MUST verify, diff, replay and export (spec 263, byte-stable) without error.
- **FR-021**: The ledger's no-op skip MUST compare type and value, so a type change is recorded and written.
- **FR-022**: Version-control operations MUST carry types through: spec 265's diff, its diff report and inverse (the
  revert), reconstruct and as-of reads. Spec 265 names branches and merge as non-goals, so none exist to type.

#### Export, snapshot, import

- **FR-023**: NDJSON export and snapshots MUST write each value with its type; import and restore MUST write the type
  back. A file 4.8.0 wrote (no types) MUST import with the FR-011 rule.
- **FR-024**: An export of unchanged data MUST stay byte-stable across runs (spec 263).

#### Docs

- **FR-025**: The KNOWN_ISSUES entries in the Background table MUST be removed or narrowed to what remains, and every
  "planned for 4.8.0" sentence about typed storage MUST be corrected. The USER_GUIDE, API_REFERENCE, UPGRADE notes and
  CHANGELOG MUST say what changed, what the upgrade does, how long it takes per million values, and FR-017's answer.

### Key Entities

- **Property value**: a node property (`rdf_props` row: graph, node, key, value) or a relationship property (a
  leaf of `rdf_edges.qualifiers`), now with its **type**: null, boolean, integer, float, string, list or map.
- **Type marker**: what storage holds so a reader knows the type. It is held beside the stored value, never inside its bytes (FR-017); its exact form is a plan decision
  bounded by FR-005.
- **Unmarked value**: a value without a marker, written before the upgrade or by an older IVG; read by 4.8.0's rules.
- **Revision record** (spec 213): a ledger record; versioned so typed and untyped records coexist in one chain.
- **Typed storage state** (per namespace and graph): on or off, deployed classes typed or not, marker count.

## Success Criteria _(mandatory)_

### Measurable Outcomes

- **SC-001**: A writer × reader × value-kind matrix (every FR-002 writer, every FR-006 reader, the value kinds in the
  Edge Cases, nodes and relationships, default and named graph) answers openCypher's value and type in every cell: 0
  mismatches. Neo4j's answer is the reference where a cell has one; no expected value comes from IVG's own output.
- **SC-002**: The filter matrix (FR-007 operators × value kinds × nodes and relationships) matches openCypher's rows
  in every cell.
- **SC-003**: Every KNOWN_ISSUES example in the Background table, run as written, gives openCypher's answer.
- **SC-004**: Write throughput on the bulk paths (`bulk_create_nodes`, `bulk_create_edges`, `bulk_ingest_edges`,
  `BulkLoader`) stays within 5% of 4.9.0 without this feature, measured on `ivg-iris-enterprise`, and the
  `BulkIngestEdgesSQL` floor holds.
- **SC-005**: Read latency of the read benchmark queries (the property-read and filter set the 4.6.x and 4.7.x speed
  gates use) stays within 5% for a caller holding %All and within 15% for a caller without %All who holds SELECT on
  the tables, each against 4.9.0 without this feature for the same caller.
- **SC-006**: The upgrade of a namespace holding 10 million property values finishes in under 1 minute on the
  enterprise container (it writes no marker for existing values; a marker pass, if one is ever needed, ran at 86
  million values a minute by natural key in research), and its dry run is proven read-only by a whole-namespace snapshot.
- **SC-007**: 100% of existing ledger chains in the test fixtures (4.8.0-committed, 4.7.x-committed, mixed) verify
  after the upgrade, and two exports of each are byte-identical.
- **SC-008**: An ObjectScript run of the SC-001 matrix through `IVG.CypherEngine.Execute` agrees with the Python run
  in every cell.

## Assumptions

- Node numbers already keep their type (IRIS stores the number), so the marker's real work is the string, boolean,
  list, map and empty-string kinds on nodes, every kind on relationships, and the ledger.
- Neo4j (or the TCK) is the reference for what openCypher answers; where Neo4j and the TCK disagree, the TCK wins.
- The TCK stays at its current pass count on both drivers (5.4.0 and 5.4.1); this feature may turn known-failing
  scenarios into passes but MUST NOT add a failure.
- Performance and e2e runs use `ivg-iris-enterprise` on the Studio only, IVG470T\* scratch namespaces, 8 cores at
  `nice`.
- Stage columns inside one query (what a `WITH` or `UNWIND` carries) already keep each kind's spelling
  (`prop_values.py` clause 1); this spec changes stored values and their reads, not the in-query typing rules, except
  where a stored value enters a stage.

## Out of Scope

- Parallel relationships by default (KNOWN_ISSUES line 29, "planned for 4.8.0"): a separate item (release-4.7.0 row
  27). FR-025 corrects only typed-storage sentences; that line is flagged for Tom separately.
- The in-query typing defects that do not involve a stored value: a number computed by SQL reading back as the other
  number type (line 229), `UNWIND` of a parameter list reading a string as a list (line 749), the collected-boolean
  entries (lines 535-586).
- The refusal of `SET r.total = r.a * r.b` (and `-`, `/`) on a relationship (line 203): the translator refuses the
  shape whatever the types are.
- Temporal values (date, time, duration) as stored property types; they stay ISO strings as today.
- Typed temporal edge attributes (`^KG("edgeprop")`): they keep 4.8.0's typing in 4.9.0 (Clarifications
  2026-12-08).
- Changing `Graph_KG.nodes`, `rdf_labels` or the embedding tables.
