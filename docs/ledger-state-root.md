<!-- markdownlint-disable MD013 -->

# The ledger state root

A **state root** is a 32-byte SHA-256 value that stands for a whole graph state: its nodes, their labels and
properties, its relationships and their qualifiers. Two equal graph states have the same root, whichever ledger holds
them, however many revisions built them, and in whatever order the operations ran. A tool that is not IVG can compute
the same root from the byte-stable export of a graph (spec 263) and compare.

This document is the whole construction. It is written so that an implementation needs nothing else: no IVG code, no
database. IVG's reference implementation is `iris_vector_graph/ledger/state_root.py`; the unit test
`tests/unit/test_480_ledger_state_root.py` holds a second implementation written from this text alone, and the test
vectors below are checked against both.

**A change to anything here changes every root.** The construction is version 1. A later version gets a new name; it
does not reuse this one.

Contents: what is hashed, the hash functions, where an entity goes in the tree, the root, reading an export file, test
vectors, a worked example, the cost, the revision chain that sits next to the root, and how the ledger records the root at
commit and checks it.

## What is hashed

The state is graph content only:

- a **node**: its id, its set of labels, its properties (name to string value);
- a **relationship**: its subject, predicate, object and graph (the graph is absent for the default graph), and its
  qualifiers (name to string value).

It contains no ledger statement id, no revision id, no sequence number, no time and no actor. Property and qualifier
values are strings; the empty string is a value. A node is one node per id: when the same id is a node in several
graphs, the export lists one node line (labels merged, the default graph's property value wins), and the root is over
that line.

An item that someone tried to read and could not (a node, a node's label set, a property, a relationship, a
qualifier) is **unreadable**. It is a third state beside "has a value" and "is absent", with one hash that does not
depend on why it could not be read.

## The hash functions

`||` is byte concatenation. `utf8(x)` is the UTF-8 encoding of the string `x`, with no normalization. `u32be(n)` is `n`
as four bytes, big-endian. `H` is SHA-256 and produces 32 bytes. Roots are written as 64 lowercase hex digits.

| Name                     | Definition                                                                                                                                                                      |
| ------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `leaf(v)`                | `H(0x00 \|\| utf8(v))`. `leaf("")` is `H(0x00)`.                                                                                                                                |
| `unreadable`             | `H(0x02)`. The same bytes for every item and every reason.                                                                                                                      |
| `interior({name: hash})` | `H(0x01 \|\| c_1 \|\| c_2 \|\| ...)`, where the children are taken in ascending order of `name` and `c_i = u32be(len(name_i)) \|\| name_i \|\| hash_i`. No children: `H(0x01)`. |

`name` is a byte string. **Children are sorted by those bytes** (for a name that came from text, its UTF-8 bytes),
which is Unicode code point order. Never sort by a database collation, by UTF-16 code units, or by locale.

The three tags (`0x00`, `0x01`, `0x02`) differ, so a leaf, an interior node and an unreadable item cannot be mistaken
for each other.

## What an entity hashes to

A node is an interior node with two children:

```text
node = interior({ "l": labels, "p": props })
labels = interior({ label: leaf("") for each label })       or  unreadable   (the label set could not be read)
props  = interior({ name: leaf(value) })                    a value that could not be read is `unreadable`
```

A relationship is an interior node with one child:

```text
rel   = interior({ "q": quals })
quals = interior({ name: leaf(value) })                     a value that could not be read is `unreadable`
```

An entity that could not be read at all (a whole node, a whole relationship) has the hash `unreadable` in place of the
interior node above. A node with no labels and no properties still has a hash: `interior({"l": E, "p": E})` where
`E = H(0x01)`. It is not the same as an absent node, which has no entry at all.

### A node that could not be read and holds state

A node that could not be read can still have a label or a property that was recorded after it could not be read (a
property set on it, a label added to it): the node stays unreadable, and what is known about it is kept. Such a node is
the node above with a **third child**, `"u"`, the `unreadable` hash:

```text
node_u = interior({ "l": labels, "p": props, "u": unreadable })     the node could not be read, and it holds a label or a property
```

`labels` and `props` are as above (the node holds at least one label or one property, so they are not both `E`). A
node that could not be read and holds no label and no property is still the `unreadable` hash alone, as above. A
readable node has no `"u"` child, so the three shapes (readable `{l, p}`, unreadable with state `{l, p, u}`, unreadable
alone) are different bytes, and a root of a state that has none of the middle one is the root it always had. Vectors 12
and 13 below are this shape.

### Statements that share a tuple

A statement is identified by its statement id, not by its tuple. A graph in multigraph mode holds the same
`(s, p, o, graph)` more than once (parallel edges), and the export lists each statement on a line of its own, ordered
by its qualifiers. The key of a relationship is its tuple (below), so the tuple is one entity, and the entity hashes
every statement it holds:

```text
one statement      rel      as above
several statements rel_all  = interior({ "m": interior({ u32be(0): h_0, u32be(1): h_1, ... }) })
                   where h_0, h_1, ... are the `rel` hashes of the statements, sorted as byte strings (equal hashes are
                   kept: two statements with the same qualifiers are two entries)
```

The statement ids are not in the hash, so the root does not depend on them, nor on the order the statements were
written. A tuple with one statement hashes as above, so a graph that has none of this has the root it always had. A
tuple whose statements could not be read is the one `unreadable` entity. In an export file the rule is the same: two
or more `rel` lines with one tuple are the several statements of that tuple.

The replay that a root is computed from keeps the same distinction. A statement id used again replaces its statement
(the old tuple loses it, the new one gains it); a statement deleted by id leaves the others of its tuple; a relationship
that could not be read takes every statement of its tuple, and a statement created there resolves it.

## Where an entity goes in the tree

An entity has a **key**, a byte string:

- node: `utf8(id)`;
- relationship: `enc(s) || enc(p) || enc(o) || g`, where `enc(x)` is the decimal byte length of `utf8(x)`, a colon, then
  `utf8(x)`, and `g` is the single byte `-` for the default graph or the byte `+` followed by `enc(graph)` for a named
  graph.

An entity's **path** is the first four hex digits of `H(key)` (lowercase, so `H("a")` starting `ca97...` gives the path
`c`, `a`, `9`, `7`).

