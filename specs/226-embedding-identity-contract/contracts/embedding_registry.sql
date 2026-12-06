-- Contract: Graph_KG.embedding_registry
-- Spec 226 (embedding identity and width contract) · ADR-0006
--
-- Created by initialize_schema alongside the other Graph_KG tables. DdlAllowed, so this
-- DDL — not the .cls file — is the authoritative shape once it has run.
--
-- IRIS constraints observed here (see CLAUDE.md "ObjectScript Rules" and
-- docs/.../IRIS-CHEATSHEET.md):
--   * no `text` columns — VARCHAR(N) throughout
--   * no trailing semicolon when sent through the Python DB-API; the statements below are
--     written with semicolons for readability and stripped by the caller
--   * VARCHAR key columns only; no ORDER BY with SELECT TOP in any query against this table

CREATE TABLE Graph_KG.embedding_registry (
    table_name      VARCHAR(128)  NOT NULL,
    graph_id        VARCHAR(256)  NOT NULL DEFAULT '',
    -- mechanism and model_key are NULL together and only for an ADOPTED row, where the
    -- width is known from the dictionary and the model is explicitly unknown (FR-007).
    -- mechanism closed set: 'iris-embedding-config', 'sentence-transformers', 'external'.
    mechanism       VARCHAR(32),
    model_key       VARCHAR(256),
    declared_config VARCHAR(512),
    dimension       INTEGER,
    dtype           VARCHAR(16)   NOT NULL DEFAULT 'DOUBLE',
    set_at          TIMESTAMP     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    set_by          VARCHAR(128),
    CONSTRAINT pk_embedding_registry PRIMARY KEY (table_name, graph_id)
);

-- Read path. One row, primary-key lookup, on every embedding write.
--   :1 = table_name (unqualified, e.g. 'kg_NodeEmbeddings')
--   :2 = graph_id   (always '' in 3.2.0)
SELECT mechanism, model_key, declared_config, dimension, dtype, set_at, set_by
  FROM Graph_KG.embedding_registry
 WHERE table_name = ? AND graph_id = ?;

-- Claim path. Atomic first-writer claim: succeeds only when no row exists.
-- A concurrent second writer's INSERT fails on the primary key, which is the intended
-- outcome — it then re-reads and compares, and refuses if the identity differs.
INSERT INTO Graph_KG.embedding_registry
    (table_name, graph_id, mechanism, model_key, declared_config, dimension, dtype, set_by)
VALUES (?, ?, ?, ?, ?, ?, ?, ?);

-- Adoption path. Same INSERT with mechanism = NULL, model_key = NULL, set_by = 'adopted',
-- and dimension taken from the live column declaration via
-- GraphSchema.get_embedding_dimension. Runs inside initialize_schema for any embedding
-- table that already holds rows and has no registry entry. Never overwrites an existing
-- row.

-- Claim-over-adoption path (FR-008). A first writer fills in the unknown model on an
-- adopted row. The WHERE clause makes the claim atomic: exactly one of two concurrent
-- writers updates a row, and the loser's rowcount of 0 sends it back to re-read and
-- compare, at which point a differing model is refused.
UPDATE Graph_KG.embedding_registry
   SET mechanism = ?, model_key = ?, declared_config = ?,
       set_at = CURRENT_TIMESTAMP, set_by = 'claimed'
 WHERE table_name = ? AND graph_id = ?
   AND model_key IS NULL
   AND (dimension IS NULL OR dimension = ?);

-- Operator override. Deliberately not reachable from a write path: changing a recorded
-- identity invalidates every vector already stored in the table.
UPDATE Graph_KG.embedding_registry
   SET mechanism = ?, model_key = ?, declared_config = ?, dimension = ?, dtype = ?,
       set_at = CURRENT_TIMESTAMP, set_by = ?
 WHERE table_name = ? AND graph_id = ?;
