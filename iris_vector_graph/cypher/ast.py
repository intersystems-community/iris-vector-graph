"""
Cypher AST (Abstract Syntax Tree) Classes

Internal representation of parsed openCypher queries.
These classes are parser-agnostic and used for SQL translation.
"""

from dataclasses import dataclass, field
from typing import List, Optional, Dict, Any, Union
from enum import Enum


# ==============================================================================
# Enums
# ==============================================================================


class Direction(Enum):
    """Direction for relationship traversal"""

    OUTGOING = "OUTGOING"
    INCOMING = "INCOMING"
    BOTH = "BOTH"


class BooleanOperator(Enum):
    """Boolean operators for WHERE clause"""

    AND = "AND"
    OR = "OR"
    XOR = "XOR"
    NOT = "NOT"
    EQUALS = "="
    NOT_EQUALS = "<>"
    LESS_THAN = "<"
    LESS_THAN_OR_EQUAL = "<="
    GREATER_THAN = ">"
    GREATER_THAN_OR_EQUAL = ">="
    IN = "IN"
    LIKE = "LIKE"
    IS_NULL = "IS NULL"
    IS_NOT_NULL = "IS NOT NULL"
    STARTS_WITH = "STARTS WITH"
    ENDS_WITH = "ENDS WITH"
    CONTAINS = "CONTAINS"
    REGEX_MATCH = "=~"


# ==============================================================================
# Graph Pattern Elements
# ==============================================================================


@dataclass(slots=True)
class NodePattern:
    """
    Node pattern in MATCH clause.
    Example: (p:Protein {id: 'PROTEIN:TP53'})
    labels_or: when True, labels use OR semantics (:A|B), else AND (:A:B)
    """

    variable: Optional[str] = None
    labels: List[str] = field(default_factory=list)
    properties: Dict[str, Any] = field(default_factory=dict)
    labels_or: bool = False
    has_property_map: bool = False  # True for `(n {})` — an empty map is still a predicate
    # `CREATE (n $props)`: the name of the parameter that is the whole property map (4.8.0). The translator replaces
    # it with the parameter's entries, as literals, before anything reads `properties`.
    properties_param: Optional[str] = None


@dataclass(slots=True)
class DynamicLabel:
    """`$(expr)`, `$all(expr)` or `$any(expr)` where a label or relationship type is written (4.8.0): the translator
    replaces it with the name or names the expression holds, before anything reads the pattern."""

    expression: Any
    mode: str = "all"  # `any`: a node has one of the names (a list's); `all`: it has every one


# Relationship type the parser gives a variable-length pattern whose interval is
# empty (`*2..1`): no edge carries it, so the pattern matches nothing.
EMPTY_INTERVAL_TYPE = "__ivg_empty_hop_interval__"


@dataclass(slots=True)
class VariableLength:
    min_hops: int = 1
    max_hops: int = 1
    shortest: bool = False
    all_shortest: bool = False
    # Set by the engine only, on a copy of the tree: the paths a shortestPath search found, as the JSON array
    # CY_VLP_PATHS returns (plus each path's source `s`). The translator reads them in place of a walk, so the RETURN
    # is projected over those paths (4.6.0).
    literal_paths: Optional[str] = field(default=None, compare=False, repr=False)
    # Set by the engine only, with literal_paths: the paths are the trails whose every relationship holds this hop's
    # property map (checked by the engine, which SQL cannot do for a float in a list or a map), each with its graph `g`
    # (4.6.0 R308).
    literal_checked: bool = field(default=False, compare=False, repr=False)

    def __post_init__(self):
        if self.min_hops < 0:
            raise ValueError("min_hops must be >= 0")
        if self.max_hops < self.min_hops:
            raise ValueError("max_hops must be >= min_hops")
        limit = 15 if (self.shortest or self.all_shortest) else 100
        if self.max_hops > limit:
            raise ValueError(f"max_hops must be <= {limit} (complexity limit)")


@dataclass(slots=True)
class RelationshipPattern:
    """
    Relationship pattern in MATCH clause.
    Example: -[:INTERACTS_WITH*1..2]->
    """

    types: List[str] = field(default_factory=list)
    direction: Direction = Direction.BOTH
    variable: Optional[str] = None
    properties: Dict[str, Any] = field(default_factory=dict)
    variable_length: Optional[VariableLength] = None
    properties_param: Optional[str] = None  # `-[r:T $props]->`, as NodePattern's