Entities of one kind form a tree four levels deep. A _bucket_ at depth 4 is `interior({ key: entity hash })` over the
entities that share a path. A bucket at depth 3, 2 or 1 is `interior({ digit: child bucket hash })`, where `digit` is
the one hex digit (one byte, an ASCII character) that extends the path. The **kind root** is
`interior({ digit: depth-1 bucket hash })`. A bucket with no entity under it does not exist, so it is not a child of
its parent; a graph with no nodes has the kind root `interior({})`.

Hashing a key to place it spreads entities evenly whatever their names look like. A prefix of the name would not: every
id in a graph that begins `patient-` would land in one bucket.

## The root

```text
root = interior({ "n": kind root of the nodes, "r": kind root of the relationships })
```

Both children are always present. The root of the empty graph is therefore a fixed value:

```text
E    = H(0x01)                            = 4bf5122f344554c53bde2ebb8cd2b7e3d1600ad631c385a5d7cce23c7785459a
root = H(0x01 || 00000001 "n" || E || 00000001 "r" || E)
     = 97651bee772402dc59a6161209d172b045cd0395a0460fc2bd30da2155fba437
```

## Reading a spec 263 export file

An export file (header line, node lines, relationship lines, one JSON object per line, UTF-8) holds exactly the state
above. Reading it:

1. A first line with `"type":"header"` is the header. If its `format` is not `ivg-ledger-export` or its `version` is
   not `1`, `2` or `3`, stop: the file is in a format this document does not describe. A file with no header (written by
   4.7.x) is read the same way, as version 1.
2. A line with `"type":"node"` is the node `id` with `labels` (a list) and `props` (an object of strings).
3. A line with `"type":"rel"` is the relationship `(s, p, o, graph)` with `quals` (an object of strings); `graph` is
   `null` for the default graph. Ignore `stmt_id` if the file has it.
