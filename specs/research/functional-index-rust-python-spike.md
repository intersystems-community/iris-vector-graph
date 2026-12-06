<!-- markdownlint-disable MD013 MD060 -->

# Spike: functional indexes in Rust (rzf callout) against pure ObjectScript

Measured 2026-11-29 on an arm64 container (OrbStack, Apple laptop, not idle),
IRIS 2026.1.6.627 with an enterprise key, rzf `381b832` plus the spike patch,
Rust 1.100 release build. Single runs, three reps interleaved; spread under 5%.
Not a benchmark: it answers whether the idea pays and where the cost is.

## Verdict

- Rust pays when each row needs real compute (about 50 simple ObjectScript
  statements or more). At 1,000 rounds of mixing it is 14 times faster.
- On IVG-style bookkeeping indexes (global writes, no compute) Rust through
  rzf as shipped loses by 1.8 to 3.2 times. Most of that loss is rzf's own
  wrapper code, not the kernel: a write through the raw Callin shims costs
  0.09 us, the same as ObjectScript, and through rzf 0.48 us. With a
  borrowed-push write path Rust is within 1.05 to 1.4 times of ObjectScript.
- It does not beat ObjectScript on bookkeeping, because what is left is the
  `$ZF` call (0.55 us) and the kernel's own write cost.

## What was built

- `src/lib.rs`: a `$ZF` library. Adjacency (`adj_put`: four global writes per
  row, as IVG's `Graph.KG.Adjacency.Put`) and a text-token index (`tok_put`:
  tokenize, then two writes per distinct token). Variants: `*_zn` (shipped
  `NameSpace::try_default`), plain (`NameSpace::current`), `*_fast` (borrowed
  push, below), `tok_keys` (Rust returns the keys, ObjectScript writes).
- `cls/Spike/`: for each variant a `%Library.FunctionalIndex` class, its
  ObjectScript twin, and tables with and without the index. Signatures follow
  IVG's working `Graph.KG.AdjIndex`. Compile the `*Idx*` classes before the
  `Edge*` and `Doc*` tables.
- Spike patches to rzf (branch `spike/functional-index` only): `NameSpace::current()`,
  and `spike_fast_set` / `spike_fast_incr` / `spike_raw_set_n` in `lib.rs`.

## Correct

After 3,000 rows each, the Rust and ObjectScript indexes are identical (12,000
nodes); so are the fast and split variants (12,000 and 80,099 nodes). A
rolled-back insert leaves no `out` entry. After a SQL `DELETE` and `UPDATE` the
two are still identical. `$INCREMENT` counters are not undone by `TROLLBACK`, in
either version (that is `$INCREMENT` semantics, and it applies to IVG's degree
counters too).

## Index cost (30,000 edges; 10,000 documents of 40 words)

| Variant                                              | Edges, index cost s | us/row | Docs, index cost s | us/doc |
| ---------------------------------------------------- | ------------------- | ------ | ------------------ | ------ |
| No index                                             | 0                   | 0      | 0                  | 0      |
| ObjectScript functional index                        | 0.10                | 3.2    | 0.62               | 62     |
| Rust, rzf as shipped (`ZN` per write)                | 0.40                | 13.3   | 1.65               | 165    |
| Rust, rzf wrappers, no `ZN`                          | 0.29                | 9.8    | 1.14               | 114    |
| Rust, rzf with exact-size push (`argstk-exact-size`) | 0.18                | 5.9    | 0.76               | 76     |
| Rust, borrowed-push fast path                        | 0.14                | 4.7    | 0.65               | 65     |
| Rust computes keys, ObjectScript writes              | n/a                 |        | 0.66               | 66     |
| Embedded Python through `iris.gref` (no pyo3)        | 0.12                | 3.9    | 0.74               | 74     |

The insert alone, without an index, takes 0.11 s for the edges and 0.06 s for the documents.

Documents are write-bound: about 70 global writes a document at roughly 0.9 us
each inside a transaction. No language changes that, so the fast path and the
split design both land on ObjectScript's number.

