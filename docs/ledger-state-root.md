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
vectors, a worked example, the cost, and the revision chain that sits next to the root.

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
   not `1` or `2`, stop: the file is in a format this document does not describe. A file with no header (written by
   4.7.x) is read the same way, as version 1.
2. A line with `"type":"node"` is the node `id` with `labels` (a list) and `props` (an object of strings).
3. A line with `"type":"rel"` is the relationship `(s, p, o, graph)` with `quals` (an object of strings); `graph` is
   `null` for the default graph. Ignore `stmt_id` if the file has it.
4. Version 2 only: where an item could not be read, the file holds the marker `{"unreadable":true}` where its value
   would be. A property or qualifier value that is the marker is `unreadable`; a `labels` that is the marker is an
   unreadable label set; a node line with `"unreadable":true` is an unreadable node (it has no `labels` or `props`); a
   rel line with `"unreadable":true` is an unreadable relationship (it has no `quals`). Nothing else is a marker: the
   empty string is a value, and an item that is not in the file is absent. A marker in a file that is not version 2, an
   `unreadable` that is not `true`, or a marker object with any other key is an error. The reason a mark was made is
   not in the file and is not in the root.
5. Build the tree as above and print the root.

A file is version 2 exactly when it holds an unreadable item; the file of a graph with none is version 1, byte for
byte as before. The importer that reads version 1 only refuses a version 2 file before it writes anything, because the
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

Vectors 3 to 6 differ in one place and have four different roots: a value, the empty string, an unreadable value and
an absent one are four different states.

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
  of the record's canonical JSON (keys in alphabetical order, compact, as `Graph.KG.Ledger.CanonicalRecord` writes
  it). A redacted record (spec 256) keeps its digest, so a redaction changes no `d_i`.
  Every text field in it (`attr`, `entity_id`, `entity_kind`, `graph`, `new`, `prior`) is a JSON string, a
  relationship's numeric id included (`"entity_id":"1"`), and an absent value is `null`.
- `prev` is the previous revision's chain hash; for revision 1 it is 64 zeros.
- `seq`, `committed_ms` and `op_count` are decimal integers with no leading zeros. `kind` is the revision kind
  (`genesis`, `changeset`, `adoption`, `redaction`, `seal`).
- `state_root` is the revision's recorded state root in hex, or the empty string when none was recorded (this release
  records none at commit; the chain hash still names the field, so a later release can fill it without changing any
  existing hash).
- The chain covers only what a redaction leaves in place. It does not cover `message`, `source`, `correlation_id`,
  `idempotency_key` (redaction clears them), and it does not cover the random `revision_id`.

A ledger that was written before the chain existed gets one revision of kind `seal`, once, that computes the digests
and hashes of the revisions it already holds and records the chain hash of the last of them. From the seal on the
chain is original; the sealed span was hashed after the fact, so it proves nothing about edits made before the seal.

A holder of an **anchor** (`seq` and chain hash of the head, `GraphLedger.anchor()`) can later prove the history was not
rewritten or cut short: `GraphLedger.verify(anchor=...)` reports an anchor the chain no longer contains.