@dataclass(slots=True)
class PathGroup:
    """A parenthesised quantified path pattern, `((a)-[:R]->(b)){1,3}` (4.8.0), standing where a relationship does in
    a MATCH pattern: between the node before it and the node after it (an anonymous one when the pattern has none).

    The parser lowers it before anything else reads the tree (`cypher.quantified_paths`), so no other module sees one.
    `high` is the cap the open ends (`+`, `*`, `{m,}`) take; `where` is the group's own `WHERE`, read per repetition.
    """

    pattern: "GraphPattern"
    low: int = 1
    high: int = 1
    where: Any = None
    line: int = 0
    column: int = 0


@dataclass(slots=True)
class GraphPattern:
    """Complete graph pattern (nodes + relationships)"""

    nodes: List[NodePattern] = field(default_factory=list)
    relationships: List[RelationshipPattern] = field(default_factory=list)

    def __post_init__(self):
        if len(self.relationships) != len(self.nodes) - 1:
            raise ValueError(
                f"Invalid graph pattern: {len(self.nodes)} nodes requires "
                f"{len(self.nodes) - 1} relationships, got {len(self.relationships)}"
            )


@dataclass(slots=True)
class NamedPath:
    variable: str
    pattern: GraphPattern


# ==============================================================================
# Expressions and Clauses
# ==============================================================================


@dataclass(slots=True)
class PropertyReference:
    """Reference to a node/relationship property (e.g., p.name)"""

    variable: str
    property_name: str


@dataclass(slots=True)
class Literal:
    """Literal value (string, number, boolean, null)"""

    value: Any


@dataclass(slots=True)
class Variable:
    """Variable reference (e.g., p, r, m), or a ``$name`` parameter reference.

    The parser builds both as a Variable; ``is_parameter`` says which, so a pattern variable and a
    parameter of the same name can be told apart (it takes no part in equality).
    """

    name: str
    is_parameter: bool = field(default=False, compare=False)


@dataclass(slots=True)
class AggregationFunction:
    """Aggregation function (count, sum, avg, collect, etc.)"""

    function_name: str
    argument: Optional[
        Union[
            "BooleanExpression",
            "PropertyReference",
            "Variable",
            "Literal",
            "FunctionCall",
        ]
    ] = None
    distinct: bool = False


@dataclass(slots=True)
class FunctionCall:
    """Function call (id, type, labels, etc.)"""

    function_name: str
    arguments: List[
        Union[
            "BooleanExpression",
            "PropertyReference",
            "Variable",
            "Literal",
            "FunctionCall",
        ]
    ]


@dataclass(slots=True)
class BooleanExpression:
    """Boolean expression in WHERE clause (recursive)"""

    operator: BooleanOperator
    operands: List[
        Union[
            "BooleanExpression",
            "PropertyReference",
            "Literal",
            "Variable",
            "AggregationFunction",
            "FunctionCall",
        ]
    ]


@dataclass(slots=True)
class WhereClause:
    """WHERE clause with filter expression"""

    expression: BooleanExpression


@dataclass(slots=True)
class LabelPredicate:
    variable: str
    label: str


@dataclass(slots=True)
class MapLiteral:
    entries: dict


@dataclass(slots=True)
class MapProjection:
    variable: str
    keys: list


@dataclass(slots=True)
class SubscriptExpression:
    expression: Any
    index: Any


@dataclass(slots=True)
class SliceExpression:
    expression: Any
    start: Any
    end: Any


@dataclass(slots=True)
class PropertyAccessExpression:
    expression: Any
    property_name: str


@dataclass(slots=True)
class MatchClause:
    """MATCH clause with one or more patterns"""

    patterns: List[GraphPattern]
    named_paths: List[NamedPath] = field(default_factory=list)
    optional: bool = False


@dataclass(slots=True)
class ReturnItem:
    """Single item in RETURN or WITH clause"""

    expression: Union[
        PropertyReference,
        Variable,
        AggregationFunction,
        Literal,
        BooleanExpression,
        FunctionCall,
    ]
    alias: Optional[str] = None
    # The item's text as written in the query; an un-aliased RETURN column is named by it.
    source_text: Optional[str] = field(default=None, compare=False)


@dataclass(slots=True)
class WithClause:
    items: List[ReturnItem]
    distinct: bool = False
    where_clause: Optional[WhereClause] = None
    star: bool = False
    order_by_clause: Optional['OrderByClause'] = None
    skip: Optional[Union[int, 'Variable']] = None
    limit: Optional[Union[int, 'Variable']] = None
    #: the parser's own `WITH *` between a `CALL p() YIELD ...` that stands after other clauses and the clause that
    #: follows it: the translator lists the names in scope, as for `WITH *, expr AS name`
    after_call: bool = False