4. Versions 2 and 3: where an item could not be read, the file holds the marker `{"unreadable":true}` where its value
   would be. A property or qualifier value that is the marker is `unreadable`; a `labels` that is the marker is an
   unreadable label set; a node line with `"unreadable":true` is an unreadable node, and it has `labels` and `props` only
   when it holds a label or a property that was recorded after the mark (then it is the `node_u` of "A node that could
   not be read and holds state"; a line with neither is the `unreadable` hash alone); a rel line with
   `"unreadable":true` is an unreadable relationship (it has no `quals`). Nothing else is a marker: the
   empty string is a value, and an item that is not in the file is absent. A marker in a version 1 file, an
   `unreadable` that is not `true`, or a marker object with any other key is an error. The reason a mark was made is
   not in the file and is not in the root.
5. Version 3 only (spec 266): a property or qualifier value may be a typed value, `{"type":<kind>,"value":<text>}`,
   where the kind is one of `integer`, `float`, `boolean`, `string`, `list`, `map` and the text is a string. The value
   is its text: the root hashes text, never the kind. A typed value with another key, another kind or a text that is
   not a string is an error, and so is any object other than the marker in a file that is not version 3.
6. Build the tree as above and print the root.

A file is version 3 when it holds a typed value that is not a string 4.8.0 reads as that string
(contracts/ledger-format.md, "Export"), else version 2 exactly when it holds an unreadable item; the file of a graph
with neither is version 1, byte for byte as before. The importer that reads version 1 only refuses a version 2 file before it writes anything, because the
tables hold values and cannot hold "could not be read".

`iris_vector_graph.ledger.state_root.state_root_from_export(path)` does this, and `GraphLedger.state_root(revision_id)`
returns the root of a revision's reconstruction. They are equal for the same graph state.

An as-of read (`execute_cypher(..., as_of=...)`) answers from that same reconstruction, so the graph it reads is the
graph whose root `state_root(revision_id)` returns. An unreadable item is not a value there either: a read whose answer
depends on one fails naming it, and one that asked for the marker gets the unreadable value, never an empty string or a
missing row.

## Test vectors

Each row is a graph state and its root. `U` marks an unreadable value. A node is `id: [labels] {props}`; a
relationship is `(s, p, o, graph) {quals}`.

| #   | State                                                                                                                       | Root                                                               |
| --- | --------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------ |
| 1   | the empty graph                                                                                                             | `97651bee772402dc59a6161209d172b045cd0395a0460fc2bd30da2155fba437` |
| 2   | `a: [] {}`                                                                                                                  | `8881e9fd8b066e7c81a7f86c49bc3f6d81a24eed1f587a085edac43f8da0ec93` |
| 3   | `a: [L] {k: "v"}`                                                                                                           | `654756f003533ecc15e4632273e9ecb21d0fc215ff84f2ebdd4f5c00d1458ff4` |
| 4   | `a: [L] {k: ""}` (an empty string is a value)                                                                               | `84ab939cc9f6e92606f1ff23c1cf92e0c540f503759fa6872ee2194f991ee390` |
| 5   | `a: [L] {k: U}` (the property could not be read)                                                                            | `b3a9963c67f82526cc05fb60e1d6a919e065e7e4e9ca2910a6e9361d46123d61` |
| 6   | `a: [L] {}` (the property is absent)                                                                                        | `b2c40431bf1ecbad2a46c1ecb51944231d67ace234160d3ef1637cd835da1378` |
| 7   | `a: U {k: "v"}` (the label set could not be read)                                                                           | `a6f1b1108cdeaff8bee1c7c0735631f5f37f2824b22cbfe3f429ea67f25e276f` |
| 8   | `a: U` (the node could not be read)                                                                                         | `17220dec0647c64bc1e1332dc802a3a7c3efb4549438dce5c0a6ad955bae62a7` |
| 9   | `é: [] {"a\nb": "x\ny", "ünï": "ç"}` and the node with the empty id `"": [] {}`                                             | `44f140faf4e1cd81dc8a277e64ac1a15a53f3db1795758bd8784fd6b6b67b105` |
| 10  | `n: [] {"～" (U+FF5E): "1", "😀" (U+1F600): "2", "a": "3", "B": "4", "aa": "5"}` (sorts differently in UTF-8 and in UTF-16) | `f67cc5d7de9481993bc896e1618079b01c068dbede56f47f15804c1c5ee6684c` |
| 11  | `a: [] {}`, `b: [] {}`; `(a,KNOWS,b,-) {w:"1.0"}`, `(a,KNOWS,b,"g1") {}`, `(b,KNOWS,a,-) {w: U, x: ""}`, `(a,LIKES,b,-) U`  | `3356ca1a2a46a32f811271df05426c6e616026c0d21861ab4d081f669b8c3f03` |
| 12  | `a: U+[L] {k: "v"}` (the node could not be read; a label and a property were recorded after)                                | `39c431e40e3bf516dbc94e4aeb39473342a63a4b4d2a3409fd7906e17a510ee4` |
| 13  | `a: U+[] {k: ""}` (the node could not be read; the empty string was recorded after)                                         | `3787c31d83ca3e4c9b10d2c1157393a2b79f3a415cac3fbda0fc3034bd484197` |

Vectors 3 to 6 differ in one place and have four different roots: a value, the empty string, an unreadable value and
an absent one are four different states.

Vectors 12 and 13 write `U+` for a node that could not be read and holds state. In vector 12 the node's hash is
`H(01 || 00000001 "l" labels || 00000001 "p" props || 00000001 "u" unreadable)`, with `labels = H(01 || 00000001 "L" ||
H(00))` (`9e88c047...26c5`), `props = H(01 || 00000001 "k" || H(00 || "v"))` (`4331a06a...bb45`) and `unreadable =
H(02)` (`dbc1b4c9...d986`); the node is `7e1c42fa...c582`, and its key `a` is placed like the node of the worked example
below.

## Worked example

Vector 2, `a: [] {}`, with `openssl` and `xxd`. Every line is one `H`:

```bash
h()    { openssl dgst -sha256 -binary | xxd -p -c 64; }     # bytes in, hex out
len4() { printf '%08x' "$1" | xxd -r -p; }                  # u32be
unhex() { printf '%s' "$1" | xxd -r -p; }

E=$(printf '\001' | h)                                      # interior with no children
N=$( ( printf '\001'; len4 1; printf 'l'; unhex $E; len4 1; printf 'p'; unhex $E ) | h )   # the node
P=$(printf 'a' | h)                                         # ca978112...  -> path c a 9 7
B4=$( ( printf '\001'; len4 1; printf 'a'; unhex $N ) | h ) # bucket c/a/9/7 holds the key "a"
B3=$( ( printf '\001'; len4 1; printf '7'; unhex $B4 ) | h )
B2=$( ( printf '\001'; len4 1; printf '9'; unhex $B3 ) | h )
B1=$( ( printf '\001'; len4 1; printf 'a'; unhex $B2 ) | h )
KN=$( ( printf '\001'; len4 1; printf 'c'; unhex $B1 ) | h ) # kind root of the nodes
( printf '\001'; len4 1; printf 'n'; unhex $KN; len4 1; printf 'r'; unhex $E ) | h
# 8881e9fd8b066e7c81a7f86c49bc3f6d81a24eed1f587a085edac43f8da0ec93
```

The intermediate values are `N = b175330589044284a3e944a401d89e9694908f15e40acb277ee5fbab8990b6de` and
`KN = b08adb33936d6f52a1b82914928c5e41e524f6f46e093894af914383242ce44a`.

## The cost of a change, and why the tree has four levels

A commit changes a few entities in a graph that may hold millions. If an interior node held every entity of a kind
directly, one changed property would re-hash a node whose input is the whole level: about 2.7 MB for 60,000 nodes. The
four fixed levels bound the work: a change re-hashes the entity, its bucket, three buckets above it, the kind root and
the root, and each of those absorbs at most sixteen children (the bottom bucket, a handful of entities).

Measured by the unit test (`test_one_entity_changed_in_a_100000_entity_graph_costs_a_handful_of_hashes`) on a graph of
100,000 entities (60,000 nodes and 40,000 relationships), changing one node's property:

| Choice                                            | SHA-256 operations | Bytes absorbed |
| ------------------------------------------------- | -----------------: | -------------: |
| one flat level (every entity under the kind root) |                  7 |      2,760,000 |
| 1 level of 16                                     |                  9 |        174,000 |
| 1 level of 256                                    |                  9 |         20,500 |
| 2 levels of 16                                    |                 10 |         11,900 |
| 3 levels of 16                                    |                 11 |          2,800 |
| **4 levels of 16 (this construction)**            |             **11** |      **2,440** |
| 6 levels of 16                                    |                 14 |          2,600 |

Counting operations alone would favour the flat tree (fewest operations, one of them enormous); the budget therefore
counts the bytes each operation absorbs as well. The count is the same for a graph of a thousand entities, so it does
not grow with the graph. A commit that changes 100 nodes hashes the shared upper levels once and costs 793 operations
(117 KB), against 1,100 operations if each change were hashed alone.

Four levels of 16 hold about 65,000 buckets: a graph of 10 million entities has about 150 entities in a bottom bucket.

What was rejected, and why:

- **A flat tree**, one interior node per kind: a whole level is re-hashed on every commit (above).
- **Grouping by a prefix of the name**, as the spec first suggested: real ids share prefixes (`patient-0001`,
  `patient-0002`), so most entities land in a few buckets and the tree degrades to the flat one. A hash of the key
  spreads them evenly.
- **A tree whose shape depends on the state** (split a bucket when it grows past a limit): two implementations must
  then agree on when to split, and the incremental update has to merge and split. A fixed shape is the same function of
  the state for everyone.
- **A binary tree over the sorted list of entities**: an insert shifts every later position, which changes every node
  to its right.
- **A homomorphic set hash** (XOR or modular sum of item hashes): an O(1) update, but it is not a tagged tree, and an
  XOR of hashes is not collision resistant against a chosen set of items.

## The revision chain

The state root says what a graph contains. The **chain** says that the history that produced it was not edited. It is
specified here because it uses the same hash and the same rule for byte strings.

Each revision has a **chain hash**, a lowercase hex SHA-256, computed when it commits:

```text
enc(x)            = decimal byte length of utf8(x), ":", utf8(x)
records_digest    = r_n, where r_0 = 64 zeros, and r_i = SHA-256-hex(r_(i-1) || d_i) over the ASCII hex strings
chain_hash(k)     = SHA-256-hex( enc("ivg-ledger-chain-v1")  || enc(prev) || enc(seq) || enc(kind)
                                 || enc(committed_ms) || enc(actor) || enc(actor_type) || enc(conn_user)
                                 || enc(op_count) || enc(state_root) || enc(records_digest) )
```

- `d_i` is the **record digest** of the revision's i-th mutation record in ordinal order: the SHA-256, lowercase hex,
  of the UTF-8 bytes of the record's canonical JSON, defined under "The record digest" below. A redacted record (spec 256) keeps its digest, so a redaction changes no `d_i`.
- `prev` is the previous revision's chain hash; for revision 1 it is 64 zeros.
- `seq`, `committed_ms` and `op_count` are decimal integers with no leading zeros. `kind` is the revision kind
  (`genesis`, `changeset`, `adoption`, `redaction`, `seal`).
- `state_root` is the revision's recorded state root in hex, or the empty string when none was recorded (a revision
  of a ledger sealed after the fact, before its seal, has none; see "Recording the root at commit" below). The chain
  hash names the field either way, so filling it changed no existing hash.