## Where the cost goes

| Operation                              | ObjectScript | Rust, raw Callin shims | Rust, rzf wrappers |
| -------------------------------------- | ------------ | ---------------------- | ------------------ |
| Global set, one node                   | 0.065 us     | 0.086 us               | 0.48 us            |
| Global set, distinct nodes             | 0.07-0.09 us | 0.095-0.113 us         | 0.56 us            |
| Call: method / `$ZF(-3)` noop, no args | 0.035 us     | 0.54 us                |                    |
| `$ZF(-3)` noop, five string arguments  |              | 0.81 us                |                    |

- rzf pushes every short string (each subscript and the value) by boxing a whole
  32 KB `IrisAStr` (64 KB wide), zeroed, as `Box<IrisAStr>`, saving it in the argument stack's buffer `Vec`, and freeing it
  on drop; a `GlobalRef` also allocates a `String` per subscript. A five-subscript
  write is about a dozen allocations, which accounts for the 0.4 us. The kernel
  copes with borrowed bytes, so the fast path pushes `&str` straight to
  `iris_push_str_a`.
- Remaining gap on adjacency (4.7 against 3.2 us a row) is the `$ZF` dispatch
  (0.54 us) plus argument handling (0.27 us for five strings). Packing the five
  arguments into one string saved only 0.15 us a row. `$ZF(-6)` by ordinal was not
  measured: `$ZF(-4,1,lib)` returned a number `$ZF(-6)` rejected, and the readme
  does not say how to get the index.

## Where Rust wins: compute per row

One `$ZF` call and one write per row, with `w` rounds of integer mixing:

| w (rounds) | ObjectScript, us/row | Rust, us/row | Embedded Python, us/row (no write) |
| ---------- | -------------------- | ------------ | ---------------------------------- |
| 0          | 0.20                 | 1.27         | 0.22                               |
| 50         | 1.39                 | 1.29         |                                    |
| 300        | 8.03                 | 1.56         |                                    |
| 1,000      | 26.8                 | 1.90         | 73.2                               |
| 5,000      | 132.6                | 4.30         |                                    |

Break-even is about 50 simple ObjectScript statements per row (about 1 us). Embedded
Python's call floor is about 0.2 us. A pyo3 module was not built or measured.

## Query time: reading the index

Breadth-first search over the adjacency global (`^FIOS("out", g, s, p, o)`),
300 start nodes, 10,000 edges in graph `g0`, microseconds per query. All four
variants returned the same counts per hop. `Spike.Bench.Query(300,3)`.

| Hops | ObjectScript `$ORDER` | Rust through rzf as shipped | Rust, borrowed-push reads | Rust, in-memory copy |
| ---- | --------------------- | --------------------------- | ------------------------- | -------------------- |
| 1    | 2.9                   | 20.0                        | 2.6                       | 0.2                  |
| 2    | 9.2                   | 65.8                        | 10.1                      | 0.5                  |
| 3    | 15.4                  | 111.1                       | 16.9                      | 0.5                  |

- When the state is in globals, the reads are the same reads, so the speed is
  the same. Rust with borrowed pushes matches ObjectScript (2.6 against 2.9 us,
  16.9 against 15.4 us). Through rzf as shipped it is 7 times slower, for the
  same allocation reason as on the write side.
- The 10 to 30 times faster column keeps a copy of the adjacency in Rust memory
  (a hash map of names and adjacency vectors, built once per process by scanning
  the globals: 4.7 ms for 10,000 edges, so it pays for itself after about 300
  queries). It is no longer state in globals. It needs a version counter in the
  index globals to know when to rebuild, a rebuild or a delta log on every
  write, and one copy per IRIS process. The spike does not implement
  invalidation.
- The graph here is shallow (a few new nodes per hop), so the in-memory lead
  will be larger on traversals that reach more nodes. A denser graph
  (`Query(300,3,1000,4)`) gave the same ordering.