@dataclass(slots=True)
class UpdateItem:
    """Base class for updating items (SET, REMOVE)"""

    pass


@dataclass(slots=True)
class SetItem(UpdateItem):
    expression: Union[PropertyReference, Variable]
    value: Any
    merge: bool = False


@dataclass(slots=True)
class RemoveItem(UpdateItem):
    expression: Union[PropertyReference, Variable]
    label: Optional[str] = None


@dataclass(slots=True)
class UpdatingClause:
    """Base class for clauses that update the graph"""

    pass


@dataclass(slots=True)
class CreateClause(UpdatingClause):
    patterns: List[GraphPattern]
    # `CREATE p = (a)-[:T]->(b)` (4.8.0): the named paths; each one's pattern is also in `patterns`
    named_paths: List[NamedPath] = field(default_factory=list)


@dataclass(slots=True)
class DeleteClause(UpdatingClause):
    """DELETE clause"""

    expressions: List[Variable]
    detach: bool = False


@dataclass(slots=True)
class MergeAction:
    """ON CREATE or ON MATCH action for MERGE"""

    items: List[UpdateItem]


@dataclass(slots=True)
class MergeClause(UpdatingClause):
    """MERGE clause"""

    pattern: GraphPattern
    on_create: Optional[MergeAction] = None
    on_match: Optional[MergeAction] = None
    path_variable: Optional[str] = None


@dataclass(slots=True)
class SetClause(UpdatingClause):
    """SET clause"""

    items: List[SetItem]


@dataclass(slots=True)
class RemoveClause(UpdatingClause):
    """REMOVE clause"""

    items: List[RemoveItem]


@dataclass(slots=True)
class CaseWhenClause:
    condition: Any
    result: Any


@dataclass(slots=True)
class CaseExpression:
    when_clauses: List["CaseWhenClause"]
    else_result: Optional[Any] = None
    test_expression: Optional[Any] = None


@dataclass(slots=True)
class UnwindClause:
    """UNWIND clause for collection expansion"""

    expression: Union[Variable, Literal, FunctionCall]
    alias: str


@dataclass(slots=True)
class SubqueryCall:
    inner_query: "CypherQuery"
    import_variables: List[str] = field(default_factory=list)
    in_transactions: bool = False
    transactions_batch_size: Optional[int] = None
    # `CALL (a, b) { ... }` and `CALL (*) { ... }` (4.8.0): the imports are written in parentheses. The translator
    # (`_lower_scoped_calls`) checks them against the variables in scope and turns the call into the unscoped form.
    scoped: bool = False
    import_all: bool = False
    # `OPTIONAL CALL { ... }` (4.8.0): an outer row the subquery gives no row for stays, the subquery's columns null
    optional: bool = False


@dataclass(slots=True)
class QueryPart:
    clauses: List[
        Union[MatchClause, UnwindClause, UpdatingClause, WhereClause, "SubqueryCall"]
    ] = field(default_factory=list)
    with_clause: Optional[WithClause] = None
    procedure_call: Optional["CypherProcedureCall"] = None


@dataclass(slots=True)
class ReturnClause:
    """Final projection of the query"""

    items: List[ReturnItem]
    distinct: bool = False


@dataclass(slots=True)
class OrderByItem:
    """Single item in ORDER BY clause"""

    expression: Union[PropertyReference, Variable]
    ascending: bool = True


@dataclass(slots=True)
class OrderByClause:
    """ORDER BY clause"""

    items: List[OrderByItem]


@dataclass(slots=True)
class CypherProcedureCall:
    """Custom procedure call (CALL clause)"""

    procedure_name: str
    arguments: List[Union[Literal, Variable, PropertyReference]]
    # Each yield item is either a plain string (no alias) or a (original, alias) tuple.
    yield_items: List[Union[str, tuple]] = field(default_factory=list)
    yield_star: bool = False  # YIELD * — expand all output columns
    implicit_args: bool = False  # Called without parentheses (implicit arg passing)
    options: Dict[str, Any] = field(default_factory=dict)
    # `YIELD a, b WHERE <cond>` (4.7.0 row 33): the filter on the yielded rows. The translator reads it as a WITH of the
    # yielded names (translator.yield_where_as_with), an engine handler's rows go through cypher.row_where.
    yield_where: Optional["WhereClause"] = None
    # `OPTIONAL CALL proc(...)` (4.8.0): a row the call gives nothing for stays, the yielded columns null
    optional: bool = False


