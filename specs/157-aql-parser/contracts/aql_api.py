"""
AQL Translator Public API Contract — Spec 157

This file defines the canonical public interface for the AQL translator module.
It is the implementation target for iris_vector_graph/cypher/aql/__init__.py.
"""
from typing import Optional


class AQLParseError(Exception):
    """Raised by AQLParser on AQL syntax errors."""
    def __init__(self, message: str, line: int = 0, column: int = 0):
        self.message = message
        self.line = line
        self.column = column
        super().__init__(f"AQL syntax error at line {line}, col {column}: {message}")


class AQLTranslationError(Exception):
    """
    Raised by AQLTranslator when an AQL construct cannot be translated to Cypher.

    Fail-fast — no partial translation is produced.
    """
    def __init__(self, message: str, aql_construct: str = ""):
        self.message = message
        self.aql_construct = aql_construct
        super().__init__(
            f"AQL translation error ({aql_construct}): {message}"
            if aql_construct else f"AQL translation error: {message}"
        )


def translate_aql(
    aql: str,
    bind_vars: Optional[dict] = None,
) -> tuple[str, dict]:
    """
    Translate an AQL traversal query to a Cypher query string and params dict.

    Single-FOR traversal scope only (Spec 157). Nested FOR raises AQLTranslationError.

    Args:
        aql: AQL query string. Must be a single-FOR traversal query.
        bind_vars: AQL bind variable values. @name → bind_vars["name"].
                   Values are passed through as-is (no collection prefix stripping).
                   @@collection raises AQLTranslationError.

    Returns:
        (cypher_string, params_dict) — the Cypher query string and its parameters.

    Raises:
        AQLParseError: on AQL syntax errors (includes line and column).
        AQLTranslationError: on untranslatable AQL constructs (includes aql_construct).

    Warns:
        UserWarning: when GRAPH 'name' syntax is used (semantics not enforced).

    Examples:
        >>> cypher, params = translate_aql(
        ...     "FOR v IN 1..3 OUTBOUND @start interactions RETURN v._key",
        ...     bind_vars={"start": "mesh:D003924"}
        ... )
        >>> print(cypher)
        MATCH (start)-[*1..3]->(v) WHERE start.node_id = $start RETURN v.node_id AS v_key
        >>> print(params)
        {"start": "mesh:D003924"}
    """
    ...
