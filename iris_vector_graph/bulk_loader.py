"""
High-performance bulk loader for IVG graphs.

Bypasses per-row overhead (functional index, FK checks, subquery dedup)
to achieve 5,000-60,000 rows/s depending on configuration.

Architecture:
  1. Phase 1 — Nodes:   INSERT %NOINDEX %NOCHECK into nodes table
  2. Phase 2 — Labels:  INSERT %NOINDEX %NOCHECK into rdf_labels
  3. Phase 3 — Props:   INSERT %NOINDEX %NOCHECK into rdf_props
  4. Phase 4 — Edges:   INSERT %NOINDEX %NOCHECK into rdf_edges
  5. Phase 5 — Rebuild: %BuildIndices on all tables
  6. Phase 6 — Globals: BuildKG() + BuildNKG() for ^KG/^NKG traversal globals

Usage:
    from iris_vector_graph.bulk_loader import BulkLoader
    loader = BulkLoader(conn)
    stats = loader.load_networkx(G, label_attr="namespace")
    print(stats)

For standalone use:
    python -m iris_vector_graph.bulk_loader /tmp/graph.pkl
"""

import json
import logging
import time
from typing import Any, Dict, List, Optional, Tuple

from iris_vector_graph._batch_check import BatchShortfall, check_rowcount
from iris_vector_graph._widths import KEY_WIDTH, LABEL_WIDTH, NODE_ID_WIDTH, PREDICATE_WIDTH, VALUE_WIDTH, check_width
from iris_vector_graph._write_txn import refuse_in_caller_transaction
from iris_vector_graph.exceptions import BulkLoadError
from iris_vector_graph.prop_values import prop_value
from iris_vector_graph.schema import _call_classmethod
from iris_vector_graph.schema_name import schema_package
from iris_vector_graph.typed_kinds import rel_write
from iris_vector_graph.typed_writes import node_mark
from iris_vector_graph.utils import execute_decoded, is_list_error

logger = logging.getLogger(__name__)

DEFAULT_BATCH_SIZE = 5000
SCHEMA = "Graph_KG"


def _check_rows(kind: str, rows: list, width: int, shape: str) -> None:
    """ValueError naming the first row of ``rows`` that is not a ``width``-tuple (R213: a dict unpacked into its keys,
    so a 4-key edge dict wrote an edge from "source_id" to "target_id")."""
    for i, r in enumerate(rows):
        if not isinstance(r, (tuple, list)) or len(r) != width:
            what = f"{len(r)} items" if isinstance(r, (tuple, list)) else f"a {type(r).__name__}"
            raise ValueError(f"BulkLoader.{kind}: row {i} is {what}, not a {width}-tuple {shape}")


def _edge_qualifiers(i: int, quals: Optional[Dict]) -> Tuple[Optional[str], Dict[str, str]]:
    """``(stored JSON or None, {leaf: marker letter})`` of edge ``i``'s qualifiers, as every relationship writer stores
    them (spec 266, ``typed_kinds.rel_write``). ValueError, before anything is written, for a NaN or an infinity
    inside a list or map, which JSON cannot spell (``json.dumps`` wrote the invalid ``NaN``, and every read of the row
    failed)."""
    leaves, marks = rel_write(quals or {})
    if not leaves:
        return None, {}
    try:
        return json.dumps(leaves, allow_nan=False), marks
    except ValueError:
        raise ValueError(
            f"BulkLoader.load_edges: edge {i} has a qualifier holding NaN or an infinity inside a list or map, which "
            "JSON cannot store. Nothing was written"
        ) from None