@dataclass(slots=True)
class ForeachClause:
    variable: str
    source: Any
    update_clauses: List[Any] = field(default_factory=list)


@dataclass(slots=True)
class ListComprehension:
    variable: str
    source: Any
    predicate: Optional[Any] = None
    projection: Optional[Any] = None


@dataclass(slots=True)
class PatternComprehension:
    pattern: Any
    predicate: Optional[Any] = None
    projection: Optional[Any] = None
    path_variable: Optional[str] = None


@dataclass(slots=True)
class ListPredicateExpression:
    quantifier: str
    variable: str
    source: Any
    predicate: Any


@dataclass(slots=True)
class ReduceExpression:
    accumulator: str
    init: Any
    variable: str
    source: Any
    body: Any


@dataclass(slots=True)
class ExistsExpression:
    pattern: "GraphPattern"
    negated: bool = False
    where_condition: Optional[Any] = None
    with_clause: Optional[Any] = None  # WithClause for full exists with aggregation
    is_pattern_predicate: bool = False  # True when parsed as WHERE (n)-[r]->() predicate
    extra_patterns: List["GraphPattern"] = field(default_factory=list)  # EXISTS { p1, p2 }: the patterns after the first


@dataclass(slots=True)
class CypherQuery:
    query_parts: List[QueryPart] = field(default_factory=list)
    return_clause: Optional[ReturnClause] = None
    order_by_clause: Optional[OrderByClause] = None
    skip: Optional[int] = None
    limit: Optional[int] = None
    procedure_call: Optional[CypherProcedureCall] = None
    union_queries: List[dict] = field(default_factory=list)
    graph_context: Optional[str] = None
    subsequent_queries: List["CypherQuery"] = field(default_factory=list)
    # Derived once per tree by the translator (parameter names that some variable also bears); `parse_query`
    # is cached, so a repeated query arrives with it already set. Not part of the query's identity.
    param_clash: Optional[frozenset] = field(default=None, compare=False, repr=False)
    # The tree with the clashing parameters renamed (copy-on-write: shares everything else), built once per tree.
    param_twin: Optional["CypherQuery"] = field(default=None, compare=False, repr=False)
    # True when a pattern anywhere in the text takes a parameter as its property map (`CREATE (n:L $props)`).
    pattern_param_maps: bool = field(default=False, compare=False, repr=False)
    # True when the text has a dynamic label `$(expr)` or a dynamic property key `n[expr]` in a SET or REMOVE.
    dynamic_names: bool = field(default=False, compare=False, repr=False)

    def __post_init__(self):
        if not self.query_parts and not self.procedure_call and not self.return_clause:
            raise ValueError(
                "Query must have at least one MATCH/WITH stage or CALL clause"
            )

    @property
    def creates_named_path(self) -> bool:
        """A `CREATE p = (…)` in the top-level stages: the row planners that read the tree ignore the path."""
        return any(
            isinstance(c, CreateClause) and c.named_paths for part in self.query_parts for c in part.clauses
        )

    @property
    def is_mutation(self) -> bool:
        _MUTATION_TYPES = (CreateClause, DeleteClause, MergeClause, SetClause, RemoveClause)
        for part in self.query_parts:
            for clause in part.clauses:
                if isinstance(clause, _MUTATION_TYPES):
                    return True
                if isinstance(clause, ForeachClause):
                    return True
        for sq in self.subsequent_queries:
            if sq.is_mutation:
                return True
        return False
        if not self.return_clause and not self.procedure_call:
            # RETURN is not required if there's a standalone procedure call,
            # but usually Cypher expects RETURN.
            pass

    @property
    def writes(self) -> bool:
        """Whether a clause anywhere in the query writes: what `read_only` refuses.

        `is_mutation` reads the top-level stages and the chained queries only. The translator keys its graph
        correlation on it, so it stays as it is; a CREATE in a UNION branch or a `CALL { }` body is a write
        all the same, and 4.5.1's read_only let both through."""
        if self.is_mutation:
            return True
        branches = [b.get("query") if isinstance(b, dict) else b for b in self.union_queries]
        bodies = [
            clause.inner_query
            for part in self.query_parts
            for clause in part.clauses
            if isinstance(clause, SubqueryCall)
        ]
        return any(q is not None and q.writes for q in branches + bodies + self.subsequent_queries)
