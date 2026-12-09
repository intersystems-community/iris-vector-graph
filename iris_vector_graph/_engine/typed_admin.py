"""Spec 266 US5: the calls that change type markers and the values they type after an upgrade.

``retype_legacy_booleans`` (FR-012) and ``prune_type_markers`` (FR-016's repair). ``status().typed_storage`` and
``verify_graph()``'s drift kinds read the same globals (``Graph.KG.TypedAdmin``).
"""

from __future__ import annotations

import json
from typing import Any, Dict, Iterable, Optional

from iris_vector_graph._validate import validate_graph_name

#: The pre-4.1.0 boolean spellings (FR-012) and the boolean each becomes.
LEGACY_BOOLEANS = {"1": "true", "True": "true", "0": "false", "False": "false"}


def _keys(properties: Iterable[str]) -> list:
    if isinstance(properties, (str, bytes)) or not properties:
        raise ValueError("retype_legacy_booleans: properties must be a non-empty list of property keys")
    keys = list(dict.fromkeys(properties))
    if not all(isinstance(k, str) and k for k in keys):
        raise ValueError(f"retype_legacy_booleans: properties must be property keys, got {keys!r}")
    return keys


class TypedAdminMixin:

    def retype_legacy_booleans(self, properties: Iterable[str], *, graph: Optional[str] = None,
                               dry_run: bool = True) -> Dict[str, Any]:
        """Retype the pre-4.1.0 boolean spellings of the named node properties as booleans (spec 266, FR-012).

        IVG before 4.1.0 stored a boolean as the text ``'1'``/``'0'`` or ``'True'``/``'False'``; 4.9.0 reads those rows
        as the strings they hold, as 4.8.0's ``RETURN`` did, so ``WHERE n.flag = true`` does not match them. This call
        rewrites each such value of the keys in ``properties``, in one graph (``graph``; the default graph when None),
        as the boolean it spelled (``'1'`` and ``'True'`` as ``true``, ``'0'`` and ``'False'`` as ``false``). Only text
        is retyped: an integer ``1`` a writer stored, and any other text, are left as they are.

        ``dry_run=True`` (the default) writes nothing and answers ``{"would_change": {key: n}, "graph": graph}``.
        ``dry_run=False`` writes: it updates those rows (the update trigger drops any type marker they had) and commits,
        answering ``{"changed": {key: n}, "graph": graph}``; it refuses inside the caller's open transaction.
        """
        keys = _keys(properties)
        canonical = validate_graph_name(graph)
        table = self._t("rdf_props")
        schema = getattr(self, "_schema_prefix", "Graph_KG")
        spellings = ", ".join(f"'{s}'" for s in LEGACY_BOOLEANS)
        # Text only: CY_TYPED_ID answers an IRIS number's bytes marked (\x01N...), a string as itself
        where = (f'graph_id = ? AND "key" = ? AND %EXACT(val) IN ({spellings}) '
                 f"AND %EXACT({schema}.CY_TYPED_ID(%ID)) = %EXACT(val)")
        if not dry_run:
            from iris_vector_graph._engine.ledger import ledger_check
            from iris_vector_graph._write_txn import refuse_in_caller_transaction

            ledger_check(self, "retype_legacy_booleans")
            refuse_in_caller_transaction(self.conn, "retype_legacy_booleans(dry_run=False)",
                                         "it updates rows and commits")
        counts: Dict[str, int] = {}
        cursor = self.conn.cursor()
        try:
            for key in keys:
                cursor.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}", [canonical, key])
                row = cursor.fetchone()
                counts[key] = int(row[0]) if row and row[0] is not None else 0
                if not dry_run and counts[key]:
                    cursor.execute(
                        f"UPDATE {table} SET val = CASE WHEN %EXACT(val) IN ('1', 'True') THEN 'true' "
                        f"ELSE 'false' END WHERE {where}", [canonical, key])
            if not dry_run:
                self.conn.commit()
        except Exception:
            if not dry_run:
                self.conn.rollback()
            raise
        finally:
            cursor.close()
        return {("would_change" if dry_run else "changed"): counts, "graph": graph}

    def prune_type_markers(self, graph: Optional[str] = None, *, dry_run: bool = True) -> Dict[str, Any]:
        """Kill the type markers ``verify_graph()`` reports as drift in one graph (spec 266, FR-016's repair).

        ``marker_contradicts_value``: a marker whose kind the stored value cannot hold (``F`` over text that is no
        number, ``L`` over text that is no JSON list, a relationship leaf the qualifiers do not hold). Killed, the value
        reads by its bytes, as 4.8.0 read it. ``marker_without_row``: a marker at a key no row holds. Every other marker
        is kept. ``graph``: the default graph when None.

        ``dry_run=True`` (the default) writes nothing and answers ``{"would_prune": {kind: n}, "graph": graph}``.
        ``dry_run=False`` writes: it kills those markers and answers ``{"pruned": {kind: n}, "graph": graph}``. The
        third drift kind, ``classes_not_typed``, is repaired by ``initialize_schema()``.
        """
        canonical = validate_graph_name(graph)
        raw = self._iris_obj().classMethodValue("Graph.KG.TypedAdmin", "Check", canonical, 0 if dry_run else 1)
        found = json.loads(str(raw))
        counts = {k: int(found[k]) for k in ("marker_contradicts_value", "marker_without_row")}
        return {("would_prune" if dry_run else "pruned"): counts, "graph": graph}
