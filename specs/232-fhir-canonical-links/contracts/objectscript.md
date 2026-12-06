<!-- markdownlint-disable MD013 -->

# Contract: `Graph.KG.FHIRGraph` (ObjectScript)

Every public classmethod returns a JSON string. On failure it returns
`{"status":"error","error":"..."}`. It never throws across the TCP bridge (231
convention).

## Changed

### `Register(pEndpoint = "", pDenylistJson = "[]", pIntervalS = 60, pJsonLinksJson = "")`

- `pJsonLinksJson = ""` means the default list (research R5). Any other value must be
  a JSON array of strings. `"[]"` means no body links.
- When an entry is invalid, `Register` replies
  `{"status":"error","error":"json link '<entry>' is not 'Type.element' or 'extension:<url>'"}`
  and changes nothing.
- When two entries give the same predicate, it replies
  `{"status":"error","error":"json links '<a>' and '<b>' both give predicate '<p>'"}`.
- The reply adds `"json_links": [...]`, the resolved list as stored.
- When the graph already existed and its stored list differs from the new one, the
  reply adds `"rebuilt": true` and `"rebuild": <Rebuild reply>`. If the rebuild
  replies `busy` or `error`, `Register` still stores the new list, replies with
  `"rebuilt": false` and `"rebuild": <reply>`, and records
  `last_error = "json_links changed; rebuild pending"`. The next successful `Rebuild`
  clears that error.

### `Status(pGraph)`

- `unresolved` adds `version-not-found`, `ambiguous` and `no-definition`, each
  defaulting to 0.
- The reply adds `"json_links": {"<entry>": <count>, ...}`, with every configured entry
  present, including those at 0 (FR-016).
- The reply adds `"canonical": <count of fhir_canonical_refs rows with kind='canonical'>`.

### `Rebuild(pGraph)`

- Before pass 1, deletes `fhir_definitions` and `fhir_canonical_refs` rows for
  `pGraph`, then runs the two passes (R8).
- `counts` keeps its per-`Type.param` edge counts, which now include canonical params
  and body predicates.

### `SyncOnce(pGraph)`

The reply shape is unchanged. Each batch runs the two passes in its one transaction.
The `beforecommit` fault rolls back definitions and refs along with the rest of the
batch.

## New

### `LinkReport(pGraph, pSource = "")`

The reply is described in `data-model.md` under "Report row". `pSource = ""` means
every source. The call is read-only and takes no lock. It fails with
`graph '<g>' is not registered` if the graph has no registry row.

### Pure rule methods

These methods run no SQL and change no state. They are public, so tests can reach them
over TCP.

| Method                                                             | Returns                                                                                                                                                |
| ------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `ParseJsonLinks(pJson) As %String`                                 | `{"status":"ok","links":[...]}`, or the error reply above                                                                                              |
| `Resolve(pUrl, pVersion, pCandJson) As %String`                    | `{"outcome":"resolved"\|"version-not-found"\|"ambiguous"\|"no-definition","target":"<key or empty>"}`; `pCandJson` is `{"<key>":"<version or null>"}`  |
| `SplitCanonical(pValue) As %String`                                | `{"url":..., "version":...\|null}`, split on the first `\|` (as `IndexCanonical`), each part cut to 220 characters; `""` for a value starting with `#` |
| `SplitKeep(pIndexUrlsJson, pLibraryJson, pRelatedJson) As %String` | `{"keep":[...]}`: the index urls that stay `depends-on` edges (R4)                                                                                     |
| `ExtractLinks(pResourceJson, pLinksJson) As %String`               | `{"links":[{"entry","param","value","kind"}...]}`, applying R6 to one resource                                                                         |

`Resolve` takes candidates as JSON only for this wrapper. The sync path calls the
same private implementation with a local array.

## Eraser

`Graph.KG.Eraser.EraseFHIRGraphRows(pName, pAll)` also deletes `fhir_definitions` and
`fhir_canonical_refs`. Like the 231 tables, it tolerates SQLCODE -30.