class BulkLoader:
    """High-performance bulk graph loader for IVG."""

    def __init__(
        self,
        conn,
        schema: str = SCHEMA,
        batch_size: int = DEFAULT_BATCH_SIZE,
        graph: Optional[str] = None,
    ):
        """One loader loads one graph.

        `graph` is a property of the loader rather than of each call: a dedupe scan
        and the inserts it guards have to agree about which graph they are in, and a
        per-call parameter is an invitation for them not to. `None` and `''` both mean
        the default graph, as everywhere else in IVG, and the default graph is written
        explicitly — never left to the column default, which on a database upgraded
        rather than created is still a nullable column with no default at all
        (spec 230, FR-003).
        """
        self.conn = conn
        self.schema = schema
        self.batch_size = batch_size
        self.graph = graph or ""
        self._stats: Dict[str, Any] = {}
        self._skipped = 0
        #: True when this loader's user may write %NOTRIGGER; None until asked (`_may_skip_triggers`)
        self._notrigger: Optional[bool] = None

    def _table(self, name: str) -> str:
        return f"{self.schema}.{name}"

    def _may_skip_triggers(self, cursor) -> bool:
        """Whether the edge insert may carry ``%NOTRIGGER`` (4.9.0 item 11), asked once per loader.

        ``rdf_edges``' row trigger ``ekey_outside_multigraph`` refuses an ekey other than 0 outside multigraph mode.
        This loader's rows name no ekey and land at 0, so the trigger refuses none of them, and it costs about a tenth
        of the ``%NOINDEX %NOCHECK`` insert (~1 us of ~10 us a row). ``%NOTRIGGER`` needs the %NOTRIGGER admin
        privilege, which a user granted %NOINDEX and %NOCHECK need not hold: the question is an INSERT that writes no
        row, refused with SQLCODE -99 without the privilege, and the loader then inserts with the trigger firing.
        """
        if self._notrigger is None:
            t = self._table("rdf_edges")
            try:
                cursor.execute(
                    f"INSERT %NOINDEX %NOCHECK %NOTRIGGER INTO {t} (graph_id, s, p, o_id) "
                    f"SELECT graph_id, s, p, o_id FROM {t} WHERE 1 = 0"
                )
                self._notrigger = True
            except Exception as e:
                text = str(e)
                if "-99" not in text:
                    raise
                logger.info(
                    "BulkLoader: this user may not write %%NOTRIGGER (%s); edges are inserted %%NOINDEX %%NOCHECK "
                    "with rdf_edges' row trigger firing, about a tenth slower", text.splitlines()[0][:200],
                )
                self._notrigger = False
        return self._notrigger

    #: Keys per Kill_Stale_Markers / Set_Markers call (each a JSON array well under IRIS's longest string).
    MARKER_KILL_CHUNK = 2000

    def _marker_proc(self, cursor, proc: str, store: str, rows: List[List]) -> int:
        """Call the IVG Schema's procedure ``proc`` (Kill_Stale_Markers or Set_Markers, Graph.KG.SqlProcs) on the
        load's cursor, one call per MARKER_KILL_CHUNK rows, answering the sum of its answers.

        SQL, not the Native API: a loader that holds SQL privileges only (SELECT and INSERT on the tables) loads as it
        did on 4.8.0, and each procedure checks the caller's write privilege on the table its markers describe
        before it touches a marker. A refusal raises and fails the load; no marker step is skipped."""
        n = 0
        for i in range(0, len(rows), self.MARKER_KILL_CHUNK):
            cursor.execute(f"SELECT {self.schema}.{proc}(?, ?, ?)",
                           [store, self.graph, json.dumps(rows[i : i + self.MARKER_KILL_CHUNK])])
            row = cursor.fetchone()
            n += int((row[0] if row else 0) or 0)
        return n

    def _kill_stale_markers(self, cursor, store: str, keys: List[List]) -> int:
        """Kill spec 266's type markers at the natural keys this load is about to insert, answering how many there
        were. Called before the INSERT: the procedure kills a marker only where its row is absent, and records the
        table's row-id floor, above which ``_set_markers`` needs only INSERT.

        An INSERT runs no trigger (and ``%NOTRIGGER`` no trigger at all), so a marker that outlived its row (a
        ``TRUNCATE``, a ``%NOTRIGGER`` delete) would otherwise type the value loaded at its key, which this loader
        writes untyped (data-model.md, "Lifecycle"). ``store`` is ``props`` (keys ``[s, key]``) or ``edges`` (keys
        ``[s, p, o_id, ekey]``)."""
        killed = self._marker_proc(cursor, "Kill_Stale_Markers", store, keys)
        if killed:
            logger.info("BulkLoader: %d type marker(s) at keys this load inserted were stale and are removed", killed)
        return killed

    def _set_markers(self, cursor, marks: List[List]) -> int:
        """Set spec 266's type markers ``[s, key, letter]`` of the node values this load inserted, after the stale
        ones are killed, in a namespace that stores typed values (``^IVG.Typed("on")``; the procedure answers 0
        elsewhere); answers how many were set."""
        try:
            return self._marker_proc(cursor, "Set_Markers", "props", marks)
        finally:
            self._drop_floor(cursor, "props")

    def _drop_floor(self, cursor, store: str) -> None:
        """``Set_Markers(store, graph, '')``: the procedure drops the row-id floor the load's kill recorded, so a later
        call on this connection needs UPDATE for every key."""
        cursor.execute(f"SELECT {self.schema}.Set_Markers(?, ?, ?)", [store, self.graph, ""])
        cursor.fetchone()

    def _set_edge_markers(self, cursor, marked: List[Tuple[str, str, str, Dict[str, str]]]) -> None:
        """Set spec 266's row marker of each inserted edge ``(s, p, o, {leaf: letter})`` at ekey 0, after the load's
        INSERT: an ambiguous string or a NaN leaf (``typed_kinds.rel_write``). A ``%NOTRIGGER`` insert loses nothing,
        as a new row has no marker (research.md R4, "Coexistence")."""
        try:
            self._marker_proc(cursor, "Set_Markers", "edges", [[s, p, o, 0, marks] for s, p, o, marks in marked])
        finally:
            self._drop_floor(cursor, "edges")

    def _executemany_batched(
        self,
        cursor,
        sql: str,
        params: List[List],
        label: str = "",
        commit_per_batch: bool = True,
    ) -> int:
        """Execute INSERT in batches with progress logging.

        Returns the number of rows inserted. A rejected row is either a duplicate,
        which is skipped and counted in `self._skipped` because re-loading the same
        data has to stay idempotent, or a real failure, which raises `BulkLoadError`.
        The old code counted both into a local `errors` variable and logged the second
        kind at ERROR level, so a wholesale `SQLCODE -121` came back as a stats dict
        saying zero rows and no exception — indistinguishable from an empty load.
        """
        total = len(params)
        inserted = 0
        skipped = 0
        t0 = time.time()

        def _is_duplicate(err: str) -> bool:
            return "-119" in err or "unique" in err.lower()

        for batch_start in range(0, total, self.batch_size):
            batch = params[batch_start : batch_start + self.batch_size]
            try:
                cursor.executemany(sql, batch)
                # 4.7.0 row 14: the driver skips a refused row of several without raising; a short count sends the
                # batch down the row path below, which tells a duplicate from a refusal row by row
                check_rowcount(cursor, batch, label or "batch", self.conn)
                if commit_per_batch:
                    self.conn.commit()
                inserted += len(batch)
            except Exception as e:
                if commit_per_batch:
                    self._rollback()
                err_str = str(e)
                # `<LIST ERROR>` hides the SQLCODE (`execute_decoded`); the row path
                # below recovers it and decides duplicate or failure row by row.
                if not _is_duplicate(err_str) and not is_list_error(e) and not isinstance(e, BatchShortfall):
                    logger.error(f"{label} batch at {batch_start} failed: {e}")
                    raise BulkLoadError(label or "Batch", inserted, len(batch), err_str)
                for row in batch:
                    try:
                        execute_decoded(cursor, sql, row)
                        if commit_per_batch:
                            self.conn.commit()
                        inserted += 1
                    except Exception as row_err:
                        if commit_per_batch:
                            self._rollback()
                        row_str = str(row_err)
                        # One duplicate in the batch used to put every remaining row
                        # on this path, where each error was counted and dropped —
                        # a `-121` among them looked exactly like a re-load.
                        if not _is_duplicate(row_str):
                            logger.error(f"{label} row at {batch_start} failed: {row_err}")
                            raise BulkLoadError(label or "Batch", inserted, 1, row_str)
                        skipped += 1

            elapsed = time.time() - t0
            if inserted > 0 and (inserted % (self.batch_size * 4) == 0 or batch_start + self.batch_size >= total):
                rate = inserted / elapsed if elapsed > 0 else 0
                logger.info(
                    f"{label}: {inserted:,}/{total:,} ({rate:,.0f} rows/s, "
                    f"{skipped} duplicates skipped, {elapsed:.1f}s)"
                )

        self._skipped = skipped
        return inserted

    def _refuse_in_caller_transaction(self, operation: str) -> None:
        """4.7.0: the loader commits per batch (and rolls back with ``conn.rollback()``), writes ``%NOINDEX``
        ``%NOCHECK`` and rebuilds indices and ``^KG`` after, none of which can be part of the caller's transaction;
        each public method refuses one (``$TLEVEL`` above 0) before doing anything. It committed the caller's work."""
        refuse_in_caller_transaction(
            self.conn, operation,
            "the bulk loader commits per batch, loads %NOINDEX %NOCHECK and rebuilds the indices and ^KG after",
        )

    def _rollback(self) -> None:
        try:
            self.conn.rollback()
        except Exception:
            pass

    def _graph_predicate(self) -> str:
        """`COALESCE` on the stored side, on both scans (spec 230, FR-005).

        A row this loader wrote itself spells the default graph `''`; a row written by
        an older version of this loader, or by any SQL writer that never knew about
        `graph_id`, spells it NULL. They are the same graph, and a dedupe scan that
        sees only one of the two spellings writes a second copy of everything it
        cannot see — with `%NOCHECK`, without complaint.
        """
        return "%NOINDEX COALESCE(graph_id, '') = ?"

    def _known_nodes_sql(self) -> Tuple[str, List]:
        """Node IDs this loader can see, `%NOINDEX` rows included, in its own graph.

        A `%NOINDEX` insert leaves the row in the table and out of the index, and an
        ordinary equality read goes through the index: measured on the enterprise
        container, `WHERE node_id = 'x'` returns 0 rows for a node inserted that way
        and `WHERE %NOINDEX node_id = 'x'` returns 1. Without the hint every
        existence check here believes the previous bulk load never happened, and
        `%NOCHECK` means the second copy lands without complaint.

        Returns the statement and its parameters together, so a caller cannot run the
        scan and forget the graph it was scoped to.
        """
        return (
            f"SELECT node_id FROM {self._table('nodes')} "
            f"WHERE {self._graph_predicate()}",
            [self.graph],
        )

    def _register_endpoints(self, cursor, endpoints) -> int:
        """Make sure every edge endpoint exists as a node before the edges land.

        4.0.0's `rdf_edges` carries `fk_edges_source` and `fk_edges_dest` onto
        `nodes (graph_id, node_id)`. `create_edge` registers both endpoints; this
        loader did not, and its default `INSERT %NOINDEX %NOCHECK` skips the check,
        so a bulk load could write edges no reader can join — with `%NOCHECK` off the
        same load was rejected wholesale with `SQLCODE -121`.

        The insert is deliberately not `%NOINDEX`: an endpoint that is invisible to
        the index is an endpoint the foreign key cannot find.

        The endpoint lands in the loader's graph, because that is the graph the edge
        referencing it lands in and the foreign key names `(graph_id, node_id)`.
        """
        sql, params = self._known_nodes_sql()
        cursor.execute(sql, params)
        known = set(r[0] for r in cursor.fetchall())
        missing = sorted(e for e in endpoints if e not in known)
        if not missing:
            return 0
        logger.info(f"Registering {len(missing):,} edge endpoints not yet in nodes...")
        return self._executemany_batched(
            cursor,
            f"INSERT INTO {self._table('nodes')} (graph_id, node_id) VALUES (?, ?)",
            [[self.graph, nid] for nid in missing],
            "Edge endpoints",
        )

    def _rebuild_indices(self, cursor, class_name: str) -> bool:
        """Rebuild all indices for a class using %BuildIndices.

        `cursor` is unused and kept for callers that already hold one; the call
        goes through the native bridge because there is no SQL form of it. The
        previous `SELECT %SYSTEM_SQL.BuildIndices(...)` is not a function IRIS
        has — it answers SQLCODE -359 — so phase 5 never ran and every
        `%NOINDEX` row stayed invisible to SQL while `BuildKG`'s unpredicated
        cursor still read it into `^KG`.
        """
        try:
            status = _call_classmethod(self.conn, class_name, "%BuildIndices")
        except Exception as e:
            logger.warning(f"%BuildIndices failed for {class_name}: {e}")
            return False
        if not status:
            logger.warning(
                f"%BuildIndices returned a failure status for {class_name}: {status!r}"
            )
            return False
        return True

    def load_nodes(
        self,
        nodes: List[Tuple[str, Dict[str, Any]]],
        label_attr: str = "namespace",
        skip_existing: bool = True,
        use_noindex: bool = True,
    ) -> Dict[str, int]:
        """
        Load nodes with labels and properties.

        Args:
            nodes: List of (node_id, attrs_dict) tuples; any other row raises ``ValueError``
                before anything is written
            label_attr: Attribute name to extract as label (default: "namespace")
            skip_existing: If True, skip nodes that already exist: a property such a node has keeps its value
            use_noindex: If True, use %NOINDEX %NOCHECK for faster loading

        Returns:
            Dict with counts: nodes, labels, props, errors, elapsed_s
        """
        self._refuse_in_caller_transaction("BulkLoader.load_nodes()")
        _check_rows("load_nodes", nodes, 2, "(node_id, attrs_dict)")
        # 4.7.0 row 14: a refused row of a batch was skipped without an error (iris_vector_graph/_widths.py)
        for i, (nid, attrs) in enumerate(nodes):
            if nid in (None, ""):  # %NOCHECK skips the NOT NULL check (see load_edges)
                raise ValueError(f"BulkLoader.load_nodes: node {i} has no id. Nothing was written")
            check_width("BulkLoader.load_nodes", "id", nid, NODE_ID_WIDTH, f"node {i} ")
            val = attrs.get(label_attr) if label_attr else None
            for lbl in ([val] if isinstance(val, str) else val or []):
                check_width("BulkLoader.load_nodes", "label", lbl, LABEL_WIDTH, f"node {i} ")
            for key, v in attrs.items():
                if key not in (label_attr, "namespace"):
                    check_width("BulkLoader.load_nodes", "property key", key, KEY_WIDTH, f"node {i} ")
                    if v is not None:
                        # 4.7.0 row 3d: stored whole up to the column's width; it was cut to 60000 without a word
                        check_width("BulkLoader.load_nodes", f"property {key!r} value", prop_value(v), VALUE_WIDTH,
                                    f"node {i} ")
        cursor = self.conn.cursor()
        t0 = time.time()
        hint = " %NOINDEX %NOCHECK" if use_noindex else ""
        n_nodes = 0
        n_labels = 0
        n_props = 0
        _failed = False
        try:
            logger.info(f"Phase 1: Loading {len(nodes):,} nodes (noindex={use_noindex})...")
            if skip_existing:
                known_sql, known_params = self._known_nodes_sql()
                cursor.execute(known_sql, known_params)
                existing = set(r[0] for r in cursor.fetchall())
                new_nodes = [(nid, attrs) for nid, attrs in nodes if nid not in existing]
                logger.info(f"  {len(existing):,} existing, {len(new_nodes):,} new")
            else:
                new_nodes = nodes
                existing = set()

            node_params = [[self.graph, nid] for nid, _ in new_nodes]
            node_sql = (
                f"INSERT{hint} INTO {self._table('nodes')} (graph_id, node_id) VALUES (?, ?)"
            )
            n_nodes = self._executemany_batched(cursor, node_sql, node_params, "Nodes")

            nodes_to_process = new_nodes if skip_existing else nodes

            label_params = []
            for nid, attrs in nodes_to_process:
                labels = []
                if label_attr and label_attr in attrs:
                    val = attrs[label_attr]
                    labels = [val] if isinstance(val, str) else list(val)
                for lbl in labels:
                    if lbl and isinstance(lbl, str):
                        label_params.append([self.graph, nid, lbl[:128]])

            if label_params:
                logger.info(f"Phase 2: Loading {len(label_params):,} labels (noindex={use_noindex})...")
                label_sql = (
                    f"INSERT{hint} INTO {self._table('rdf_labels')} "
                    "(graph_id, s, label) VALUES (?, ?, ?)"
                )
                n_labels = self._executemany_batched(cursor, label_sql, label_params, "Labels")
            else:
                logger.info(f"Phase 2: No new labels to load")

            prop_params = []
            marks = []  # spec 266: [s, key, letter] of each value that carries a marker (typed_writes.node_mark)
            for nid, attrs in nodes_to_process:
                props = {"id": nid}
                for k, v in attrs.items():
                    if k in (label_attr, "namespace") or v is None:
                        continue
                    # 4.6.4: as create_node binds it, a number as the number (it was str(), read back as text)
                    props[k] = prop_value(v)  # whole: a value wider than rdf_props.val was refused above
                    if mark := node_mark(v):
                        marks.append([nid, k, mark])
                if attrs.get("id") is None and (mark := node_mark(nid)):  # the id row holds the node id
                    marks.append([nid, "id", mark])
                for k, v in props.items():
                    prop_params.append([self.graph, nid, k, v])

            if prop_params:
                logger.info(f"Phase 3: Loading {len(prop_params):,} properties (noindex={use_noindex})...")
                prop_sql = (
                    f"INSERT{hint} INTO {self._table('rdf_props')} "
                    "(graph_id, s, \"key\", val) VALUES (?, ?, ?, ?)"
                )
                self._kill_stale_markers(cursor, "props", [[nid, k] for _, nid, k, _ in prop_params])
                n_props = self._executemany_batched(cursor, prop_sql, prop_params, "Props")
                self._set_markers(cursor, marks)
            else:
                logger.info(f"Phase 3: No new properties to load")
        except Exception:
            _failed = True
            raise
        finally:
            if _failed:
                try:
                    self.conn.rollback()
                except Exception:
                    pass
            try:
                cursor.close()
            except Exception:
                pass

        elapsed = time.time() - t0
        stats = {
            "nodes": n_nodes,
            "labels": n_labels,
            "props": n_props,
            "elapsed_s": round(elapsed, 1),
        }
        logger.info(f"Node loading complete: {stats}")
        return stats

    def load_edges(
        self,
        edges: List[Tuple[str, str, str, Optional[Dict]]],
        use_noindex: bool = True,
        skip_existing: bool = True,
    ) -> Dict[str, int]:
        """
        Load edges in bulk.

        Args:
            edges: List of (source_id, predicate, target_id, qualifiers_dict) tuples.
                   qualifiers can be None. Any other row raises ``ValueError`` before
                   anything is written.
            use_noindex: If True, use %NOINDEX %NOCHECK (faster but needs index rebuild).
                         Default True — 450x faster than plain INSERT at scale.
                         Call rebuild_all_indices() after loading.
            skip_existing: Kept for compatibility; it no longer changes what is written (4.9.0). An edge
                         whose (source, predicate, target) the loader's graph already holds is skipped on
                         every path, and so is a repeat of one earlier in the same call: outside multigraph
                         mode a triple has one row, and the ``%NOCHECK`` insert would otherwise write a second
                         one the unique key cannot tell from the first. The held triples are read once per
                         call from the table's data (rows of an earlier ``%NOINDEX`` load included), which
                         costs about a quarter more on a 100,000-edge load into a graph of 200,000.

        Returns:
            Dict with counts: ``edges`` (rows written), ``skipped`` (edges not written: held by the graph,
            repeated in the call, or refused by the unique key), ``endpoints_registered``, ``elapsed_s``,
            ``noindex``.
        """
        self._refuse_in_caller_transaction("BulkLoader.load_edges()")
        _check_rows("load_edges", edges, 4, "(source_id, predicate, target_id, qualifiers_dict)")
        typed = [_edge_qualifiers(i, q) for i, (_s, _p, _o, q) in enumerate(edges)]
        for i, (src, pred, tgt, _quals) in enumerate(edges):  # 4.7.0 row 14, as load_nodes
            if src in (None, "") or pred in (None, "") or tgt in (None, ""):
                # %NOCHECK skips the NOT NULL check: a NULL predicate was written, and every DELETE of rdf_edges in
                # the namespace then failed (SQLCODE -415, <SUBSCRIPT> in the row's index entry)
                raise ValueError(
                    f"BulkLoader.load_edges: edge {i} {(src, pred, tgt)!r} has no source, predicate or target. "
                    "Nothing was written"
                )
            check_width("BulkLoader.load_edges", "predicate", pred, PREDICATE_WIDTH, f"edge {i} ")
            for end in (src, tgt):
                check_width("BulkLoader.load_edges", "node id", end, NODE_ID_WIDTH, f"edge {i} ")
        cursor = self.conn.cursor()
        t0 = time.time()
        n_edges = n_skipped = 0
        n_endpoints = 0
        _failed = False
        try:
            # Deduplicate in-memory first (MultiDiGraph can have duplicates); each edge carries its stored JSON and
            # its row marker's overrides (spec 266)
            seen = set()
            deduped = []
            for (src, pred, tgt, _quals), stored in zip(edges, typed):
                key = (src, pred, tgt)
                if key not in seen:
                    seen.add(key)
                    deduped.append((src, pred, tgt, stored))
            if len(deduped) < len(edges):
                logger.info(f"Deduped {len(edges):,} -> {len(deduped):,} edges ({len(edges)-len(deduped):,} duplicates)")

            # 4.9.0 item 11: on every path, skip_existing or not. With %NOCHECK a held triple got a second row at
            # ekey 0, and on a tuned table the reads through the unique key reached one of the two.
            cursor.execute(
                f"SELECT s, p, o_id FROM {self._table('rdf_edges')} "
                f"WHERE {self._graph_predicate()}",
                [self.graph],
            )
            existing_edges = set((r[0], r[1], r[2]) for r in cursor.fetchall())
            new_edges = [(s, p, t, q) for s, p, t, q in deduped if (s, p, t) not in existing_edges]
            logger.info(f"  {len(existing_edges):,} existing edges, {len(new_edges):,} new")
            deduped = new_edges

            logger.info(f"Loading {len(deduped):,} edges (noindex={use_noindex})...")

            endpoints = set()
            for src, _pred, tgt, _quals in deduped:
                endpoints.add(src)
                endpoints.add(tgt)
            if endpoints:
                n_endpoints = self._register_endpoints(cursor, endpoints)

            edge_params = [[self.graph, src, pred, tgt, qual_json] for src, pred, tgt, (qual_json, _m) in deduped]

            edge_hint = " %NOINDEX %NOCHECK" if use_noindex else ""
            # 4.9.0 item 11: these rows land at ekey 0, which rdf_edges' row trigger never refuses
            if use_noindex and self._may_skip_triggers(cursor):
                edge_hint += " %NOTRIGGER"
            sql = (
                f"INSERT{edge_hint} INTO {self._table('rdf_edges')} "
                "(graph_id, s, p, o_id, qualifiers) VALUES (?, ?, ?, ?, ?)"
            )

            self._kill_stale_markers(cursor, "edges", [[src, pred, tgt, 0] for _, src, pred, tgt, _ in edge_params])
            n_edges = self._executemany_batched(cursor, sql, edge_params, "Edges")
            self._set_edge_markers(cursor, [(src, pred, tgt, marks) for src, pred, tgt, (_q, marks) in deduped if marks])
            n_skipped = (len(edges) - len(deduped)) + self._skipped
            self._skipped = n_skipped
        except Exception:
            _failed = True
            raise
        finally:
            if _failed:
                self._rollback()
            try:
                cursor.close()
            except Exception:
                pass

        elapsed = time.time() - t0
        stats = {
            "edges": n_edges,
            "skipped": n_skipped,
            "endpoints_registered": n_endpoints,
            "elapsed_s": round(elapsed, 1),
            "noindex": use_noindex,
        }
        logger.info(f"Edge loading complete: {stats}")
        return stats

    def rebuild_all_indices(self) -> Dict[str, bool]:
        """
        Rebuild all SQL indexes after %NOINDEX loading.

        Must be called after load_edges(use_noindex=True).
        Also rebuilds bitmap extent indexes for correct COUNT(*).
        """
        self._refuse_in_caller_transaction("BulkLoader.rebuild_all_indices()")
        results = {}
        cursor = self.conn.cursor()
        try:
            package = schema_package(self.schema)  # `Graph_KG` -> `Graph.KG`, `RAG` -> `RAG`: the classes follow the schema
            for cls in [f"{package}.rdfedges", f"{package}.rdflabels", f"{package}.rdfprops", f"{package}.nodes"]:
                t0 = time.time()
                ok = self._rebuild_indices(cursor, cls)
                dt = time.time() - t0
                results[cls] = ok
                if ok:
                    logger.info(f"  Rebuilt indices for {cls} ({dt:.1f}s)")
                else:
                    logger.warning(f"  %BuildIndices failed for {cls}")
        finally:
            try:
                cursor.close()
            except Exception:
                pass

        return results

    def build_graph_globals(self) -> bool:
        """
        Build ^KG and ^NKG traversal globals from SQL tables.

        Calls Graph.KG.Traversal.BuildKG() which reads from rdf_edges/rdf_labels/rdf_props and populates ^KG
        (adjacency lists), then BuildNKG() and Build2HopStats() for ^NKG, as the engine's ``sync()`` does, on this
        loader's connection. Requires Graph.KG.Traversal and Graph.KG.GraphIndex to be deployed. Returns True; a
        ``%Status`` error or a failed call raises ``RuntimeError`` naming the class method.

        4.7.0: it sent ``Do ##class(Graph.KG.Traversal).BuildKG()`` as SQL, which IRIS refused (SQLCODE -51), logged
        the error and answered False, so ``^KG`` was never rebuilt and ``load_networkx`` reported
        ``globals_built: False`` and returned as a finished load.
        """
        self._refuse_in_caller_transaction("BulkLoader.build_graph_globals()")
        from iris_vector_graph.host import host_for

        native = host_for(self.conn).native
        logger.info("Building ^KG + ^NKG globals from SQL tables...")
        t0 = time.time()
        for method in ("BuildKG", "BuildNKG"):
            status = native.classMethodValue("Graph.KG.Traversal", method)
            if str(status).strip() != "1":
                text = native.classMethodValue("%SYSTEM.Status", "GetErrorText", status)
                raise RuntimeError(f"BulkLoader.build_graph_globals: Graph.KG.Traversal.{method} failed: {text}")
        native.classMethodValue("Graph.KG.Traversal", "Build2HopStats")
        logger.info(f"BuildKG + BuildNKG completed in {time.time() - t0:.1f}s")
        return True

    def load_networkx(
        self,
        G,
        label_attr: str = "namespace",
        skip_existing_nodes: bool = True,
        use_noindex: bool = True,
        build_globals: bool = True,
    ) -> Dict[str, Any]:
        """
        Load an entire NetworkX graph into IVG.

        This is the main entry point. Handles nodes, labels, properties,
        edges, index rebuilding, and graph global construction.

        Args:
            G: NetworkX Graph/DiGraph/MultiDiGraph
            label_attr: Node attribute to use as label (default: "namespace")
            skip_existing_nodes: Skip nodes already in the database
            use_noindex: Use %NOINDEX for faster loading (default True, 450x faster)
            build_globals: Build ^KG/^NKG traversal globals after loading

        Every row lands in the graph this loader was constructed with, and the
        `final_*_count` figures below count that graph rather than the namespace.

        Returns:
            Dict with comprehensive statistics
        """
        self._refuse_in_caller_transaction("BulkLoader.load_networkx()")
        t_total = time.time()
        stats: Dict[str, Any] = {
            "input_nodes": G.number_of_nodes(),
            "input_edges": G.number_of_edges(),
        }

        node_list = [(str(nid), dict(data)) for nid, data in G.nodes(data=True)]
        node_stats = self.load_nodes(node_list, label_attr=label_attr, skip_existing=skip_existing_nodes, use_noindex=use_noindex)
        stats.update({f"loaded_{k}": v for k, v in node_stats.items()})

        edge_list = list(networkx_edge_rows(G))

        edge_stats = self.load_edges(edge_list, use_noindex=use_noindex)
        stats.update({f"loaded_{k}": v for k, v in edge_stats.items()})

        if use_noindex:
            logger.info("Rebuilding SQL indexes...")
            t_idx = time.time()
            idx_results = self.rebuild_all_indices()
            stats["index_rebuild_s"] = round(time.time() - t_idx, 1)
            stats["index_rebuild"] = idx_results
            failed = sorted(cls for cls, ok in idx_results.items() if not ok)
            if failed:
                # The rows are already written and unselectable — a caller told
                # nothing would go on to query a table that cannot see them.
                raise RuntimeError(
                    "%NOINDEX load left these classes without their indices: "
                    + ", ".join(failed)
                    + ". The rows are in the database and invisible to SQL; run "
                    "##class(<class>).%BuildIndices() before reading the tables."
                )

        if build_globals:
            t_globals = time.time()
            stats["globals_built"] = self.build_graph_globals()
            stats["globals_build_s"] = round(time.time() - t_globals, 1)

        stats["total_elapsed_s"] = round(time.time() - t_total, 1)

        cursor = self.conn.cursor()
        try:
            for table in ["nodes", "rdf_edges", "rdf_labels", "rdf_props"]:
                try:
                    # Scoped: an unscoped COUNT reports the namespace, so in a shared
                    # namespace the summary of a tenant's load is mostly other
                    # tenants' rows. All four tables carry graph_id.
                    cursor.execute(
                        f"SELECT COUNT(*) FROM {self._table(table)} "
                        "WHERE COALESCE(graph_id, '') = ?",
                        [self.graph],
                    )
                    stats[f"final_{table}_count"] = cursor.fetchone()[0]
                except Exception:
                    pass
        finally:
            try:
                cursor.close()
            except Exception:
                pass

        logger.info(f"Bulk load complete: {stats}")
        return stats