- An absent text (an `actor`, `actor_type` or `conn_user` that is null, a `state_root` not recorded) is the empty string,
  so `enc` of it is `0:`. It is never the word `None` or `null`. The server writes it that way and so does the Python
  client (`iris_vector_graph.ledger.chain.enc(None)` is `b"0:"`).
- The chain covers only what a redaction leaves in place. It does not cover `message`, `source`, `correlation_id`,
  `idempotency_key` (redaction clears them), and it does not cover the random `revision_id`.

### The record digest

A record is digested as the UTF-8 bytes of one line of JSON with exactly these ten keys, in this order (ascending), no
spaces after `:` or `,`, and no other key:

| Key           | JSON type        | Holds                                                                                                                                                                                   |
| ------------- | ---------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `attr`        | string           | The label, property key or qualifier key the operation names; `""` when it names none. An unreadable mark names what it covers: `""` (the entity), `labels`, `prop:<key>`, `qual:<key>` |
| `entity_id`   | string           | A node's id. A relationship's statement id, as decimal digits (`"1"`, never `1`). A relationship marked unreadable by tuple: the tuple's JSON text                                      |
| `entity_kind` | string           | `node`, `rel`, or `revision` (the audit record of a redaction)                                                                                                                          |
| `flags`       | array of strings | The record's flags in the order they were stored, which is not sorted: `genesis`, `assigned_stmt`, `cascade`, `prior_unreadable`. `[]` when there are none                              |
| `graph`       | string or `null` | A named graph's name. `null` for a record with no graph, which is every record of a commit in the default graph. A genesis statement in the default graph is `"\u0000"`, see below      |
| `new`         | string or `null` | The value after the operation, always as a string (`"1"`, never `1`); `null` when the operation leaves no value                                                                         |
| `op`          | string           | The operation: `create_node`, `set_prop`, `create_rel`, `set_qual`, `mark_unreadable`, ...                                                                                              |
| `ordinal`     | integer          | The record's position in its revision, from 1                                                                                                                                           |
| `prior`       | string or `null` | The value before the operation, a string; `null` when there was none                                                                                                                    |
| `seq`         | integer          | The revision's sequence number                                                                                                                                                          |