- Not measured: posting-list intersection (document ids are numeric keys, which
  the spike's string-only `$ORDER` pop does not handle), and SQL queries that
  use the index through `%FIND`.

## Design for a Rust functional index

1. Keep index state in globals, so it is transactional, journaled and visible to
   every process. A callout library is loaded per process, so in-memory Rust
   structures are invisible to other processes and to rollback.
2. Rust is for the compute. If the keys per row are few, return them and let
   ObjectScript write them (`tok_keys`): one `$ZF` call, no rzf write path. If a
   row yields many writes, write from Rust through a borrowed-push path.
3. For reads, global-backed Rust equals ObjectScript; a Rust in-memory copy is
   the only way to be much faster, and it trades away the state-in-globals
   guarantee. Do not port bookkeeping indexes (IVG adjacency, label) to Rust. There is no
   compute to win back the 1.5 us a row.
4. Use the builder hooks for batches. `%BuildIndices` calls `SortBeginIndex`,
   `InsertIndex` per row and `SortEndIndex`; a Rust callback could buffer rows in
   `SortBeginIndex`..`SortEndIndex` and compute them across threads. Not tried.

## rzf changes this points to

- A borrowed-push write path (`&str` subscripts and value, no per-push `Box`),
  or an `IrisArgStk` arena reused across calls. It cuts rzf's own write cost by
  about five times and helps every rzf user, not only indexes (ai-core's
  `llm-rzf` included).
- A current-namespace handle for callouts. `NameSpace::try_default()` hard-codes
  `USER` and runs `ZN` before every operation, so an index in another namespace
  would write to USER and leave the process there.

## Run it

Build: a Linux Rust container with `cargo build --release -p rzf_findex_spike`.
Load: copy the `.so` to `/usr/irissys/mgr/user/`, load `cls/Spike`, then
`Spike.Bench`: `Suite(30000,10000,3)`, `EdgeSuite(30000,3)`, `DocSuite(10000,3)`,
`Dml()`, `Ops(200000)`, `Rows(w,50000)`, `Probes(200000)`, `Pack(100000)`,
`Py(w,n)`.

## Update: the exact-size push and Python

- Local branch `argstk-exact-size` (`4481871`, no issue, no MR) copies short text
  into a buffer of its own size. Cherry-picked into this spike it takes rzf as
  shipped from 9.8 to 5.9 us a row on adjacency and from 114 to 76 us a document.
  The borrowed-push path in this spike adds only 24% and 16% on top (4.5 and 64),
  so the exact-size fix is the one to land first.
- A functional index written in embedded Python (`Language = python`,
  `iris.gref`) costs 3.9 us a row on adjacency (ObjectScript 3.2) and 74 us a
  document (ObjectScript 63), and its content matches ObjectScript's exactly. It
  needs no pyo3. The ObjectScript callback is a one-line shim calling the Python
  class method. Python is 2.7 times slower than ObjectScript on pure compute
  (73 against 27 us a row at 1,000 rounds), so pyo3 is for compute-heavy keys: a
  Rust-backed Python module called from the Python callback.

## BM25 compute-heavy case (2026-12-01)

The question was whether the Rust (and pyo3) idea pays on a compute-heavy, GraphRAG-shaped index.
IVG's BM25 text index is the closest real one: `Graph.KG.BM25Index.Insert`
(`iris_src/src/Graph/KG/BM25Index.cls`) lowercases a document,
tokenizes it, drops stopwords, counts terms, then writes `tf`, `df`, `doc`, `len` and `cfg` globals
inside a lock and a transaction. It is called explicitly today, not through `%Library.FunctionalIndex`.
The test copies its logic into `cls/Spike/BM25.cls` (index global `^SpkBM`; IVG's repo is untouched) and adds
Rust variants.

### BM25 verdict

- The pyo3 gate (Rust at least 2 times faster per document at about 500 tokens, on the tokenizer
  branch that runs) is **not met**. At 497 tokens a document the best Rust design is 1.7 times
  faster than IVG's code (1.7 to 1.95 across five runs). At 4,119 tokens a document it is 3.0 times.
- The tokenizing itself is 4 times faster in Rust (173 against 717 us a document at 497
  tokens), but tokenizing is only 54% of an insert. The rest is lock, transaction and about 800
  global operations, which Rust through rzf does not make faster. With the compute free the best
  possible gain at this size is 2.2 times, so 2 times needs Rust to speed up the writes too.
- `%iFind.Utils.Analyze` **does not exist** in the two builds tried (2026.1.6 Build 627 and
  2026.3.0L Build 200; `Spike.BM25Probe.Analyze()` reports it missing and `Methods()` lists what `%iFind.Utils` does have). IVG's `Tokenize`
  wraps the call in `Try`/`Catch`, so on both builds every call throws `<METHOD DOES NOT EXIST>`
  and runs the character loop. The Analyze branch could not be measured.
- A pyo3 module would face the same bookkeeping floor, and its Python caller writes through
  `iris.gref`, which cost 3.9 us a row against 3.2 for ObjectScript on adjacency. It was not
  built; this result gives no case for it. Revisit for documents of several thousand tokens, or
  per-row work beyond tokenizing (entity matching, signatures).

### Method

- IRIS 2026.1.6 Build 627, arm64 Docker container (8 cores) with an enterprise key; rzf `381b832`
  plus the spike patch and `argstk-exact-size` (`ba8eaba`), so every Rust variant already has the
  exact-size push. Rust 1.100 release build. The host was shared and busy (load average 20 to 45
  during the runs), so each cell is the median of 12 to 30 interleaved repetitions, with the
  minimum beside it. Run to run, the 497-token ratios moved by about 15%.
- Text: 144,888 words of prose from IVG's `docs/*.md` (code fences, tables and non-ASCII removed;
  5.7 characters a word), in consecutive windows. "Words" below means whitespace-separated words;
  stopword removal leaves about 0.81 tokens a word. Document sizes: 50, 615 and 5,000 words,
  that is 39, 497 and 4,119 tokens (33, 272 and 1,180 distinct).
- Each document is one `Insert` call (own lock and transaction), into a fresh index, one process.
  Times are microseconds a document.
- Variants: `os-auto` is IVG as written; `os-loop` skips the failed Analyze call;
  `os-loop-b` also does the `vocab_size` update once a document; `os-xlate` tokenizes with
  `$TRANSLATE` and `$LISTFROMSTRING` (ASCII only); `rs-split` has Rust tokenize and count
  (`bm25_prep`) and ObjectScript write; `rs-write` has Rust do both through rzf's `DatabaseOps`
  (`NameSpace::current()`); `rs-zn` is `rs-write` with the as-shipped `NameSpace::try_default()`
  (a `ZN` before every operation); `rs-fast` has Rust do both through borrowed pushes.
  ObjectScript keeps the lock, the transaction and `RemoveDoc` in every variant.
- Correctness first (`Spike.BM25Test.Run()`): all variants leave byte-identical globals to
  `os-loop` after 51 inserts (real text of 3 to 5,000 words, mixed string and numeric document
  ids, canonical-number tokens of 1 to 38 digits, a 125-character token, empty, stopword-only
  and punctuation-only text), after replacing documents (including with empty text), after
  deleting some, and after deleting all (only `cfg` with zero counts is left). The test fails
  when a node is changed (`Spike.BM25Test.Sanity()`).

### Insert, microseconds a document (median, minimum in brackets)

| Variant              | 39 tokens | 497 tokens    | 4,119 tokens  |
| -------------------- | --------- | ------------- | ------------- |
| `os-auto` (IVG)      | 186 (158) | 1,331 (816)   | 8,202 (6,898) |
| `os-loop`            | 178 (140) | 1,410 (827)   | 8,065 (5,730) |
| `os-loop-b`          | 180 (140) | 1,428 (835)   | 7,950 (6,506) |
| `os-xlate`           | 174 (160) | 1,375 (901)   | 7,414 (6,858) |
| `rs-split`           | 126 (114) | 790 (462)     | 2,726 (1,934) |
| `rs-write` (rzf)     | 161 (146) | 1,141 (684)   | 3,942 (2,993) |
| `rs-fast` (borrowed) | 129 (114) | 795 (472)     | 2,970 (1,845) |
| `rs-zn` (as shipped) | 339 (291) | 2,405 (1,499) | 9,945 (6,693) |

Speed-up over `os-auto` (median, then minimum):

| Variant    | 39 tokens  | 497 tokens | 4,119 tokens |
| ---------- | ---------- | ---------- | ------------ |
| `rs-split` | 1.48, 1.39 | 1.68, 1.77 | 3.01, 3.57   |
| `rs-fast`  | 1.44, 1.38 | 1.67, 1.73 | 2.76, 3.74   |
| `rs-write` | 1.16, 1.08 | 1.17, 1.19 | 2.08, 2.31   |
| `rs-zn`    | 0.55, 0.54 | 0.55, 0.54 | 0.82, 1.03   |

Against the tuned ObjectScript tokenizer (`os-xlate`) the 497-token speed-ups are 1.74 (`rs-split`)
and 1.73 (`rs-fast`) at the median.

### Tokenizing alone (no index writes), microseconds a document

| Variant              | 39 tokens | 497 tokens | 4,119 tokens |
| -------------------- | --------- | ---------- | ------------ |
| `os-auto` (IVG)      | 73        | 717        | 6,054        |
| `os-loop`            | 65        | 710        | 6,170        |
| `os-xlate`           | 62        | 664        | 5,357        |
| `rs-split` (callout) | 19        | 173        | 1,021        |

- The `Analyze` attempt that throws costs about 8 us a call (73 against 65 at 39 tokens), 1% at
  500 tokens.
- The `$TRANSLATE` tokenizer is barely faster than IVG's character loop (664 against 710 us).
  `$TRANSLATE` costs about 0.06 us a character with a 91-character "from" set and 0.14 with 219
  (`Spike.BM25Probe.Profile()`), so a kernel-assisted rewrite does not close the gap by itself.
  The rest of ObjectScript's tokenize time is the stopword filter (about 50 us at 497 tokens).
- The Rust callout is 4 times faster at 497 tokens including the `$ZF` call and returning the
  data to ObjectScript, 6 times at 4,119.

### What this says for rzf

- The current-namespace fix matters here as everywhere: `rs-zn` to `rs-write` is 2.1 times at 497
  tokens (2,405 to 1,141 us), the same cause as the adjacency numbers.
- Splitting works best again: Rust computes, ObjectScript writes (`rs-split`). It only matches
  borrowed-push Rust writes at 500 tokens, and beats them at 4,119 (2,726 against 2,970 us at
  the median).
- No result here argues against landing the exact-size push and `NameSpace::current()` first.

### Limits

- The Rust tokenizer is ASCII only, rejects tokens over 125 characters, and has IVG's stopword
  list compiled in. IVG's `?1AN` matching and its editable `^BM25Idx("__stop__")` are not
  reproduced; real multilingual text would need Unicode handling and a stopword load, which
  makes Rust slower.
- A build with a fast `Analyze` would make the ObjectScript baseline kernel code and shrink the
  tokenizing gap. Not found in either build tried.
- Delete and replace stay in ObjectScript (`RemoveDoc`), and the Rust variants were not run with
  several writers contending for the lock.
- Not measured: a pyo3 module, embedded Python for this index, a BM25 `%Library.FunctionalIndex`
  wrapper, queries (`Search`), `SortBeginIndex`/`SortEndIndex` batching.
- Run it: build and load as under "Run it" above, copy the corpus to `/tmp/corpus.txt`, load
  `cls/Spike/BM25*.cls`, then `Spike.BM25Test.Run()` (must print PASS) and
  `Spike.BM25Bench.Run(words, docs, reps)`. Raw output of the runs behind the tables is in
  `../rzf/target/findex-out/bm25-run6.txt` (summary script `summ.py` beside it).
