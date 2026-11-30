"""A snapshot archive without its ledger, for an E2E test whose subject is not the ledger.

Spec 265 story 7: `restore_snapshot` refuses an archive that carries a ledger (``^IVG.Ledger`` and the two ledger classes'
storage globals) when the database's own ledger already holds revisions, because it would write the archive's records over
the ones there (`LedgerHistoryExistsError`). A test of the schema-prefix paths of a snapshot, or of a registration that a
snapshot carries, does not care about the ledger; but the namespace it runs in may hold ledger history that another test
left, and `save_snapshot` has no layer that leaves the ledger out of the globals (``layers=["sql"]`` leaves out every
global). The archive such a test takes is therefore taken without the ledger, as the user guide says to, here by dropping
the ledger's global files from the saved zip.

The names are written out here, not read from `iris_vector_graph._engine.snapshot`: a list taken from the code under test
would agree with it whatever it held. A ledger file this misses makes the restore raise `LedgerHistoryExistsError`, which
fails the test loudly.
"""

from __future__ import annotations

import re
import shutil
import zipfile
from pathlib import Path

#: `globals/IVG.Ledger.ndjson` and the persistent ledger classes' storage under any schema's package
#: (`Graph.KG.LedgerRevisionD`, `IVGALT.LedgerStatsD`, ...), in whichever format the archive wrote.
_LEDGER_GLOBAL = re.compile(r"globals/(?:IVG\.Ledger|[A-Za-z0-9_.]+\.Ledger(?:Revision[DI]|StatsD))\.[a-z]+\Z")


def ledger_entries(path: str) -> list:
    """The names of the ledger's global files in the archive at `path`."""
    with zipfile.ZipFile(path) as zf:
        return sorted(n for n in zf.namelist() if _LEDGER_GLOBAL.match(n))


def without_ledger(path: str) -> list:
    """Rewrite the archive at `path` without the ledger's global files; return the names dropped."""
    dropped = ledger_entries(path)
    tmp = Path(str(path) + ".noledger")
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            if info.filename not in dropped:
                dst.writestr(info, src.read(info.filename))
    shutil.move(str(tmp), path)
    return dropped