An integer is written in decimal with no sign, leading zero, fraction or exponent. A string is written between double
quotes with this escaping and no other: a quote is `\"`, a backslash is `\\`, U+0008 is `\b`, U+000C is `\f`, U+000A is
`\n`, U+000D is `\r`, U+0009 is `\t`, and any other character below U+0020 is `\u00` followed by two **lowercase** hex
digits (`\u001f`, `\u000b`). Every other character is written as itself, encoded as UTF-8: the slash, U+007F, a
no-break space, U+2028, and every non-ASCII character (a character outside the BMP is its four UTF-8 bytes, not a
surrogate pair). The digest is of those bytes.

**The default graph of a genesis.** A record a commit writes for the default graph has `"graph":null`. A genesis keeps
the graph of an `rdf_edges` row as the table stores it, and IRIS stores SQL's empty string `''` as a single NUL
character, so the `create_rel` and `set_qual` records of a genesis statement in the default graph carry `"graph":"\u0000"`
(six characters in the text, one NUL in the value). The genesis records of nodes do not: they carry `null`. The text
of such a `create_rel` record's `new` holds the statement's tuple JSON, which spells the graph the same way
(`{"graph":"\u0000","o":...}`), and inside the record's own JSON that text is escaped like any string. The two are
different bytes and so different digests: a verifier that reads the NUL as `null` computes a digest the server never stored.

