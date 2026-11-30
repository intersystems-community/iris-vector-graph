"""Write docs/CYPHER_FUNCTIONS.md from iris_vector_graph/cypher/function_catalog.py, then format it.

    python scripts/dev/gen_cypher_functions_doc.py

The catalog holds each function's signature, example and the answer the example returned; tests/e2e/test_480_function_catalog_e2e.py
runs every example on both routes. markdownlint-cli2 and prettier are run on the file (the repo's markdown rules), so the text
the unit test reads is the text a reader sees.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from iris_vector_graph.cypher.function_catalog_doc import render_doc  # noqa: E402

DOC = REPO / "docs" / "CYPHER_FUNCTIONS.md"


def main() -> int:
    DOC.write_text(render_doc())
    for tool, args in (("markdownlint-cli2", ["--fix"]), ("prettier", ["--write"])):
        exe = shutil.which(tool)
        if exe is None:
            print(f"{tool} is not installed: the file is written, not formatted", file=sys.stderr)
            continue
        subprocess.run([exe, *args, str(DOC)], check=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
