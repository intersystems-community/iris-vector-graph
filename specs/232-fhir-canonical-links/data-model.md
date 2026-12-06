<!-- markdownlint-disable MD013 -->

# Data model: Canonical and JSON-sourced links

All tables are in `Graph_KG` and are keyed by `graph_id`. DDL is in
`iris_vector_graph/schema.py`, next to the 231 FHIR tables. 4.1.0 is unreleased, so
every change is a DDL edit with no migration.

## Changed: `fhir_graphs`

| Column       | Type            | Notes                                                                    |
| ------------ | --------------- | ------------------------------------------------------------------------ |
| `json_links` | `VARCHAR(8000)` | New. A JSON array of link entries, as resolved at Register (default R5). |

`last_counts` (`VARCHAR(32000)`) gains a `links` object, which maps each entry to its
match count. `Status` reads it live from `fhir_canonical_refs`, not from this cache.

## Changed: `fhir_unresolved`

| Column   | Type                       | Notes                                                                                    |
| -------- | -------------------------- | ---------------------------------------------------------------------------------------- |
| `reason` | `VARCHAR(32)` (was 16)     | Adds `version-not-found`, `ambiguous` and `no-definition`.                               |
| `target` | `VARCHAR(512)` (unchanged) | A canonical row holds `url` or `url\|version`. A reference row holds the key, as in 231. |

Every new `VARCHAR` column in this file is `%EXACT`, following `schema.py`. Canonical
urls are case-sensitive, and the repository's `url` column uses EXACT collation.
`version_Value` may be collated SQLUPPER in the repository, so the sync reads its
value and compares in `fhir_definitions`; it never joins on the repository column.

## New: `fhir_definitions`

This table records what each definitional key declared at its last sync (FR-017).

| Column     | Type                                | Notes                                                                                 |
| ---------- | ----------------------------------- | ------------------------------------------------------------------------------------- |
| `graph_id` | `VARCHAR(256) %EXACT NOT NULL`      |                                                                                       |
| `rsrc_key` | `VARCHAR(256) %EXACT NOT NULL`      | Resource key, for example `Library/abc`. Not `key`: `KEY` is reserved in IRIS SQL.    |
| `url`      | `VARCHAR(220) %EXACT NOT NULL`      | Read from the type's search table, `url` column, which keeps 220 characters.          |
| `version`  | `VARCHAR(220) %EXACT` NULL          | Read from `version_Value` as stored. NULL when the resource declares none.            |

Keys and indexes:

- primary key `(graph_id, rsrc_key)`;
- index `idx_fhir_def_url (graph_id, url)`.

Row lifecycle:

- A row exists only while `rsrc_key` is live and declares a url.
- The row is written in pass 1 of `RunBatch` (R8).
- It is deleted by `DropNode`, by a url removal, by `Rebuild` (for the graph) and by
  erase.

## New: `fhir_canonical_refs`

This table holds every link a source carries that was resolved by the canonical rule,
or that came from a json link (FR-018).

| Column     | Type                            | Notes                                                                                                   |
| ---------- | ------------------------------- | ------------------------------------------------------------------------------------------------------- |
| `graph_id` | `VARCHAR(256) %EXACT NOT NULL`  |                                                                                                         |
| `source`   | `VARCHAR(256) %EXACT NOT NULL`  | Source key.                                                                                             |
| `param`    | `VARCHAR(128) %EXACT NOT NULL`  | Edge predicate: the search param code, the element name, or the extension url's last segment.           |
| `url`      | `VARCHAR(512) %EXACT NOT NULL`  | Canonical url without `\|version`, cut to 220 characters. For `kind='reference'`, the reference string. |
| `version`  | `VARCHAR(220) %EXACT` NULL      | NULL when the value has no version. Cut to 220 characters.                                              |
| `origin`   | `VARCHAR(1024) %EXACT NOT NULL` | `index`, or the json link entry exactly as stored.                                                      |
| `kind`     | `VARCHAR(16) NOT NULL`          | `canonical`, or `reference` (a `valueReference` matched by an `extension:` entry).                      |

Indexes:

- `idx_fhir_cref_source (graph_id, source)`;
- `idx_fhir_cref_url (graph_id, url)`.

Row lifecycle:

- There is one row per distinct `(source, param, url, version, origin)`.
- A source's rows are replaced wholesale in `ResyncKey`.
- They are deleted by `DropNode` for the source, by `Rebuild` and by erase.
- Denylisted `Type.param` values are never written.

## Edges (`rdf_edges`, `^KG`), unchanged shape

| Origin                 | `p`                     | `qualifiers`                            |
| ---------------------- | ----------------------- | --------------------------------------- |
| Reference index column | param code              | `{"searchParam": "<Definition>"}` (231) |
| Canonical index column | param code              | `{"searchParam": "<Definition>"}`       |
| `Type.element` link    | element name            | `{"jsonLink": "<entry>"}`               |
| `extension:<url>` link | last segment of `<url>` | `{"jsonLink": "<entry>"}`               |

There is one edge per distinct `(source, p, target)`. When an index row and a body
link give the same `(p, target)`, there is one edge, and the index qualifier wins.
With the split in place, this happens only when an owner adds a link that shadows a
param.

## State: one canonical reference

```text
            fhir_definitions for url
                    |
      +-------------+-------------+-------------------+
   no rows      version given       no version
      |        /     |     \         /      \
 no-definition 0     1     >1       1       >1
         version-not-found | ambiguous  resolved  ambiguous
                       resolved
```

- **resolved**: an edge `(source, param, target)`, and no `fhir_unresolved` row.
- **Any other outcome**: no edge, and one `fhir_unresolved` row
  `(source, param, target=url[|version], reason)`.
- **Transitions**: transitions happen only in `ResyncKey(source)`. That runs when the
  source changes, or when a definition naming the old or new url changes in the same
  batch.

## Report row (`LinkReport`)

```json
{
  "graph": "fhir:IVGFHIR:X0001",
  "source": null,
  "rows": [
    {
      "source": "PlanDefinition/pd1",
      "param": "library",
      "url": "http://ex.org/Library/L",
      "version": "1.0.0",
      "origin": "PlanDefinition.library",
      "kind": "canonical",
      "status": "Library/l1"
    }
  ],
  "totals": {
    "by_param": { "library": { "resolved": 1 } },
    "by_link": {
      "PlanDefinition.library": 1,
      "extension:http://hl7.org/fhir/StructureDefinition/cqf-library": 0
    }
  }
}
```

`status` is a target key when the reference resolved, and a reason otherwise. For a
`kind='reference'` row, the reason is one of `external`, `missing` or `deleted`.
`by_link` lists every configured entry, including the ones that matched nothing.