**What a SQL reader sees.** The view `ledger_records` returns the stored graph as it is, and SQL has no NUL character
in a string: the `graph` column is SQL NULL where the record's JSON has `null`, and the empty string `''` where it has
`"\u0000"`. A SQL reader recovers the digest's input with that rule and no other: NULL is `null`, `''` is `"\u0000"`,
anything else is the graph's name (a graph is never named by the empty string). The columns `prior` and `new` come with
`prior_null` and `new_null` (1 for JSON `null`; a `null` and an empty string are different bytes), and `flags` is the
array joined by commas. `tests/oracle/ledger_state_root.py` (`canonical_json`, `record_digest`, `graph_of_view`) writes
this out from this section alone, and `tests/e2e/test_480_record_digest_e2e.py` compares it with every stored record and
digest of a live ledger, including a record with every field, ids with every character above, and a genesis record in the
default graph.

A ledger that was written before the chain existed gets one revision of kind `seal`, once, that computes the digests
and hashes of the revisions it already holds and records the chain hash of the last of them. From the seal on the
chain is original; the sealed span was hashed after the fact, so it proves nothing about edits made before the seal.

A holder of an **anchor** (`seq` and chain hash of the head, `GraphLedger.anchor()`) can later prove the history was not
rewritten or cut short: `GraphLedger.verify(anchor=...)` reports an anchor the chain no longer contains.

## Recording the root at commit

Every revision of a sealed ledger records the state root of the graph as it stands after the revision (spec 265
FR-009). The root is the second thing the chain hash names after the record digests, so a recorded root cannot be edited
without breaking the chain. It is **recorded in the same transaction as the revision, under the head lock**, and it is
either right or empty; a commit never records a root it did not compute from the ledger's own records.

The root of a revision is a function of the revision's records and the state before them, exactly what a replay of the
records from revision 1 computes. It is not read from the live tables: the tables hold values only (an unreadable item
has no row there), and erasure takes rows out without a record. `verify()` compares the recorded root with a replay, so
the recorded root has to be the replay's, whatever the tables hold.

### What is stored

Two structures live in `^IVG.Ledger`, so `PurgeAll` takes them with the rest. Neither holds anything a record does not;
both can be rebuilt from the records, and `verify()` is what notices when they are not what the records say.

- **The replayed state** (`"sh"`): the same logical graph `GraphState` keeps in memory: a node per `(graph, id)` with
  its labels and properties, an index of the named graphs that hold an id, a statement per statement id with its tuple
  and qualifiers, the live statements of each tuple (one or several), and the relationships that could not be read. A value is stored as
  `"S"_value` or `"U"` (unreadable); user text is a subscript only behind a one-character prefix, because an empty
  string is not a subscript and `"10"` sorts before `"9"`. It is what lets a commit re-hash a node whose one property
  changed without reading the whole graph.
