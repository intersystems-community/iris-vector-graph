"""What a statement run as of a revision may say, and which unreadable items its answer depends on (spec 265 story 3).

:func:`check_statement` parses the text and refuses, before anything is read or written, a write clause (FR-019) and
what a reconstruction cannot answer: a procedure call, a shortest-path pattern, a temporal edge (FR-022). A
variable-length pattern is answered: SQL expands it over the scratch tables (``CY_VLP_PATHS`` reads the table it is
given). The ones the engine walks over the live graph's adjacency indexes instead are refused after translation
(:func:`asof_run.run_as_of`). It returns the parsed query.

:func:`unreadable_dependencies` says which of the unreadable items of the served state the statement could read. The rule
is conservative, on purpose: where it cannot tell whether a statement reads an item it says it does, so the answer is a
refusal naming the item and never a result with fewer rows than the graph held. What it reads:

* a property key: ``n.key``, ``{key: v}`` in a pattern, ``n {.key}``, ``properties(n)``, ``keys(n)``, ``n {.*}``, or an
  entity variable that is returned, carried by a WITH or passed to anything but ``id``, ``type``, ``labels``, ``count``.
  Whose key it is, a node's or a relationship's, is decided by the pattern variable; an owner it cannot tell is both.
* labels: a label in a pattern or a ``n:Label`` test, ``labels(n)``, or the whole entity.
* a node: any node pattern, unless every node pattern is pinned by ``{id: 'x'}`` (or ``{id: $x}``) to other nodes, in
  which case only the nodes pinned are read. A relationship: any relationship pattern, in a MATCH, an EXISTS or a
  pattern comprehension.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, Optional, Set

from .errors import AsOfUnsupportedError, AsOfWriteRefusedError

#: Functions whose entity argument is not a read of its properties (``labels`` and ``properties`` and ``keys`` are
#: handled on their own).
_SAFE_ENTITY_FUNCTIONS = frozenset({"id", "type", "elementid", "labels", "properties", "keys"})


def _children(node: Any) -> Iterator[Any]:
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        for f in dataclasses.fields(node):
            yield getattr(node, f.name)
    elif isinstance(node, (list, tuple, set, frozenset)):
        yield from node
    elif isinstance(node, dict):
        yield from node.values()


def check_statement(text: str):
    """The parsed statement, or a refusal. Nothing is sent to the database."""
    from iris_vector_graph.cypher import ast
    from iris_vector_graph.cypher.parser import parse_query
    from iris_vector_graph.cypher.read_only import split_statements, writes_cypher

    parts = split_statements(text) if ";" in text else [text]
    if len(parts) > 1:
        if any(writes_cypher(p) for p in parts):
            raise AsOfWriteRefusedError(_WRITE_MESSAGE)
        raise AsOfUnsupportedError("an as-of read runs one statement; found more than one (a `;`)")
    parsed = parse_query(text)  # a syntax error is the caller's to see as it is
    if writes_cypher(text):
        raise AsOfWriteRefusedError(_WRITE_MESSAGE)
    if parsed.subsequent_queries:
        raise AsOfUnsupportedError("an as-of read runs one statement; found a chained query")
    rel_vars: Set[str] = set()
    _collect_vars(parsed, set(), rel_vars, set())
    stack = [parsed]
    while stack:
        node = stack.pop()
        if isinstance(node, ast.CypherProcedureCall):
            raise AsOfUnsupportedError(
                f"CALL {node.procedure_name}: a procedure call is answered from the live graph, which is not the graph "
                "as of a revision; an as-of read cannot run it"
            )
        if isinstance(node, ast.RelationshipPattern) and node.variable_length is not None:
            vl = node.variable_length
            if vl.shortest or vl.all_shortest:
                raise AsOfUnsupportedError(
                    "a shortest-path pattern is searched by the engine over the live graph's adjacency indexes, which "
                    "are not the graph as of a revision; an as-of read cannot run it (a variable-length pattern "
                    "without shortestPath can)"
                )
        if isinstance(node, ast.PropertyReference) and node.property_name == "ts" and node.variable in rel_vars:
            raise AsOfUnsupportedError(
                f"{node.variable}.ts: temporal edges are read at event time, from the temporal store, and an as-of read "
                "is at transaction time (spec 265 FR-022); an as-of read does not mix the two"
            )
        stack.extend(_children(node))
    return parsed


def reads_relationships(parsed) -> bool:
    """True when the statement has a relationship pattern anywhere: in a MATCH, an EXISTS, a pattern comprehension or a
    subquery. Every way to read a relationship starts from one."""
    from iris_vector_graph.cypher import ast

    return any(isinstance(node, ast.RelationshipPattern) for node in _walk(parsed))


_WRITE_MESSAGE = (
    "an as-of read is read-only: a statement with CREATE, MERGE, SET, DELETE, REMOVE or FOREACH is refused before "
    "anything is written"
)


@dataclass
class _Reads:
    node_keys: Set[str] = field(default_factory=set)
    rel_keys: Set[str] = field(default_factory=set)
    all_node_keys: bool = False
    all_rel_keys: bool = False
    labels: bool = False
    node_patterns: bool = False
    rel_patterns: bool = False
    whole_node: bool = False
    whole_rel: bool = False
    #: the ids every node pattern is pinned to by ``{id: ...}``; None when some node pattern is not pinned
    pinned_ids: Optional[Set[str]] = field(default_factory=set)


def _collect_vars(root, node_vars: Set[str], rel_vars: Set[str], path_vars: Set[str]) -> None:
    from iris_vector_graph.cypher import ast

    stack = [root]
    while stack:
        node = stack.pop()
        if isinstance(node, ast.NodePattern) and node.variable:
            node_vars.add(node.variable)
        elif isinstance(node, ast.RelationshipPattern) and node.variable:
            rel_vars.add(node.variable)
        elif isinstance(node, ast.NamedPath) and node.variable:
            path_vars.add(node.variable)
        stack.extend(_children(node))


def _pinned_id(node, parameters: Optional[Dict[str, Any]]) -> Optional[str]:
    """The id a node pattern is pinned to by ``{id: 'x'}`` or ``{id: $x}``, or None."""
    from iris_vector_graph.cypher import ast

    props = node.properties or {}
    if "id" not in props or node.properties_param:
        return None
    v = props["id"]
    if isinstance(v, ast.Literal) and isinstance(v.value, str):
        return v.value
    if isinstance(v, str):
        return v
    if isinstance(v, ast.Variable) and v.is_parameter and parameters and isinstance(parameters.get(v.name), str):
        return parameters[v.name]
    return None


def _reads_of(parsed, parameters: Optional[Dict[str, Any]] = None) -> _Reads:
    from iris_vector_graph.cypher import ast

    node_vars: Set[str] = set()
    rel_vars: Set[str] = set()
    path_vars: Set[str] = set()
    _collect_vars(parsed, node_vars, rel_vars, path_vars)
    r = _Reads()

    def key_of(var: str, key: str) -> None:
        if var in node_vars:
            r.node_keys.add(key)
        elif var in rel_vars:
            r.rel_keys.add(key)
        else:
            r.node_keys.add(key)
            r.rel_keys.add(key)

    def all_keys_of(var) -> None:
        if var in node_vars:
            r.all_node_keys = True
        elif var in rel_vars:
            r.all_rel_keys = True
        else:
            r.all_node_keys = r.all_rel_keys = True

    def visit(node, safe_entity: bool = False) -> None:
        if isinstance(node, ast.NodePattern):
            r.node_patterns = True
            pin = _pinned_id(node, parameters)
            if pin is None:
                r.pinned_ids = None
            elif r.pinned_ids is not None:
                r.pinned_ids.add(pin)
            if node.labels or any(isinstance(lb, ast.DynamicLabel) for lb in node.labels):
                r.labels = True
            r.node_keys.update(str(k) for k in (node.properties or {}))
            if node.properties_param:
                r.all_node_keys = True
        elif isinstance(node, ast.RelationshipPattern):
            r.rel_patterns = True
            r.rel_keys.update(str(k) for k in (node.properties or {}))
            if node.properties_param:
                r.all_rel_keys = True
        elif isinstance(node, ast.PropertyReference):
            key_of(node.variable, node.property_name)
            return
        elif isinstance(node, ast.PropertyAccessExpression):
            r.node_keys.add(node.property_name)
            r.rel_keys.add(node.property_name)
        elif isinstance(node, ast.SubscriptExpression):
            # n['key'] with a key that is not a literal could be any key
            idx = node.index
            if isinstance(idx, ast.Literal) and isinstance(idx.value, str):
                r.node_keys.add(idx.value)
                r.rel_keys.add(idx.value)
            else:
                r.all_node_keys = r.all_rel_keys = True
        elif isinstance(node, ast.LabelPredicate):
            r.labels = True
            return
        elif isinstance(node, ast.MapProjection):
            for key, _value in node.keys:
                if key == ".*":
                    all_keys_of(node.variable)
                elif key.startswith("."):
                    key_of(node.variable, key[1:])
            # a variable selector or a computed entry is walked below with the rest
            for _key, value in node.keys:
                if value is not None:
                    visit(value)
            return
        elif isinstance(node, ast.FunctionCall):
            name = node.function_name.lower()
            if name == "labels":
                r.labels = True
            elif name in ("properties", "keys"):
                r.all_node_keys = r.all_rel_keys = True
            safe = name in _SAFE_ENTITY_FUNCTIONS
            for a in node.arguments:
                visit(a, safe)
            return
        elif isinstance(node, ast.AggregationFunction):
            safe = node.function_name.lower() == "count" and not node.distinct
            if node.argument is not None:
                visit(node.argument, safe)
            return
        elif isinstance(node, ast.Variable) and not node.is_parameter:
            if not safe_entity:
                if node.name in node_vars:
                    r.whole_node = True
                elif node.name in rel_vars:
                    r.whole_rel = True
                elif node.name in path_vars:
                    r.whole_node = r.whole_rel = True
            return
        for c in _children(node):
            visit(c)

    visit(parsed)
    # RETURN * and WITH * carry every variable; only a RETURN * reads them
    for node in _walk(parsed):
        if isinstance(node, ast.ReturnClause) and getattr(node, "star", False):
            r.whole_node = r.whole_rel = True
    return r


def _walk(root) -> Iterator[Any]:
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(_children(node))


def unreadable_dependencies(parsed, items: List[tuple], parameters: Optional[Dict[str, Any]] = None) -> List[tuple]:
    """Of ``items`` (``(kind, id, attr)`` triples, as ``GraphState.unreadable_items()`` gives them), those ``parsed``
    could read, in the order given. See the module doc for the rule. ``parameters`` resolve ``{id: $x}``."""
    r = _reads_of(parsed, parameters)
    out = []
    for kind, ident, attr in items:
        if kind == "node":
            if r.pinned_ids is not None and ident not in r.pinned_ids:
                hit = False  # every node pattern is pinned by id, to nodes other than this one
            elif attr == "":
                hit = r.node_patterns
            elif attr == "labels":
                hit = r.labels or r.whole_node
            else:  # prop:<key>
                key = attr[len("prop:"):]
                hit = r.all_node_keys or r.whole_node or key in r.node_keys
        else:
            if attr == "":
                hit = r.rel_patterns
            else:  # qual:<key>
                key = attr[len("qual:"):]
                hit = r.all_rel_keys or r.whole_rel or key in r.rel_keys
        if hit:
            out.append((kind, ident, attr))
    return out
