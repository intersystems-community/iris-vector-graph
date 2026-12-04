"""The graph tables' statistics taken again as writes grow them (4.8.0; the server side is Graph.KG.TableTune).

Schema setup tunes the tables while they are empty, and a table's statistics stay what they were when it was last
tuned. The ledger's lookups by subject then read every row holding a key or label: a 1,000-node commit took 81 s at
200,000 nodes, and 0.42 s once the tables were tuned. Graph.KG.TableTune.AfterWrite tunes a table whose size
has reached 10,000 rows, then each tenfold; Graph.KG.Ledger.CommitAs calls it after a commit, and
``bulk_create_nodes`` after its own.

The tune is ``$SYSTEM.SQL.Stats.Table.GatherTableStats`` (no %ALTER_TABLE needed, so the ADMIN_GUIDE writing role's
writes tune too). A tune that fails leaves the write as it was: it has committed. It is logged here as a warning (and in messages.log,
and in ``Graph.KG.TableTune.Status``), never raised.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Mapping, Optional

logger = logging.getLogger(__name__)

TABLE_TUNE_CLASS = "Graph.KG.TableTune"


def report(table_stats: Optional[Mapping[str, Any]], who: str) -> None:
    """Log AfterWrite's report (a commit's ``table_stats``): a warning for each table whose tune failed, info for
    each tuned and for a tune left to another process."""
    if not table_stats:
        return
    schema = table_stats.get("schema") or "?"
    for t in table_stats.get("tuned") or ():
        logger.info("%s: tuned %s.%s at %s rows (%ss): the table had grown past the size its statistics were "
                    "taken at", who, schema, t.get("table"), t.get("rows"), t.get("seconds"))
    for t in table_stats.get("failed") or ():
        logger.warning("%s: taking the statistics of %s.%s at %s rows failed: %s. The write committed; the table keeps its "
                       "earlier statistics and is tried again at twice the rows (Graph.KG.TableTune.Status)",
                       who, schema, t.get("table"), t.get("rows"), t.get("error"))
    if table_stats.get("busy"):
        logger.info("%s: %s's tables are due for a tune and another process holds the tune lock; a later write "
                    "tunes them", who, schema)


def after_write(iris_obj, schema: str, who: str) -> Optional[dict]:
    """Ask the server to tune the graph tables of ``schema`` that are due, after a write has committed, outside
    any transaction. ``iris_obj``: a Native API object or a host (iris_vector_graph.host). Answers the report, or
    None when nothing was due or the call did not answer one (logged as a warning: it never raises)."""
    from iris_vector_graph.host import Host

    try:
        if isinstance(iris_obj, Host):
            raw = iris_obj.call(TABLE_TUNE_CLASS, "AfterWrite", schema)
        else:
            raw = iris_obj.classMethodValue(TABLE_TUNE_CLASS, "AfterWrite", schema)
    except Exception as exc:
        logger.warning("%s: %s.AfterWrite failed: %s. The write committed; %s's table statistics were not checked",
                       who, TABLE_TUNE_CLASS, exc, schema)
        return None
    raw = "" if raw is None else str(raw)
    if not raw:
        return None
    try:
        out = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("%s: %s.AfterWrite answered %r, not a report. The write committed", who, TABLE_TUNE_CLASS,
                       raw[:200])
        return None
    report(out, who)
    return out