- **The tree** (`"tr"`): per kind (`"n"` nodes, `"r"` relationships), the entity hashes (`"E"`, under the four-digit path
  and the hex of `H(key)`, with the key's bytes) and the hash of every bucket at depths 1 to 4. The kind roots are
  recomputed from the sixteen depth-1 buckets at the end of each commit; the root is one more hash over the two.
- `("sr","at")`: the `seq` the two structures reflect. A commit that finds it is not the head records no root and
  leaves both alone (the "right or empty" rule). It is set by the genesis and by a seal.

### What a commit touches

The records of the revision are applied to the replayed state in order, with the rules `GraphState.apply` has (an
operation on a node that is not there is dropped; a default-graph write to a node only a named graph holds makes an
implicit default-graph node; the same id in two graphs is two nodes; statements are named by id and found by tuple; a
node, label set, property, relationship or qualifier that could not be read is the unreadable value). Each record names
the entity it touches. After the last record, each touched entity is hashed **once** from the replayed state, and each
touched bucket is re-hashed once, bottom up: the entity, its bucket, three buckets above it, the kind root and the root.
That is the 11 operations and about 2.4 KB the cost table above counts for one changed entity, plus the work of
reading the entity's own labels and properties; it does not grow with the graph.

The ledger keeps a count of the hash operations and bytes of the last revision (`Graph.KG.LedgerState.LastCost()`), which
the budget test reads.

### What it costs a commit, measured

`scripts/bench/ledger_state_root_commit.py` commits a changeset of 100 operations (a third `create_node` with a label
and two properties, a third `set_property` on an existing node, a third `create_relationship` with a qualifier) 60 times
after 5 unmeasured ones, in a scratch namespace of an enterprise IRIS 2026.3 container, over a graph of `--base` nodes
and half as many relationships. Latency is the client's wall time for `ledger.commit`, over TCP to the same host. The
three builds are the 4.7.2 classes (no chain), this checkout with the root switched off (the chain, the digests, the
same transaction, no tree) and this checkout:

| Graph before the ledger | Build                      | Median (ms) | p95 (ms) | Max (ms) | Median against 4.7.2 |
| ----------------------- | -------------------------- | ----------: | -------: | -------: | -------------------: |
| 2,000 nodes             | 4.7.2 (no chain)           |        75.7 |     96.2 |    101.3 |                    - |
| 2,000 nodes             | chain, no root             |        77.1 |    100.7 |    110.7 |                +1.8% |
| 2,000 nodes             | chain and root             |        84.5 |    107.9 |    135.2 |               +11.6% |
| 2,000 nodes             | chain and root, second run |        82.9 |    103.8 |    105.5 |                +9.5% |
| 10,000 nodes            | 4.7.2 (no chain)           |       129.0 |    152.2 |    154.9 |                    - |
| 10,000 nodes            | chain and root             |       139.8 |    159.4 |    223.2 |                +8.4% |

The ceilings (SC-005) are 25% on the median and 500 ms at the 95th percentile for a 100-operation changeset: the
measured overhead is under half of the first and the p95 under a third of the second. The root is not the cost that grows
with the graph; the tables the commit writes are. One run of each build is what the table holds (the second run of the
2,000-node case shows the spread: about 2 ms on the median), so read the percentages to the nearest few points.

The genesis builds the replayed state and the tree once: 193 ms for 2,000 nodes and 1,000 relationships (125 ms on 4.7.2)
and 963 ms for 10,000 nodes and 5,000 relationships (180 ms on 4.7.2). It is linear in the graph, and so is a `seal()`
over a ledger that has no root. A redaction rebuilds the replayed state from the remaining records in one transaction,
which is linear in the history, not in the change.

A graph of 1,000 nodes and 5,000 relationships built by commits has the root a second implementation computes from its
export file, `state_root_from_export` computes the same one, and `verify()` finds all 25 recorded roots intact (SC-003;
`test_19` in `tests/e2e/test_480_stateroot_e2e.py`, 4 s for the build and the check).

The replayed state is stored beside the live tables and the tree, so a ledger holds roughly the content of the graph a
second time.

### The genesis, and a ledger that has no root

The genesis revision (enable) applies its records to an empty state, so the genesis root is the root of the whole graph
as the genesis captured it. Building the replayed state and the tree is linear in the size of the graph, once.

A ledger written before 4.8.0 has no chain and no state. **One `seal` revision** gives it both (decided, spec 265 open
question 3): it computes the chain over the revisions already there, replays every record once to build the replayed
state and the tree, and records the root of the result as its own. The revisions before the seal have no recorded root
(`state_root` is the empty string in their chain entry, and their chain hash names it as empty); `verify()` reports how
many it skipped and does not call it a failure. The chain is original from the seal on (as above), and so is the root.
`state_root(revision)` still computes the root of any earlier revision on demand from its reconstruction.

A ledger sealed by a build that recorded no roots (a development ledger, never a release) is brought up the same way:
the next `seal()`, or the next commit, writes a `seal` revision that builds the tree and records the root.

### Redaction

A redaction (ADR-0013) turns the records of a target into tombstones and leaves the chain as it was. The replayed state
holds the target's content, though, and no replay of the records that remain would. So the last step of a redaction, in
its own transaction, **rebuilds the replayed state and the tree from the records that remain**, revision by revision:

- the rebuild is the same replay `verify()` runs, so the root of every revision after the redaction recomputes;
- at each revision that recorded a root, the rebuild compares the replay's root with the recorded one. A revision whose
  recorded root the remaining records no longer reproduce is one whose state included the target's content: its root
  can no longer be recomputed. It is **not** rewritten (the chain covers it, and rewriting it would change a chain hash);
- the redaction revision records those revisions, one record per run of consecutive seqs (`op` `redact`, entity kind
  `revision`, attribute `state_root`, the first seq in the id, the last in the new value), so the fact is in the
  history, covered by the chain, and not only in the verifier's output (FR-043). The redaction revision's own root is the
  root of what remains.

`verify()` reads those records. A recorded root that does not match its replay is `redacted` when a redaction revision
names its seq, and a **mismatch** (a failure, with the root found and the one expected) when none does. A root that
matches is `ok` whether or not a redaction touched earlier revisions. The tombstone of a record the replay needs is not
guessed at: the replay skips it, as it always has.

An erasure with no redaction after it (live rows gone, records intact) changes no replayed state: the records still say
the content exists, and the roots keep saying so. That is the divergence `verify()` already reports between the store
and the replay.

### What `verify()` reports

`verify()` has a third finding beside the chain and the store: the **roots**. For each revision with a recorded root it
replays to that revision and compares:

| Status         | Meaning                                                                                                          |
| -------------- | ---------------------------------------------------------------------------------------------------------------- |
| `ok`           | the replay's root is the recorded root                                                                           |
| `mismatch`     | it is not, and no redaction names the revision: the failure names the `seq`, the root found and the one recorded |
| `redacted`     | it is not, and a redaction revision names the revision (it is covered by the chain, not recomputable)            |
| `not_recorded` | the revision has no recorded root (before a seal, or a ledger whose tree was invalid when it committed)          |

`report.ok` needs the chain intact, the store equal and no `mismatch`. A report counts the roots checked, `redacted` and
`not_recorded` separately, so a reader sees how much of the history the roots cover.

### What a redaction accounts for

The chain cannot tell a redaction from an edit: a tombstone keeps the digest of the record it replaced, so a record
replaced by a tombstone with that digest leaves every chain hash as it was, whoever replaced it. What tells them apart
is the revision the redaction commits, which is chained like any other. For each revision the redaction tombstoned
records of, it holds one record: `op` `redact`, entity kind `revision`, entity id the seq, `new` the number of records
tombstoned (with no attribute; the note of the previous section has the attribute `state_root`).

`verify()` holds the tombstones the history contains to those accounts, in the same pass as the replay, and reports the
result as `report.redactions`:

| Finding                        | Meaning                                                                                                  |
| ------------------------------ | -------------------------------------------------------------------------------------------------------- |
| `tombstone_unaccounted`        | a revision holds more tombstones than the redactions that name it say they wrote (none, for most edits)  |
| `redaction_undone`             | a redaction says it tombstoned more records of a revision than are tombstones now: a record was put back |
| `redaction_names_future`       | a redaction names a revision that is not before it                                                       |
| `redaction_account_unreadable` | an account whose count or seq is not a number                                                            |

Each names the `seq`, the record ordinal where there is one, and the number found and the number the accounts give.
`report.ok` needs `report.redactions.ok`. An erasure with no redaction after it (live rows gone, records intact)
tombstones nothing, so it has nothing to account for.

### What stays append-only, and what does not

Nothing in IVG edits, reorders or deletes a revision or a record. A revision row is refused an `UPDATE` (the one
exception is the redaction's clearing of the four free-text columns, and only for a revision the redaction tombstoned
records of), a `DELETE` and an object save or delete; a record is held in a global, has no SQL write path, and is written
by the commit and the redaction only. The chain hash and the record digests are written by the commit and the seal only,
and a redaction leaves every one of them as it was. The tests pin each writer by name
(`tests/unit/test_480_append_only_sources.py`) and attempt each path against a live ledger
(`tests/e2e/test_480_append_e2e.py`).

Three things are outside that guarantee, and the chain finds them rather than prevents them:

- **An administrator's edit.** `UPDATE %NOTRIGGER`, `DELETE %NOTRIGGER`, a direct write to `^IVG.Ledger` and a row
  `INSERT` (an insert beyond the head, or a gap) are not refused by IVG; `verify()` names the revision, record and kind
  of each. `Graph.KG.Ledger.PurgeAll` is the test and admin reset: it removes the whole ledger, and no IVG interface
  calls it.
- **A chain removed whole.** A ledger whose chain entries are all gone looks like one written before 4.8.0, and a seal
  then computes a chain over the records as they are. `verify()` reports the sealed span (`sealed_through`,
  `original_from`), and an anchor kept outside IVG (`ledger.anchor()`) finds it (`anchor_hash_differs`). A chain that
  lost only some entries is different: if the head's entry is missing while the ledger records that it had a chain,
  the ledger is **damaged, not unsealed**, and a commit, a seal and a redaction refuse it, writing nothing.
- **A restored backup.** An older copy of the ledger restored over a newer one is a shorter chain; an anchor held
  outside IVG reports it (`anchor_beyond_head`). `restore_snapshot` itself refuses an archive that carries a ledger when
  the ledger it would overwrite has revisions (`LedgerHistoryExistsError`, before anything is erased); a restore into a
  database whose ledger is empty is unchanged.

### What the chain does not cover

The root and the chain cover graph content and the facts a redaction leaves in place. A revision's free text (message,
source, correlation id, idempotency key) is in neither (spec 265 open question 1, decided: no).