_EDGE_PREDICATE_ATTRS = ("predicate", "label", "key")


def networkx_edge_rows(G):
    """Yield ``(source, predicate, target, qualifiers)`` for each edge of a networkx graph.

    The predicate is the edge's ``predicate``, ``label`` or ``key`` attribute; else, in a multigraph, its edge key
    when that is a string (obonet keeps an OBO relationship's type, ``is_a`` or ``part_of``, there and nothing in
    the edge's data: R092); else ``is_a``. The other attributes are the qualifiers (``None`` when there are none).
    """
    if G.is_multigraph():
        edges = G.edges(keys=True, data=True)
    else:
        edges = ((src, dst, None, data) for src, dst, data in G.edges(data=True))
    for src, dst, key, data in edges:
        predicate = next((data[a] for a in _EDGE_PREDICATE_ATTRS if a in data), None)
        if predicate is None:
            predicate = key if isinstance(key, str) else "is_a"
        qualifiers = {k: v for k, v in data.items() if k not in _EDGE_PREDICATE_ATTRS}
        yield str(src), str(predicate), str(dst), qualifiers or None


def main():
    """CLI entry point for standalone bulk loading."""
    import argparse
    import pickle
    import sys

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-5s %(message)s",
        datefmt="%H:%M:%S",
    )

    parser = argparse.ArgumentParser(description="Bulk load a NetworkX graph into IVG")
    parser.add_argument("pickle_path", help="Path to NetworkX pickle file")
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=1972)
    parser.add_argument("--namespace", default="USER")
    parser.add_argument("--user", default="test")
    parser.add_argument("--password", default="test")
    parser.add_argument("--label-attr", default="namespace", help="Node attribute for labels")
    parser.add_argument("--noindex", action="store_true", default=True, help="Use %%NOINDEX for faster loading (default: on)")
    parser.add_argument("--no-noindex", dest="noindex", action="store_false", help="Disable %%NOINDEX (use plain INSERT)")
    parser.add_argument("--no-globals", action="store_true", help="Skip building ^KG/^NKG globals")
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    parser.add_argument(
        "--graph",
        default="",
        help="Named graph to load into (default: the default graph)",
    )
    args = parser.parse_args()


    logger.info(f"Loading {args.pickle_path}...")
    with open(args.pickle_path, "rb") as f:
        G = pickle.load(f)
    logger.info(f"Graph: {G.number_of_nodes():,} nodes, {G.number_of_edges():,} edges")


    from iris.dbapi._DBAPI import connect  # intersystems_iris.dbapi = iris.dbapi
    conn = connect(args.host, args.port, args.namespace, args.user, args.password)
    logger.info(f"Connected to IRIS {args.host}:{args.port}/{args.namespace}")


    loader = BulkLoader(conn, batch_size=args.batch_size, graph=args.graph)
    stats = loader.load_networkx(
        G,
        label_attr=args.label_attr,
        use_noindex=args.noindex,
        build_globals=not args.no_globals,
    )


    print("\n=== Bulk Load Summary ===")
    for k, v in sorted(stats.items()):
        print(f"  {k}: {v}")

    conn.close()


if __name__ == "__main__":
    main()
