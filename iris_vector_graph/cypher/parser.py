"""
Recursive-Descent Cypher Parser

Translates Cypher query strings into an Abstract Syntax Tree (AST).
Replaces the temporary regex-based implementation.
"""

from typing import List, Optional, Any, Dict
from .lexer import _KEYWORDS, Lexer, Token, TokenType
from . import ast
import copy
import logging
from functools import lru_cache

logger = logging.getLogger(__name__)


class CypherParseError(Exception):
    """Raised when Cypher parsing fails"""

    def __init__(
        self,
        message: str,
        line: int = 0,
        column: int = 0,
        suggestion: Optional[str] = None,
    ):
        self.message = message
        self.line = line
        self.column = column
        self.suggestion = suggestion
        super().__init__(self._format_message())

    def _format_message(self) -> str:
        msg = f"Cypher error at line {self.line}, col {self.column}: {self.message}"
        if self.suggestion:
            msg += f"\nSuggestion: {self.suggestion}"
        return msg


#: `toIntegerOrNull(x)` and the like are the plain conversions, which answer null for a value they cannot convert.
_OR_NULL_FUNCTIONS = {
    "tointegerornull": "tointeger",
    "tofloatornull": "tofloat",
    "tobooleanornull": "toboolean",
    "tostringornull": "tostring",
}


#: Scalar functions with a fixed number of arguments: name -> (fewest, most; None for no limit). From the openCypher
#: manual's function reference. Names not listed are not checked.
_FUNCTION_ARITY = {
    **{n: (1, 1) for n in (
        "abs", "ceil", "floor", "sign", "sqrt", "exp", "log", "log10", "sin", "cos", "tan", "cot", "asin", "acos", "atan",
        "degrees", "radians", "haversin", "isnan", "isinfinite", "tolower", "toupper", "lower", "upper", "reverse", "tostring",
        "tointeger", "tofloat", "toboolean", "size", "length", "head", "last", "tail", "keys", "labels", "type", "id",
        "elementid", "startnode", "endnode", "nodes", "relationships", "properties", "isempty",
    )},
    "atan2": (2, 2), "left": (2, 2), "right": (2, 2), "split": (2, 2), "replace": (3, 3), "substring": (2, 3),
    "range": (2, 3), "coalesce": (1, None), "trim": (1, 1), "ltrim": (1, 2), "rtrim": (1, 2), "btrim": (1, 2),
    "e": (0, 0), "pi": (0, 0), "rand": (0, 0), "timestamp": (0, 0), "randomuuid": (0, 0),
    "tointegerlist": (1, 1), "tofloatlist": (1, 1), "tobooleanlist": (1, 1), "tostringlist": (1, 1),
}


#: the clauses that may follow `CALL p(...) YIELD ...` at the start of a query
_CLAUSE_AFTER_CALL_HEAD = frozenset(
    {
        TokenType.MATCH, TokenType.WITH, TokenType.UNWIND, TokenType.CREATE, TokenType.MERGE, TokenType.SET,
        TokenType.DELETE, TokenType.DETACH, TokenType.REMOVE, TokenType.CALL, TokenType.FOREACH,
    }
)


def _is_non_concatenable_literal(e: Any) -> bool:
    """A number, boolean or map written in the query (also negated): `||` has no meaning for it, and `+` would add."""
    if isinstance(e, ast.FunctionCall) and e.function_name in ("__unary_minus__", "__arith_unary-") and e.arguments:
        return _is_non_concatenable_literal(e.arguments[0])
    if isinstance(e, ast.MapLiteral):
        return True
    return isinstance(e, ast.Literal) and isinstance(e.value, (bool, int, float, dict))


def _with_of_yielded(proc: ast.CypherProcedureCall) -> ast.WithClause:
    """`WITH x, y` over the names a `CALL ... YIELD` binds (the alias of a renamed one), or `WITH *` after `YIELD *`."""
    if proc.yield_star or not proc.yield_items:
        return ast.WithClause(items=[], star=True)
    names = [item[1] if isinstance(item, tuple) else item for item in proc.yield_items]
    return ast.WithClause(items=[ast.ReturnItem(expression=ast.Variable(name)) for name in names])


class Parser:
    """Base Recursive-Descent Parser for Cypher"""

    def __init__(self, lexer: Lexer):
        self.lexer = lexer
        #: whether a pattern being parsed may take a parameter as its whole property map (CREATE only: the TCK makes
        #: it InvalidParameterUse in MATCH and MERGE)
        self._param_maps_ok = False
        #: whether the text has such a pattern (the translator then binds the parameter's map; see
        #: ast.CypherQuery.pattern_param_maps)
        self._pattern_param_maps = False
        #: the conditions the patterns of the MATCH being parsed carry inside their parentheses (`_match_clauses`)
        self._match_inline_preds: List[Any] = []
        self._synthetic_names = 0  # names the parser gives an element that a condition has to refer to
        self._has_path_group = False  # a parenthesised quantified path pattern was parsed
        self._in_path_group = False  # parsing inside one: another is not taken there
        self._dynamic_names = False  # a `$(expr)` label or an `n[expr]` SET or REMOVE target was parsed

    def peek(self) -> Token:
        return self.lexer.peek()

    def eat(self) -> Token:
        return self.lexer.eat()

    def expect(self, kind: TokenType) -> Token:
        tok = self.peek()
        if tok.kind != kind:
            raise CypherParseError(
                f"Expected {kind.value}, got {tok.kind.value if tok.kind.value else tok.kind}",
                line=tok.line,
                column=tok.column,
            )
        return self.eat()

    def matches(self, kind: TokenType) -> bool:
        if self.peek().kind == kind:
            self.eat()
            return True
        return False

    def expect_label(self) -> Token:
        """Accept an IDENTIFIER or any keyword token as a node/rel label.

        In Cypher, keywords like END, ELSE, NULL, etc. are contextual and valid
        as label names. Using expect(IDENTIFIER) would reject them.
        """
        tok = self.peek()
        if tok.kind == TokenType.IDENTIFIER or (
            tok.value and tok.value.replace("_", "").isalnum()
        ):
            return self.eat()
        raise CypherParseError(
            f"Expected IDENTIFIER, got {tok.kind.value if tok.kind.value else tok.kind}",
            line=tok.line,
            column=tok.column,
        )

    def expect_property_key(self) -> Token:
        """The key after a dot (`n.end`, `SET n.limit = 1`, `m {.order}`): an identifier or any word at all.

        openCypher's property key is a schema name, which is a symbolic name or a reserved word, so `n.match` is a
        property read; only a position that needs a variable keeps reserved words out. A number, a string, a
        parameter or punctuation is not a key and gives the same error as before.
        """
        tok = self.peek()
        if tok.kind == TokenType.IDENTIFIER:
            return self.eat()
        if tok.kind.name in _KEYWORDS and tok.value:
            self.eat()
            if tok.kind in (TokenType.STARTS, TokenType.ENDS) and self.peek().kind == TokenType.WITH_KW:
                # `WHERE n.ends WITH n ...`: the lexer joined `ends WITH` into one operator; here it is a key and a
                # WITH clause
                nxt = self.peek()
                self.lexer.tokens[self.lexer.token_index] = Token(
                    TokenType.WITH, nxt.value, nxt.pos, nxt.line, nxt.column
                )
            return tok
        raise CypherParseError(
            f"Expected IDENTIFIER, got {tok.kind.value if tok.kind.value else tok.kind}",
            line=tok.line,
            column=tok.column,
        )

    def _parse_map_projection(self, variable: str) -> ast.MapProjection:
        """`variable {...}` with the opening brace next. Each element is a pair `(key, value)`: `('.k', None)` for a
        property selector `.k`, `('.*', None)` for `.*` (every property), `('k', expr)` for `k: expr`, and
        `('x', Variable('x'))` for the variable selector `x`."""
        self.expect(TokenType.LBRACE)
        keys = []
        while not self.matches(TokenType.RBRACE):
            tok = self.peek()
            if tok.kind == TokenType.DOT:
                self.eat()
                if self.matches(TokenType.STAR):
                    keys.append((".*", None))
                else:
                    keys.append(("." + self.expect_property_key().value, None))
            elif self.lexer.peek_ahead(1).kind == TokenType.COLON and (
                tok.kind == TokenType.IDENTIFIER or tok.kind.name in _KEYWORDS
            ):
                key = self.eat().value
                self.eat()  # the colon
                keys.append((key, self.parse_expression()))
            elif tok.kind == TokenType.IDENTIFIER or tok.kind.name in _KEYWORDS:
                # a keyword-named variable (`WITH 1 AS asc RETURN n {asc}`) is read as the expression `asc` is
                keys.append((self.eat().value, ast.Variable(tok.value)))
            else:
                # a number, a string, the end of the text: a syntax error, not an element (4.6.0: it was left
                # unconsumed and the loop never ended)
                raise CypherParseError(
                    f"Expected a map projection element (.key, .*, key: value or a variable), got "
                    f"{tok.kind.value if tok.kind.value else tok.kind}",
                    line=tok.line,
                    column=tok.column,
                )
            if not self.matches(TokenType.COMMA):
                self.expect(TokenType.RBRACE)
                break
        return ast.MapProjection(variable=variable, keys=keys)

    def expect_identifier_or_keyword(self) -> Token:
        """Accept an IDENTIFIER or any keyword token as an identifier.

        In Cypher, keywords like ROWS, FIRST, SECOND, etc. are contextual and valid
        as variable/alias names in certain positions. Using expect(IDENTIFIER) would reject them.
        """
        tok = self.peek()
        if tok.kind == TokenType.IDENTIFIER:
            return self.eat()
        # Accept any token that looks like it could be a keyword (has a string value)
        # This allows keywords to be used as identifiers in contexts like alias names
        if tok.value and tok.value.replace("_", "").replace("-", "").isalnum():
            return self.eat()
        raise CypherParseError(
            f"Expected IDENTIFIER, got {tok.kind.value if tok.kind.value else tok.kind}",
            line=tok.line,
            column=tok.column,
        )

    def parse_procedure_call(self) -> ast.CypherProcedureCall:
        """Parse CALL proc.name[(args...)] [YIELD item [AS alias], ... [WHERE cond] | YIELD *]"""
        self.expect(TokenType.CALL)

        # Parse dotted procedure name: IDENTIFIER (DOT IDENTIFIER)*
        name_tok = self.expect(TokenType.IDENTIFIER)
        procedure_name = name_tok.value or ""
        while self.peek().kind == TokenType.DOT:
            self.eat()  # consume DOT
            part_tok = self.expect(TokenType.IDENTIFIER)
            procedure_name += "." + (part_tok.value or "")

        # Parse argument list — optional: implicit call has no parentheses at all
        implicit_args = False
        arguments = []
        options: Dict[str, Any] = {}
        if self.peek().kind == TokenType.LPAREN:
            self.eat()  # consume LPAREN
            if self.peek().kind != TokenType.RPAREN:
                while True:
                    # Options map literal as last argument: {key: value, ...}
                    if self.peek().kind == TokenType.LBRACE:
                        self.eat()  # consume LBRACE
                        options = self.parse_map_literal()
                        self.expect(TokenType.RBRACE)
                    else:
                        arguments.append(self.parse_expression())
                    if not self.matches(TokenType.COMMA):
                        break
            self.expect(TokenType.RPAREN)
        else:
            # Implicit call: no parentheses — args come from query parameters
            implicit_args = True

        # Parse YIELD clause: YIELD * | YIELD item [AS alias] [, ...]
        yield_items: List = []
        yield_star = False
        if self.peek().kind == TokenType.YIELD:
            self.eat()  # consume YIELD
            if self.peek().kind == TokenType.STAR:
                self.eat()  # consume *
                yield_star = True
            else:
                while True:
                    tok = self.expect(TokenType.IDENTIFIER)
                    item_name = tok.value or ""
                    if self.peek().kind == TokenType.AS:
                        self.eat()  # consume AS
                        alias_tok = self.expect(TokenType.IDENTIFIER)
                        alias_name = alias_tok.value or ""
                        yield_items.append((item_name, alias_name))
                    else:
                        yield_items.append(item_name)
                    if not self.matches(TokenType.COMMA):
                        break

        # openCypher: a WHERE may follow an explicit list of YIELD items (oC_YieldItems), not `YIELD *` (4.7.0 row 33)
        yield_where = self.parse_where_clause() if yield_items else None

        return ast.CypherProcedureCall(
            procedure_name=procedure_name,
            arguments=arguments,
            yield_items=yield_items,
            yield_star=yield_star,
            implicit_args=implicit_args,
            options=options,
            yield_where=yield_where,
        )

    def _check_optional_call(self, proc: ast.CypherProcedureCall) -> None:
        """`OPTIONAL CALL proc() YIELD x WHERE c`: the WHERE filters the call's rows before the left join, which a
        filter after the join cannot say (it would drop the row the call gave nothing passing for), so it is refused."""
        if proc.optional and proc.yield_where is not None:
            tok = self.peek()
            raise CypherParseError(
                "UnsupportedFeature: OPTIONAL CALL ... YIELD ... WHERE: filter the yielded rows in a WITH or WHERE "
                "after the call, or call the procedure without OPTIONAL",
                tok.line,
                tok.column,
            )

    def parse(self) -> ast.CypherQuery:
        graph_context = None
        if (
            self.peek().kind == TokenType.IDENTIFIER
            and self.peek().value
            and self.peek().value.upper() == "USE"
        ):
            self.eat()
            if (
                self.peek().kind == TokenType.IDENTIFIER
                and self.peek().value
                and self.peek().value.upper() == "GRAPH"
            ):
                self.eat()
            graph_name_tok = self.peek()
            if graph_name_tok.kind == TokenType.STRING_LITERAL:
                graph_context = self.eat().value
            elif graph_name_tok.kind == TokenType.IDENTIFIER:
                graph_context = self.eat().value

        query_parts = []

        optional_head = (
            self.peek().kind == TokenType.IDENTIFIER
            and (self.peek().value or "").upper() == "OPTIONAL"
            and self.lexer.peek_ahead(1).kind == TokenType.CALL
            and self.lexer.peek_ahead(2).kind not in (TokenType.LBRACE, TokenType.LPAREN)
        )
        if optional_head:
            self.eat()  # OPTIONAL: `OPTIONAL CALL proc(...)` opening the query
        if self.peek().kind == TokenType.CALL:
            if self.lexer.peek_ahead(1).kind in (TokenType.LBRACE, TokenType.LPAREN):
                pass  # fall through to normal query_part parsing below
            else:
                proc = self.parse_procedure_call()
                proc.optional = optional_head
                self._check_optional_call(proc)

                while self.peek().kind in _CLAUSE_AFTER_CALL_HEAD or (
                    self.peek().kind == TokenType.IDENTIFIER
                    and self.peek().value
                    and self.peek().value.upper() == "OPTIONAL"
                ):
                    if self.peek().kind == TokenType.WITH:
                        with_clause = self.parse_with_clause()
                        part = self.parse_query_part()
                        if not query_parts:
                            # First WITH after CALL: create a synthetic empty part to hold it
                            query_parts.append(ast.QueryPart(clauses=[]))
                        query_parts[-1].with_clause = with_clause
                        query_parts.append(part)
                    elif (
                        not query_parts
                        and proc.yield_where is None
                        and self.peek().kind in _CLAUSE_AFTER_CALL_HEAD
                        and self.peek().kind != TokenType.MATCH
                    ):
                        # `CALL p() YIELD x SET ...`: every yielded name is in scope for the clause, as in
                        # `CALL p() YIELD x WITH x SET ...`, so it is that query (the translator builds the same
                        # statements for it). A YIELD WHERE becomes the WITH in the translator (yield_where_as_with).
                        query_parts.append(ast.QueryPart(clauses=[], with_clause=_with_of_yielded(proc)))
                        query_parts.append(self.parse_query_part())
                    else:
                        query_parts.append(self.parse_query_part())

                if optional_head and query_parts:
                    tok = self.peek()
                    raise CypherParseError(
                        "UnsupportedFeature: OPTIONAL CALL proc(...) opening a query takes a RETURN straight after "
                        "its YIELD: put the call after a MATCH, UNWIND or WITH to follow it with more clauses",
                        tok.line,
                        tok.column,
                    )
                return_clause = None
                if self.peek().kind == TokenType.RETURN:
                    return_clause = self.parse_return_clause()

                order_by = self.parse_order_by_clause()
                skip = self.parse_skip()
                limit = self.parse_limit()

                union_queries = []
                while self.peek().kind == TokenType.UNION:
                    self.eat()
                    union_all = self.matches(TokenType.ALL)
                    union_queries.append({"query": self._parse_union_branch(), "all": union_all})

                self.expect(TokenType.EOF)

                call_query = ast.CypherQuery(
                    query_parts=query_parts,
                    return_clause=return_clause,
                    order_by_clause=order_by,
                    skip=skip,
                    limit=limit,
                    procedure_call=proc,
                    # This branch dropped `graph_context`, so `USE GRAPH 'A' CALL
                    # ivg.vector.search(...)` parsed the graph and then discarded it.
                    # An unscoped search returns more rows, never an error, so nothing
                    # downstream could notice (spec 227 T071).
                    graph_context=graph_context,
                )
                call_query.union_queries = union_queries
                return call_query

        # Parse first QueryPart (MATCH ...)
        query_parts.append(self.parse_query_part())

        # Parse subsequent stages (WITH ...)
        while self.peek().kind == TokenType.WITH or self._clause_follows_inner_call(query_parts):
            if self.peek().kind != TokenType.WITH:
                # `MATCH (n) CALL p() YIELD x SET ...`: the clause reads every name in scope, as after
                # `... YIELD x WITH * SET ...` (4.8.0: it was parsed as a query of its own, run on the call's first row)
                query_parts[-1].with_clause = ast.WithClause(items=[], star=True, after_call=True)
                query_parts.append(self.parse_query_part())
                continue
            with_clause = self.parse_with_clause()
            # Each WITH starts a new QueryPart
            part = self.parse_query_part()
            # Attached to the stage that just finished
            query_parts[-1].with_clause = with_clause
            query_parts.append(part)

        # Final projection (Optional in Cypher if updating clauses are present)
        return_clause = None
        if self.peek().kind == TokenType.RETURN:
            return_clause = self.parse_return_clause()

        # Optional clauses
        order_by = self.parse_order_by_clause()
        skip = self.parse_skip()
        limit = self.parse_limit()

        union_queries = []
        while self.peek().kind == TokenType.UNION:
            self.eat()
            union_all = self.matches(TokenType.ALL)
            branch = self._parse_union_branch()
            union_queries.append({"query": branch, "all": union_all})

        q = ast.CypherQuery(
            query_parts=query_parts,
            return_clause=return_clause,
            order_by_clause=order_by,
            skip=skip,
            limit=limit,
            graph_context=graph_context,
        )
        q.union_queries = union_queries

        _QUERY_STARTERS = (TokenType.MATCH, TokenType.WITH, TokenType.CALL,
                           TokenType.CREATE, TokenType.MERGE, TokenType.UNWIND)
        while self.peek().kind in _QUERY_STARTERS or (
            self.peek().kind == TokenType.IDENTIFIER
            and self.peek().value
            and self.peek().value.upper() == "OPTIONAL"
        ) or self.peek().kind == TokenType.WHERE or self.peek().kind == TokenType.RETURN:
            if self.peek().kind == TokenType.WHERE:
                self.eat()
                self.parse_expression()
                if self.peek().kind == TokenType.RETURN:
                    ret2 = self.parse_return_clause()
                    ob2 = self.parse_order_by_clause()
                    sk2 = self.parse_skip()
                    li2 = self.parse_limit()
                    if q.return_clause is None:
                        q.return_clause = ret2
                        if q.order_by_clause is None:
                            q.order_by_clause = ob2
                        if q.skip is None:
                            q.skip = sk2
                        if q.limit is None:
                            q.limit = li2
                    else:
                        stub = ast.CypherQuery(query_parts=q.query_parts, return_clause=ret2,
                                              order_by_clause=ob2, skip=sk2, limit=li2)
                        q.subsequent_queries.append(stub)
                continue
            if self.peek().kind == TokenType.RETURN:
                ret2 = self.parse_return_clause()
                ob2 = self.parse_order_by_clause()
                sk2 = self.parse_skip()
                li2 = self.parse_limit()
                if q.return_clause is None:
                    q.return_clause = ret2
                    if q.order_by_clause is None:
                        q.order_by_clause = ob2
                    if q.skip is None:
                        q.skip = sk2
                    if q.limit is None:
                        q.limit = li2
                else:
                    stub = ast.CypherQuery(query_parts=q.query_parts, return_clause=ret2,
                                          order_by_clause=ob2, skip=sk2, limit=li2)
                    q.subsequent_queries.append(stub)
                continue
            subsequent = self.parse()
            q.subsequent_queries.append(subsequent)

        self.expect(TokenType.EOF)
        return q

    def _clause_follows_inner_call(self, query_parts) -> bool:
        """Whether the part just parsed ends in a `CALL p() YIELD ...` that stands after other clauses or a WITH, and
        a clause (not a WITH, RETURN or the end of the query) follows it."""
        last = query_parts[-1]
        if last.procedure_call is None or last.with_clause is not None:
            return False
        tok = self.peek()
        return tok.kind in _CLAUSE_AFTER_CALL_HEAD or (
            tok.kind == TokenType.IDENTIFIER and bool(tok.value) and tok.value.upper() == "OPTIONAL"
        )

    def parse_with_clause(self) -> ast.WithClause:
        self.expect(TokenType.WITH)

        star = False
        distinct = False
        if self.peek().kind == TokenType.STAR:
            self.eat()
            star = True
        else:
            distinct = self.matches(TokenType.DISTINCT)
        items = []

        # `WITH *` alone, or `WITH *, expr AS name` (4.8.0: the star carries every variable in scope; the translator
        # lowers it to those names ahead of the items)
        if not star or self.matches(TokenType.COMMA):
            while True:
                expr = self.parse_expression()
                alias = None
                if self.matches(TokenType.AS):
                    alias = self.expect_identifier_or_keyword().value

                items.append(ast.ReturnItem(expression=expr, alias=alias))

                if not self.matches(TokenType.COMMA):
                    break

        where_clause = self.parse_where_clause()
        order_by = self.parse_order_by_clause()
        skip = self.parse_skip()
        limit = self.parse_limit()

        return ast.WithClause(
            items=items, distinct=distinct, where_clause=where_clause, star=star,
            order_by_clause=order_by, skip=skip, limit=limit
        )

    def parse_query_part(self) -> ast.QueryPart:
        """Parse a single stage of a query (MATCH... UNWIND... WHERE... UPDATE...)"""
        clauses = []

        while True:
            tok = self.peek()
            kind = tok.kind
            if kind == TokenType.MATCH:
                clauses.extend(self._match_clauses(optional=False))
            elif (
                kind == TokenType.IDENTIFIER
                and tok.value
                and tok.value.upper() == "OPTIONAL"
            ):
                self.eat()
                if self.peek().kind == TokenType.MATCH:
                    self.expect(TokenType.MATCH)
                    clauses.extend(self._match_clauses(optional=True))
                elif (
                    self.peek().kind == TokenType.CALL
                    and self.lexer.peek_ahead(1).kind in (TokenType.LBRACE, TokenType.LPAREN)
                ):
                    clauses.append(self.parse_subquery_call(optional=True))
                elif self.peek().kind == TokenType.CALL:
                    part = ast.QueryPart(clauses=clauses)
                    part.procedure_call = self.parse_procedure_call()
                    part.procedure_call.optional = True
                    self._check_optional_call(part.procedure_call)
                    return part
                else:
                    self.expect(TokenType.MATCH)
                    clauses.extend(self._match_clauses(optional=True))
            elif kind == TokenType.UNWIND:
                clauses.append(self.parse_unwind_clause())
            elif kind in (
                TokenType.CREATE,
                TokenType.DELETE,
                TokenType.MERGE,
                TokenType.SET,
                TokenType.REMOVE,
                TokenType.DETACH,
            ):
                clauses.append(self.parse_updating_clause())
            elif kind == TokenType.FOREACH:
                clauses.append(self.parse_foreach_clause())
            elif kind == TokenType.WHERE:
                clauses.append(self.parse_where_clause())
            elif (
                kind == TokenType.CALL
                and self.lexer.peek_ahead(1).kind in (TokenType.LBRACE, TokenType.LPAREN)
            ):
                clauses.append(self.parse_subquery_call())
            elif kind == TokenType.CALL:
                part = ast.QueryPart(clauses=clauses)
                part.procedure_call = self.parse_procedure_call()
                return part
            else:
                break

        return ast.QueryPart(clauses=clauses)

    def parse_match_clause(self, optional: bool = False) -> ast.MatchClause:
        if not optional:
            self.expect(TokenType.MATCH)

        patterns = []
        inline_where: List[Any] = []
        named_paths = []
        while True:
            path_var = None
            if (
                self.peek().kind == TokenType.IDENTIFIER
                and self.lexer.peek_ahead(1).kind == TokenType.EQUALS
            ):
                path_var = self.eat().value
                self.eat()

            if self.peek().kind == TokenType.IDENTIFIER and self.peek().value in (
                "shortestPath",
                "allShortestPaths",
            ):
                fn_name = self.eat().value
                self.expect(TokenType.LPAREN)
                pattern = self.parse_graph_pattern(inline_where)
                self.expect(TokenType.RPAREN)
                is_all = fn_name == "allShortestPaths"
                for rel in pattern.relationships:
                    if rel.variable_length is None:
                        rel.variable_length = ast.VariableLength(
                            min_hops=1,
                            max_hops=5,
                            shortest=not is_all,
                            all_shortest=is_all,
                        )
                    else:
                        rel.variable_length.shortest = not is_all
                        rel.variable_length.all_shortest = is_all
            else:
                pattern = self.parse_graph_pattern(inline_where)

            patterns.append(pattern)

            if path_var:
                named_paths.append(ast.NamedPath(variable=path_var, pattern=pattern))

            if not self.matches(TokenType.COMMA):
                break

        self._match_inline_preds = inline_where
        return ast.MatchClause(
            patterns=patterns, named_paths=named_paths, optional=optional
        )

    def _match_clauses(self, optional: bool) -> List[Any]:
        """A MATCH clause, and the WHERE its patterns' own `WHERE`s make (`MATCH (n:X WHERE n.a > 1)`), joined by AND
        with the WHERE that follows the clause, if any: an element's condition is the clause's condition."""
        clause = self.parse_match_clause(optional=optional)
        preds, self._match_inline_preds = self._match_inline_preds, []
        if not preds:
            return [clause]
        cond = preds[0]
        for more in preds[1:]:
            cond = ast.BooleanExpression(ast.BooleanOperator.AND, [cond, more])
        if self.matches(TokenType.WHERE):
            cond = ast.BooleanExpression(ast.BooleanOperator.AND, [cond, self.parse_expression()])
        return [clause, ast.WhereClause(expression=cond)]

    def _parse_inline_where(self, sink: Optional[list]) -> None:
        """`WHERE <condition>` inside a node or relationship pattern, after its labels and properties."""
        tok = self.eat()
        if sink is None:
            raise CypherParseError(
                "UnsupportedFeature: WHERE inside a pattern is accepted in the patterns of MATCH and OPTIONAL MATCH "
                "only; write the condition in the WHERE of the EXISTS, the comprehension or the CREATE's MATCH",
                tok.line,
                tok.column,
            )
        sink.append(self.parse_expression())

    # --- label expressions: `A&B`, `A|B`, `!A`, `%`, `(...)` ------------------------------------------------------

    def _label_expression_is_extended(self, top_pipe: bool = True) -> bool:
        """True when the label expression that starts at the current `:` uses `&`, `!`, `%` or a parenthesis, which
        the plain `:A:B` and `:A|B` forms do not. Reads the tokens a label expression is made of and stops at the
        first one that is not."""
        extended = False
        depth = 0
        want_operand = True
        i = 0
        while self.lexer.peek_ahead(i).kind == TokenType.COLON:  # the `:` the expression starts at
            i += 1
        while True:
            tok = self.lexer.peek_ahead(i)
            kind = tok.kind
            if want_operand:
                if kind == TokenType.BANG:
                    extended = True
                elif kind == TokenType.PERCENT:
                    extended, want_operand = True, False
                elif kind == TokenType.LPAREN:
                    extended, depth = True, depth + 1
                elif kind == TokenType.IDENTIFIER or (tok.value and tok.value.replace("_", "").isalnum()):
                    want_operand = False
                else:
                    return extended
            else:
                if kind == TokenType.AMPERSAND:
                    extended, want_operand = True, True
                elif kind == TokenType.RPAREN and depth > 0:
                    depth -= 1
                elif kind == TokenType.COLON:
                    want_operand = True
                elif kind == TokenType.PIPE and (depth > 0 or top_pipe):
                    want_operand = True
                else:
                    return extended
            i += 1

    def _parse_label_expression(self, top_pipe: bool = True) -> tuple:
        """`term (| term)*` as a tree of ("name", n), ("any",), ("not", t), ("and", [t...]), ("or", [t...])."""
        terms = [self._parse_label_term()]
        while top_pipe and self.peek().kind == TokenType.PIPE:
            self.eat()
            self.matches(TokenType.COLON)  # `:A|:B`
            terms.append(self._parse_label_term())
        return terms[0] if len(terms) == 1 else ("or", terms)

    def _parse_label_term(self) -> tuple:
        factors = [self._parse_label_factor()]
        while self.peek().kind == TokenType.AMPERSAND:
            self.eat()
            factors.append(self._parse_label_factor())
        return factors[0] if len(factors) == 1 else ("and", factors)

    def _parse_label_factor(self) -> tuple:
        if self.matches(TokenType.BANG):
            return ("not", self._parse_label_factor())
        if self.matches(TokenType.PERCENT):
            return ("any",)
        if self.matches(TokenType.LPAREN):
            inner = self._parse_label_expression()
            self.expect(TokenType.RPAREN)
            return inner
        return ("name", self.expect_label().value or "")

    def _label_predicate(self, tree: tuple, var: str, rel: bool) -> Any:
        """The condition a label expression puts on the element `var`: its labels (a node's) or its type (a
        relationship's)."""
        kind = tree[0]
        if kind == "name":
            if not rel:
                return ast.LabelPredicate(variable=var, label=tree[1])
            return ast.BooleanExpression(
                ast.BooleanOperator.EQUALS,
                [ast.FunctionCall(function_name="type", arguments=[ast.Variable(var)]), ast.Literal(tree[1])],
            )
        if kind == "any":
            if rel:
                return ast.BooleanExpression(
                    ast.BooleanOperator.IS_NOT_NULL,
                    [ast.FunctionCall(function_name="type", arguments=[ast.Variable(var)])],
                )
            labels_of = ast.FunctionCall(
                function_name="size",
                arguments=[ast.FunctionCall(function_name="labels", arguments=[ast.Variable(var)])],
            )
            return ast.BooleanExpression(ast.BooleanOperator.GREATER_THAN, [labels_of, ast.Literal(0)])
        if kind == "not":
            return ast.BooleanExpression(ast.BooleanOperator.NOT, [self._label_predicate(tree[1], var, rel)])
        op = ast.BooleanOperator.AND if kind == "and" else ast.BooleanOperator.OR
        parts = [self._label_predicate(t, var, rel) for t in tree[1]]
        out = parts[0]
        for more in parts[1:]:
            out = ast.BooleanExpression(op, [out, more])
        return out

    def _refuse_label_expression(self, tok: Token, why: str) -> None:
        raise CypherParseError(
            f"UnsupportedFeature: label expression with `&`, `!`, `%` or parentheses {why}; there a pattern takes "
            "plain names (`:A:B`, `:A&B`, `:A|B`), so test the labels with a WHERE",
            tok.line,
            tok.column,
        )

    def _synthetic_name(self) -> str:
        self._synthetic_names += 1
        return f"__ivg_le{self._synthetic_names}"

    def _parse_node_label_expression(self, inline_where: Optional[list]) -> tuple:
        """The `:` part of a node pattern that uses an extended label expression: (labels, labels_or, tree left for
        a condition or None)."""
        tok = self.peek()
        trees = []
        while self.matches(TokenType.COLON):
            trees.append(self._parse_label_expression())
        tree = trees[0] if len(trees) == 1 else ("and", trees)
        if tree[0] == "name":
            return [tree[1]], False, None
        if tree[0] == "or" and all(t[0] == "name" for t in tree[1]):
            return [t[1] for t in tree[1]], True, None
        factors = []
        for t in (tree[1] if tree[0] == "and" else [tree]):
            factors += t[1] if t[0] == "and" else [t]  # `A&B:C` nests one level
        names = [t[1] for t in factors if t[0] == "name"]
        rest = [t for t in factors if t[0] != "name"]
        if not rest:
            return names, False, None
        if inline_where is None:
            self._refuse_label_expression(tok, "is accepted in the patterns of MATCH and OPTIONAL MATCH only")
        return names, False, ("and", rest) if len(rest) > 1 else rest[0]

    # --- the type predicate: `x IS [NOT] :: <type>` ----------------------------------------------------------------

    #: the words that start a type IVG decides, by the name it answers to
    _VALUE_TYPE_NAMES = {
        "INTEGER": "INTEGER", "INT": "INTEGER", "SIGNED": "INTEGER", "FLOAT": "FLOAT", "DOUBLE": "FLOAT",
        "STRING": "STRING", "VARCHAR": "STRING", "BOOLEAN": "BOOLEAN", "BOOL": "BOOLEAN", "LIST": "LIST",
        "ARRAY": "LIST", "MAP": "MAP", "NODE": "NODE", "VERTEX": "NODE", "RELATIONSHIP": "RELATIONSHIP",
        "EDGE": "RELATIONSHIP", "PATH": "PATH", "NULL": "NULL", "ANY": "ANY",
    }
    #: types of the language that IVG keeps no marker for (a date is stored as text)
    _VALUE_TYPE_UNSUPPORTED = frozenset(
        {"DATE", "TIME", "TIMESTAMP", "DATETIME", "LOCAL", "ZONED", "DURATION", "POINT", "VECTOR", "DECIMAL", "DEC",
         "BYTES", "BINARY", "PROPERTY", "NOTHING", "NEVER", "REAL", "SMALLINT", "BIGINT", "UINT"}
    )

    def _type_word(self) -> Optional[str]:
        tok = self.peek()
        if tok.value and tok.value.replace("_", "").isalnum() and not tok.value[0].isdigit():
            return tok.value.upper()
        return None

    def _parse_value_type(self) -> tuple:
        """`T (| T)*` as ("union", [(name, element type or None, not_null)...]); a name is one of
        `_VALUE_TYPE_NAMES`' values."""
        members = [self._parse_value_type_member()]
        while self.peek().kind == TokenType.PIPE and (
            self.lexer.peek_ahead(1).value or ""
        ).upper() in (*self._VALUE_TYPE_NAMES, *self._VALUE_TYPE_UNSUPPORTED):
            self.eat()
            members.append(self._parse_value_type_member())
        return ("union", members)

    def _parse_value_type_member(self) -> tuple:
        tok = self.peek()
        word = self._type_word()
        if word is None:
            raise CypherParseError(f"Expected a value type after `IS ::`, got {tok.value or tok.kind.value}",
                                   tok.line, tok.column)
        if word in self._VALUE_TYPE_UNSUPPORTED:
            raise CypherParseError(
                f"UnsupportedFeature: IS :: {word}: IVG keeps no type marker for dates, times, durations, points, "
                "vectors or decimals (they are stored as text), so it cannot say whether a value is one",
                tok.line, tok.column,
            )
        if word not in self._VALUE_TYPE_NAMES:
            raise CypherParseError(f"Unknown value type `{tok.value}` after `IS ::`", tok.line, tok.column)
        self.eat()
        name = self._VALUE_TYPE_NAMES[word]
        nxt = self._type_word()
        if word == "SIGNED" and nxt in ("INTEGER", "INT"):
            self.eat()
        elif word == "DOUBLE" and nxt == "PRECISION":
            self.eat()
        elif word == "ANY" and nxt in ("VALUE", "PROPERTY"):
            self.eat()
            if nxt == "PROPERTY":
                self.eat()  # ANY PROPERTY VALUE
        element = None
        if name == "LIST" and self.peek().kind == TokenType.LESS_THAN:
            self.eat()
            element = self._parse_value_type()
            self.expect(TokenType.GREATER_THAN)
        not_null = False
        if self.peek().kind == TokenType.NOT and self.lexer.peek_ahead(1).kind == TokenType.NULL:
            self.eat()
            self.eat()
            not_null = True
        return (name, element, not_null)

    def _parse_type_predicate(self, left: Any, negated: bool) -> Any:
        """After `IS [NOT]`, at `::` or `TYPED`: the predicate on `left`."""
        if self.matches(TokenType.COLON):
            self.expect(TokenType.COLON)
        else:
            self.eat()  # TYPED
        spec = self._parse_value_type()
        return ast.FunctionCall(
            function_name="__is_typed__", arguments=[left, ast.Literal(value=spec), ast.Literal(value=negated)]
        )

    # --- dynamic labels `$(expr)` and dynamic property keys `n[expr]` ----------------------------------------------

    def _at_dynamic_label(self) -> bool:
        """At `$(`, `$all(` or `$any(` where a label goes."""
        tok = self.peek()
        return (
            tok.kind == TokenType.PARAMETER
            and (tok.value or "") in ("", "all", "any")
            and self.lexer.peek_ahead(1).kind == TokenType.LPAREN
        )

    def _parse_dynamic_label(self) -> ast.DynamicLabel:
        tok = self.eat()
        self.expect(TokenType.LPAREN)
        if self.peek().kind == TokenType.RPAREN:
            nxt = self.peek()
            raise CypherParseError("A dynamic label `$(...)` needs an expression", nxt.line, nxt.column)
        expression = self.parse_expression()
        self.expect(TokenType.RPAREN)
        self._dynamic_names = True
        return ast.DynamicLabel(expression=expression, mode="any" if tok.value == "any" else "all")

    def _label_or_dynamic(self):
        """A label token, or a `$(expr)` dynamic label."""
        if self._at_dynamic_label():
            return self._parse_dynamic_label()
        return self.expect_label()

    def _dynamic_key_target(self, target: Any) -> Any:
        """`n[expr]` as a SET or REMOVE target (a node or relationship variable and a key): kept as the subscript,
        marked for the translator to bind; any other subscript is left for the target check to refuse."""
        if (
            isinstance(target, ast.SubscriptExpression)
            and isinstance(target.expression, ast.Variable)
            and not target.expression.is_parameter
            and not isinstance(target.index, ast.SliceExpression)
        ):
            self._dynamic_names = True
        return target

    def _parse_subquery_value(self, kind: str, tok: Token) -> Any:
        """`COUNT { [MATCH] pattern [WHERE c] [RETURN ...] }` and `COLLECT { [MATCH] pattern [WHERE c] RETURN x }`, at
        the opening brace (4.8.0): the comprehension over the pattern, which `size(...)` counts and which is itself
        the list COLLECT answers. What a comprehension cannot say (several patterns, a WITH, DISTINCT, an ordering, a
        limit) is refused by name."""

        def refuse(why: str) -> None:
            raise CypherParseError(f"UnsupportedFeature: {kind} {{ }} {why}", tok.line, tok.column)

        self.expect(TokenType.LBRACE)
        if self.peek().kind == TokenType.MATCH:
            self.eat()
        pattern = self.parse_graph_pattern()
        if self.peek().kind == TokenType.COMMA:
            refuse("of several patterns is not supported; use one pattern, or nest the second in a WHERE")
        if not pattern.relationships:
            refuse("of a pattern without a relationship is not supported; count the nodes with MATCH ... RETURN count(n)")
        predicate = None
        if self.matches(TokenType.WHERE):
            predicate = self.parse_expression()
        if self.peek().kind == TokenType.WITH:
            refuse("with a WITH clause is not supported")
        projection = None
        if self.peek().kind == TokenType.RETURN:
            ret = self.parse_return_clause()
            if ret.distinct:
                refuse("with RETURN DISTINCT is not supported: IVG would count duplicates")
            if any(isinstance(i.expression, ast.AggregationFunction) for i in ret.items):
                refuse("with an aggregate in its RETURN is not supported")
            if self.peek().kind == TokenType.ORDER:
                refuse("with ORDER BY is not supported")
            if self.peek().kind == TokenType.SKIP:
                refuse("with SKIP is not supported")
            if self.peek().kind == TokenType.LIMIT:
                refuse("with LIMIT is not supported")
            if kind == "COLLECT":
                if len(ret.items) != 1:
                    refuse("returns one value per match: RETURN takes one expression")
                projection = ret.items[0].expression
        elif kind == "COLLECT":
            refuse("needs a RETURN of the value to collect")
        self.expect(TokenType.RBRACE)
        if kind == "COUNT":
            projection = ast.Literal(value=1)
        comprehension = ast.PatternComprehension(pattern=pattern, predicate=predicate, projection=projection)
        if kind == "COLLECT":
            return comprehension
        return ast.FunctionCall(function_name="size", arguments=[comprehension])

    def _refuse_path_pattern_group(self, tok: Token) -> None:
        raise CypherParseError(
            "UnsupportedFeature: a parenthesised path pattern such as `((a)-[:R]->(b)){1,3}` is taken in the patterns "
            "of MATCH and OPTIONAL MATCH, between two nodes, one group deep; write the relationships out, or a "
            "quantifier on one relationship, `(a)-[:R]->+(b)` or `(a)-[:R]->{1,3}(b)`",
            tok.line,
            tok.column,
        )

    def _apply_quantifier(self, rel: ast.RelationshipPattern) -> ast.RelationshipPattern:
        """A quantifier after a relationship pattern (`->+`, `->*`, `->?`, `->{m,n}`) is the variable-length hop of
        that range: `+` is 1 or more, `*` 0 or more, `?` 0 or 1, `{m,n}` m to n (`{,n}` from 0, `{m,}` and the open
        ends to the same limit `*` has)."""
        tok = self.peek()
        if tok.kind not in (TokenType.PLUS, TokenType.STAR, TokenType.QUESTION, TokenType.LBRACE):
            return rel
        self.eat()
        if tok.kind == TokenType.PLUS:
            low, high = 1, 100
        elif tok.kind == TokenType.STAR:
            low, high = 0, 100
        elif tok.kind == TokenType.QUESTION:
            low, high = 0, 1
        else:
            low, high = self._parse_quantifier_braces(tok)
        if rel.variable_length is not None:
            raise CypherParseError("A relationship takes a quantifier or a `*` range, not both", tok.line, tok.column)
        if high < low:
            # an empty interval (`{3,1}`) matches no path, as `*3..1` does
            rel.types = [ast.EMPTY_INTERVAL_TYPE]
        else:
            rel.variable_length = ast.VariableLength(low, high)
        return rel

    def _parse_quantifier_braces(self, tok: Token) -> tuple:
        """`{m}`, `{m,n}`, `{m,}` and `{,n}`, after the opening brace."""
        low = high = None
        if self.peek().kind == TokenType.INTEGER_LITERAL:
            low = int(self.eat().value)
        if self.matches(TokenType.COMMA):
            if self.peek().kind == TokenType.INTEGER_LITERAL:
                high = int(self.eat().value)
            if low is None and high is None:
                raise CypherParseError("A quantifier `{,}` needs a lower or an upper bound", tok.line, tok.column)
            low = 0 if low is None else low
            high = 100 if high is None else high
        elif low is None:
            raise CypherParseError("A quantifier `{}` needs a number: `{2}`, `{1,3}`, `{2,}` or `{,3}`", tok.line, tok.column)
        else:
            high = low
        self.expect(TokenType.RBRACE)
        return low, high

    def _dotted_name_ahead(self) -> int:
        """How many `.name` pairs follow, when they end in `(`: the rest of a function name with three or more parts
        (`a.b.c(1)`); 0 when what follows is not a call."""
        i = 0
        while self.lexer.peek_ahead(i).kind == TokenType.DOT:
            nxt = self.lexer.peek_ahead(i + 1)
            if not (nxt.kind == TokenType.IDENTIFIER or (nxt.value and nxt.value.replace("_", "").isalnum())):
                return 0
            i += 2
        return i // 2 if i and self.lexer.peek_ahead(i).kind == TokenType.LPAREN else 0

    def parse_unwind_clause(self) -> ast.UnwindClause:
        """Parse UNWIND [1,2,3] AS x"""
        self.expect(TokenType.UNWIND)
        expr = self.parse_expression()
        self.expect(TokenType.AS)
        alias_tok = self.expect_identifier_or_keyword()
        alias = alias_tok.value
        if alias is None:
            raise CypherParseError(
                "Expected alias for UNWIND",
                line=alias_tok.line,
                column=alias_tok.column,
            )
        return ast.UnwindClause(expression=expr, alias=alias)

    def parse_subquery_call(self, optional: bool = False) -> ast.SubqueryCall:
        self.expect(TokenType.CALL)
        scoped, import_all = False, False
        import_variables: list = []
        if self.peek().kind == TokenType.LPAREN:
            scoped = True
            self.eat()
            if self.matches(TokenType.STAR):
                import_all = True
            elif self.peek().kind != TokenType.RPAREN:
                while True:
                    var_tok = self.expect(TokenType.IDENTIFIER)
                    if var_tok.value:
                        import_variables.append(var_tok.value)
                    if not self.matches(TokenType.COMMA):
                        break
            self.expect(TokenType.RPAREN)
        self.expect(TokenType.LBRACE)

        if scoped and self.peek().kind == TokenType.WITH:
            # `CALL (n) { WITH n ... }`: a first WITH that only repeats the imports is what the old form's import is
            at = self.lexer.token_index
            first = self.parse_with_clause()
            repeats = (
                not first.star and not first.distinct and first.where_clause is None and not first.order_by_clause
                and first.skip is None and first.limit is None
                and all(isinstance(i.expression, ast.Variable) and not i.expression.is_parameter and i.alias is None
                        and i.expression.name in import_variables for i in first.items)
            )
            if not repeats:
                self.lexer.token_index = at  # a WITH that computes: part of the body
        elif self.peek().kind == TokenType.WITH:
            self.eat()
            while True:
                var_tok = self.expect(TokenType.IDENTIFIER)
                if var_tok.value:
                    import_variables.append(var_tok.value)
                if not self.matches(TokenType.COMMA):
                    break

        inner_parts = [self.parse_query_part()]

        while self.peek().kind == TokenType.WITH:
            with_clause = self.parse_with_clause()
            part = self.parse_query_part()
            inner_parts[-1].with_clause = with_clause
            inner_parts.append(part)

        inner_return = None
        if self.peek().kind == TokenType.RETURN:
            inner_return = self.parse_return_clause()

        has_updating = any(
            isinstance(c, (ast.UpdatingClause, ast.ForeachClause))
            for part in inner_parts
            for c in part.clauses
        )

        if inner_return is None and not has_updating:
            tok = self.peek()
            raise CypherParseError(
                "Subquery must contain a RETURN clause",
                line=tok.line,
                column=tok.column,
            )

        self.expect(TokenType.RBRACE)

        inner_query = ast.CypherQuery(
            query_parts=inner_parts,
            return_clause=inner_return,
        )

        in_transactions = False
        batch_size = None
        if self.peek().kind == TokenType.IN:
            self.eat()
            if self.peek().kind == TokenType.TRANSACTIONS:
                self.eat()
                in_transactions = True
                if (
                    self.peek().kind == TokenType.IDENTIFIER
                    and self.peek().value
                    and self.peek().value.upper() == "OF"
                ):
                    self.eat()
                    size_tok = self.expect(TokenType.INTEGER_LITERAL)
                    batch_size = int(size_tok.value) if size_tok.value else None
                    if self.peek().kind == TokenType.ROWS:
                        self.eat()

        return ast.SubqueryCall(
            inner_query=inner_query,
            import_variables=import_variables,
            in_transactions=in_transactions,
            transactions_batch_size=batch_size,
            scoped=scoped,
            import_all=import_all,
            optional=optional,
        )

    def parse_case_expression(self) -> ast.CaseExpression:
        self.expect(TokenType.CASE)
        test_expr = None
        if self.peek().kind not in (TokenType.WHEN, TokenType.EOF):
            test_expr = self.parse_expression()
        when_clauses = []
        while self.peek().kind == TokenType.WHEN:
            self.eat()
            condition = self.parse_expression()
            self.expect(TokenType.THEN)
            result = self.parse_expression()
            when_clauses.append(ast.CaseWhenClause(condition=condition, result=result))
        else_result = None
        if self.peek().kind == TokenType.ELSE:
            self.eat()
            else_result = self.parse_expression()
        self.expect(TokenType.END)
        return ast.CaseExpression(
            when_clauses=when_clauses,
            else_result=else_result,
            test_expression=test_expr,
        )

    def _is_pattern_predicate_start(self) -> bool:
        """Return True if current position starts a pattern predicate like (n)-[]->().

        Pattern predicates in WHERE clauses look like:
          (n)-[r]->() or (n)-->() or (n)<-[]-() or (n)-[]-()
        Distinguished from parenthesized expressions by the presence of a
        relationship indicator (-[ or --> or <-) after the closing ) of the node.
        """
        tokens = self.lexer.tokens
        i = self.lexer.token_index
        if i >= len(tokens) or tokens[i].kind != TokenType.LPAREN:
            return False
        # Scan past the node pattern (...)
        depth = 0
        j = i
        _expr_only_tokens = frozenset({
            TokenType.NOT, TokenType.AND, TokenType.OR, TokenType.XOR,
            TokenType.TRUE, TokenType.FALSE, TokenType.NULL, TokenType.CASE,
            TokenType.EQUALS, TokenType.NOT_EQUALS,
            TokenType.LESS_THAN, TokenType.LESS_THAN_OR_EQUAL,
            TokenType.GREATER_THAN, TokenType.GREATER_THAN_OR_EQUAL,
        })
        while j < len(tokens):
            t = tokens[j]
            if t.kind == TokenType.LPAREN:
                depth += 1
            elif t.kind == TokenType.RPAREN:
                depth -= 1
                if depth == 0:
                    j += 1
                    break
            elif depth == 1 and t.kind == TokenType.DOT:
                # Property access inside the paren — this is an expression like (a.x + 1)
                return False
            elif depth == 1 and t.kind in (TokenType.PLUS, TokenType.SLASH,
                                            TokenType.STAR, TokenType.PERCENT,
                                            TokenType.CARET, TokenType.MINUS):
                return False
            elif t.kind in _expr_only_tokens:
                # Boolean/comparison operators can't appear in a node pattern at any depth
                return False
            j += 1
        else:
            return False
        # After the closing ), check for relationship indicators
        # Skip whitespace (already handled by lexer)
        if j >= len(tokens):
            return False
        nxt = tokens[j]
        # Pattern continuations: - (for -[]-> or --> or ---) or <- (for <-[]-  or <--)
        return nxt.kind in (TokenType.MINUS, TokenType.LESS_THAN, TokenType.ARROW_LEFT)

    def _is_pattern_comprehension_start(self) -> bool:
        i = self.lexer.token_index
        tokens = self.lexer.tokens
        if i >= len(tokens) or tokens[i].kind != TokenType.LPAREN:
            return False
        depth = 0
        j = i
        while j < len(tokens):
            t = tokens[j]
            if t.kind == TokenType.LPAREN:
                depth += 1
            elif t.kind == TokenType.RPAREN:
                depth -= 1
                if depth == 0:
                    break
            elif depth >= 1 and t.kind == TokenType.DOT:
                return False
            elif depth >= 1 and t.kind in (TokenType.PLUS, TokenType.MINUS,
                                            TokenType.STAR, TokenType.SLASH):
                return False
            j += 1
        else:
            return False
        # A pattern comprehension holds a relationship pattern, so the node's closing parenthesis is followed by a
        # `-` or a `<`. Anything else (`[(1), 2]`, `[(n).a]`, `[(s)]`) is a list whose first item is parenthesised.
        nxt = tokens[j + 1] if j + 1 < len(tokens) else None
        return nxt is not None and nxt.kind in (TokenType.MINUS, TokenType.LESS_THAN, TokenType.ARROW_LEFT)

    def _parse_union_branch(self) -> ast.CypherQuery:
        # `USE GRAPH` prefixes the whole query. The translator rebuilds every branch
        # without a graph context, so a branch-level one that parsed would scope
        # nothing and read as though it did.
        tok = self.peek()
        if (
            tok.kind == TokenType.IDENTIFIER
            and tok.value
            and tok.value.upper() == "USE"
            and self.lexer.peek_ahead(1).kind == TokenType.IDENTIFIER
            and (self.lexer.peek_ahead(1).value or "").upper() == "GRAPH"
        ):
            raise CypherParseError(
                "USE GRAPH is only allowed at the start of a query and applies "
                "to every UNION branch, not to one branch",
                line=tok.line,
                column=tok.column,
            )

        parts = []
        # Every pass must consume a token or leave the loop. `parse_query_part` returns
        # an empty part, consuming nothing, on any token it does not know (WITH, `)`,
        # ORDER...); looping on that grew `parts` without bound.
        while True:
            if self.peek().kind == TokenType.WITH:
                with_clause = self.parse_with_clause()
                if not parts:
                    # A branch opening with WITH: an empty part holds it, as in parse().
                    parts.append(ast.QueryPart(clauses=[]))
                parts[-1].with_clause = with_clause
                parts.append(self.parse_query_part())
                continue
            part = self.parse_query_part()
            if not part.clauses and part.procedure_call is None:
                break
            parts.append(part)
        ret = None
        skip_val = None
        limit_val = None
        if self.peek().kind == TokenType.RETURN:
            ret = self.parse_return_clause()
            skip_val = self.parse_skip()
            limit_val = self.parse_limit()
        if not parts and ret is None:
            tok = self.peek()
            raise CypherParseError(
                "Expected a query after UNION, got "
                f"{tok.kind.value if tok.kind.value else tok.kind}",
                line=tok.line,
                column=tok.column,
            )
        proc = None
        if (
            len(parts) == 1
            and parts[0].procedure_call is not None
            and not parts[0].clauses
            and parts[0].with_clause is None
        ):
            # a branch that is `CALL p() YIELD ...` and a RETURN is the query that opens with the call (the form the
            # translator reads its rows in; as a clause of its own the branch had no FROM, SQLCODE -30)
            proc, parts = parts[0].procedure_call, []
        q = ast.CypherQuery(query_parts=parts, return_clause=ret, procedure_call=proc)
        q.union_queries = []
        q.skip = skip_val
        q.limit = limit_val
        return q

    def parse_foreach_clause(self) -> ast.ForeachClause:
        self.expect(TokenType.FOREACH)
        self.expect(TokenType.LPAREN)
        var_tok = self.expect(TokenType.IDENTIFIER)
        var_name = var_tok.value
        self.expect(TokenType.IN)
        source = self.parse_expression()
        self.expect(TokenType.PIPE)
        update_clauses = []
        while self.peek().kind in (
            TokenType.CREATE,
            TokenType.DELETE,
            TokenType.MERGE,
            TokenType.SET,
            TokenType.REMOVE,
            TokenType.DETACH,
            TokenType.FOREACH,
        ):
            if self.peek().kind == TokenType.FOREACH:
                update_clauses.append(self.parse_foreach_clause())
            else:
                update_clauses.append(self.parse_updating_clause())
        self.expect(TokenType.RPAREN)
        return ast.ForeachClause(
            variable=var_name, source=source, update_clauses=update_clauses
        )

    def parse_updating_clause(self) -> ast.UpdatingClause:
        """Parse CREATE, MERGE, DELETE, SET, REMOVE"""
        kind = self.peek().kind
        if kind == TokenType.CREATE:
            return self.parse_create_clause()
        if kind in (TokenType.DELETE, TokenType.DETACH):
            return self.parse_delete_clause()
        if kind == TokenType.MERGE:
            return self.parse_merge_clause()
        if kind == TokenType.SET:
            return self.parse_set_clause()
        if kind == TokenType.REMOVE:
            return self.parse_remove_clause()
        raise CypherParseError(f"Unexpected token {kind} in updating clause")

    def parse_create_clause(self) -> ast.CreateClause:
        self.expect(TokenType.CREATE)
        outer, self._param_maps_ok = self._param_maps_ok, True
        patterns = []
        named_paths = []
        try:
            while True:
                # `CREATE p = (a)-[:T]->(b)`: a name and `=` before the pattern bind the path
                path_var = None
                if self.peek().kind == TokenType.IDENTIFIER and self.lexer.peek_ahead(1).kind == TokenType.EQUALS:
                    path_var = self.eat().value
                    self.eat()
                pattern = self.parse_graph_pattern()
                patterns.append(pattern)
                if path_var:
                    named_paths.append(ast.NamedPath(variable=path_var, pattern=pattern))
                if not self.matches(TokenType.COMMA):
                    break
        finally:
            self._param_maps_ok = outer
        return ast.CreateClause(patterns=patterns, named_paths=named_paths)

    def _parse_pattern_param(self) -> str:
        """`$name` as the whole property map of a pattern (`CREATE (n:L $props)`); the name."""
        tok = self.expect(TokenType.PARAMETER)
        if not self._param_maps_ok:
            raise CypherParseError(
                "InvalidParameterUse: a parameter cannot be the property map of a MATCH or MERGE pattern "
                "(write the keys: `{id: $id}`)",
                line=tok.line,
                column=tok.column,
            )
        if not tok.value:
            raise CypherParseError("Expected a parameter name after $", line=tok.line, column=tok.column)
        self._pattern_param_maps = True
        return tok.value

    def parse_delete_clause(self) -> ast.DeleteClause:
        detach = self.matches(TokenType.DETACH)
        self.expect(TokenType.DELETE)
        # An expression, not just a variable: `DELETE friends[$i]`, `DELETE m.key`
        # (Delete5). The translator rejects what is not a node, relationship or path.
        exprs = []
        while True:
            exprs.append(self.parse_expression())
            if not self.matches(TokenType.COMMA):
                break
        return ast.DeleteClause(expressions=exprs, detach=detach)

    def parse_merge_clause(self) -> ast.MergeClause:
        self.expect(TokenType.MERGE)
        path_var = None
        if (
            self.peek().kind == TokenType.IDENTIFIER
            and self.lexer.peek_ahead(1).kind == TokenType.EQUALS
        ):
            path_var = self.eat().value
            self.eat()
        pattern = self.parse_graph_pattern()

        on_create = None
        on_match = None

        while self.peek().kind == TokenType.ON:
            self.eat()  # ON
            # action_type can be CREATE or MATCH keyword
            action_tok = self.eat()
            action_type = (
                action_tok.kind.value.upper()
                if action_tok.kind in (TokenType.CREATE, TokenType.MATCH)
                else ""
            )
            if not action_type:
                raise CypherParseError(
                    f"Expected CREATE or MATCH after ON, got {action_tok.kind}"
                )

            self.expect(TokenType.SET)
            items = self.parse_set_items()
            # Convert list of SetItem to list of UpdateItem for typing
            action = ast.MergeAction(items=list(items))
            if action_type == "CREATE":
                on_create = action
            elif action_type == "MATCH":
                on_match = action

        return ast.MergeClause(
            pattern=pattern, on_create=on_create, on_match=on_match, path_variable=path_var
        )

    def parse_set_clause(self) -> ast.SetClause:
        self.expect(TokenType.SET)
        return ast.SetClause(items=self.parse_set_items())

    def parse_set_items(self) -> List[ast.SetItem]:
        items = []
        while True:
            target = self.parse_power_expression()
            # (n).prop is parsed as PropertyAccessExpression(Variable, prop) — normalize to PropertyReference
            if (
                isinstance(target, ast.PropertyAccessExpression)
                and isinstance(target.expression, ast.Variable)
            ):
                target = ast.PropertyReference(
                    variable=target.expression.name,
                    property_name=target.property_name,
                )
            target = self._dynamic_key_target(target)
            if not isinstance(target, (ast.PropertyReference, ast.Variable, ast.SubscriptExpression)):
                raise CypherParseError(
                    "SET target must be property reference or variable"
                )

            if self.matches(TokenType.EQUALS):
                value = self.parse_expression()
                items.append(ast.SetItem(expression=target, value=value))
            elif self.peek().kind == TokenType.PLUS_EQUAL:
                self.eat()
                value = self.parse_expression()
                items.append(ast.SetItem(expression=target, value=value, merge=True))
            elif self.matches(TokenType.COLON):
                if isinstance(target, ast.SubscriptExpression):
                    raise CypherParseError("A label is set on a variable: `SET n:L`, not on `n[...]`")
                # SET n:Label1:Label2:... — collect all colon-separated labels
                labels = []
                label_tok = self._label_or_dynamic()
                labels.append(label_tok if isinstance(label_tok, ast.DynamicLabel) else (label_tok.value or ""))
                while self.peek().kind == TokenType.COLON:
                    self.eat()
                    label_tok = self._label_or_dynamic()
                    labels.append(label_tok if isinstance(label_tok, ast.DynamicLabel) else (label_tok.value or ""))
                items.append(ast.SetItem(expression=target, value=labels))
            else:
                raise CypherParseError("Expected '=' or ':' in SET item")

            if not self.matches(TokenType.COMMA):
                break
        return items

    def parse_remove_clause(self) -> ast.RemoveClause:
        self.expect(TokenType.REMOVE)
        items = []
        while True:
            target = self.parse_power_expression()
            # (n).prop normalized to PropertyReference
            if (
                isinstance(target, ast.PropertyAccessExpression)
                and isinstance(target.expression, ast.Variable)
            ):
                target = ast.PropertyReference(
                    variable=target.expression.name,
                    property_name=target.property_name,
                )
            target = self._dynamic_key_target(target)
            if not isinstance(target, (ast.PropertyReference, ast.Variable, ast.SubscriptExpression)):
                raise CypherParseError(
                    "REMOVE target must be property reference or variable"
                )
            if isinstance(target, ast.Variable) and self.peek().kind == TokenType.COLON:
                self.eat()
                label_tok = self._label_or_dynamic()
                # Collect additional colon-separated labels (REMOVE n:Foo:Bar)
                labels = [label_tok if isinstance(label_tok, ast.DynamicLabel) else (label_tok.value or "")]
                while self.peek().kind == TokenType.COLON:
                    self.eat()
                    extra_tok = self._label_or_dynamic()
                    labels.append(extra_tok if isinstance(extra_tok, ast.DynamicLabel) else (extra_tok.value or ""))
                items.append(ast.RemoveItem(expression=target, label=labels))
            else:
                items.append(ast.RemoveItem(expression=target))
            if not self.matches(TokenType.COMMA):
                break
        return ast.RemoveClause(items=items)

    def last_token_value(self) -> str:
        # Helper to get value of token just consumed
        return self.lexer.tokens[self.lexer.token_index - 1].value or ""

    def parse_graph_pattern(self, inline_where: Optional[list] = None) -> ast.GraphPattern:
        """Parse a full graph pattern (node)-[rel]->(node). `inline_where` collects the conditions written inside the
        parentheses and brackets (a MATCH passes one); a pattern anywhere else refuses them."""
        nodes = []
        relationships = []

        # A parenthesised quantified path pattern is taken in the patterns of MATCH and OPTIONAL MATCH (the callers
        # that pass `inline_where`), where it is lowered once the query is parsed (cypher.quantified_paths)
        groups = inline_where is not None and not self._in_path_group
        if groups and self._at_path_group():
            nodes.append(ast.NodePattern())  # the node before a group that opens the pattern
        else:
            nodes.append(self.parse_node_pattern(inline_where))

        while True:
            if self.peek().kind in (TokenType.MINUS, TokenType.ARROW_LEFT):
                relationships.append(self._apply_quantifier(self.parse_relationship_pattern(inline_where)))
                nodes.append(self.parse_node_pattern(inline_where))
            elif groups and self._at_path_group():
                relationships.append(self._parse_path_group())
                # the node after the group; the pattern's own end, or a relationship, stands on an anonymous one
                if self.peek().kind == TokenType.LPAREN and not self._at_path_group():
                    nodes.append(self.parse_node_pattern(inline_where))
                else:
                    nodes.append(ast.NodePattern())
            else:
                break
        if self.peek().kind == TokenType.LPAREN:
            self._refuse_path_pattern_group(self.peek())

        return ast.GraphPattern(nodes=nodes, relationships=relationships)

    def _at_path_group(self) -> bool:
        """At `(` that opens a parenthesised path pattern: `((a)-...` or `(-[:R]->...`, not a node pattern."""
        return self.peek().kind == TokenType.LPAREN and self.lexer.peek_ahead(1).kind in (
            TokenType.LPAREN,
            TokenType.MINUS,
            TokenType.ARROW_LEFT,
        )

    def _parse_path_group(self) -> ast.PathGroup:
        """`( [(a)] -[:R]->(b) ... [WHERE c] ) quantifier`, at the opening parenthesis. Without a quantifier the
        group repeats once (`{1}`)."""
        open_tok = self.expect(TokenType.LPAREN)
        self._in_path_group = True
        try:
            where: list = []
            nodes: list = []
            rels: list = []
            if self.peek().kind == TokenType.LPAREN:
                nodes.append(self.parse_node_pattern(where))
            else:
                nodes.append(ast.NodePattern())  # `(-[:R]->(b)){2}`: the node the group starts at is the one before it
            while self.peek().kind in (TokenType.MINUS, TokenType.ARROW_LEFT):
                rel = self.parse_relationship_pattern(where)
                if rel.variable_length is not None or rel.types and any(isinstance(t, ast.DynamicLabel) for t in rel.types):
                    raise CypherParseError(
                        "UnsupportedFeature: a `*` range or a dynamic type on a relationship inside a parenthesised "
                        "path pattern; the group's own quantifier repeats it",
                        open_tok.line,
                        open_tok.column,
                    )
                rels.append(rel)
                nodes.append(self.parse_node_pattern(where))
            if not rels:
                raise CypherParseError(
                    "A parenthesised path pattern holds at least one relationship: `((a)-[:R]->(b)){1,3}`",
                    open_tok.line,
                    open_tok.column,
                )
            if self.matches(TokenType.WHERE):
                where.append(self.parse_expression())
            if self.peek().kind != TokenType.RPAREN:
                tok = self.peek()
                raise CypherParseError(
                    "A parenthesised path pattern ends with a node, `((a)-[:R]->(b))`", tok.line, tok.column
                )
        finally:
            self._in_path_group = False
        self.expect(TokenType.RPAREN)
        low, high = 1, 1
        tok = self.peek()
        if tok.kind in (TokenType.PLUS, TokenType.STAR, TokenType.QUESTION, TokenType.LBRACE):
            self.eat()
            if tok.kind == TokenType.PLUS:
                low, high = 1, 100
            elif tok.kind == TokenType.STAR:
                low, high = 0, 100
            elif tok.kind == TokenType.QUESTION:
                low, high = 0, 1
            else:
                low, high = self._parse_quantifier_braces(tok)
        cond = None
        for c in where:
            cond = c if cond is None else ast.BooleanExpression(ast.BooleanOperator.AND, [cond, c])
        self._has_path_group = True
        return ast.PathGroup(
            pattern=ast.GraphPattern(nodes=nodes, relationships=rels),
            low=low,
            high=high,
            where=cond,
            line=open_tok.line,
            column=open_tok.column,
        )

    def parse_node_pattern(self, inline_where: Optional[list] = None) -> ast.NodePattern:
        """Parse (variable:Label {props})"""
        self.expect(TokenType.LPAREN)
        if self.peek().kind == TokenType.LPAREN:
            self._refuse_path_pattern_group(self.peek())

        var = None
        if self.peek().kind == TokenType.IDENTIFIER:
            var = self.eat().value

        labels = []
        labels_or = False
        label_tree = None
        mark = len(inline_where) if inline_where is not None else 0
        if self.peek().kind == TokenType.COLON and self._label_expression_is_extended():
            labels, labels_or, label_tree = self._parse_node_label_expression(inline_where)
            if label_tree is not None and var is None:
                var = self._synthetic_name()
        while self.matches(TokenType.COLON):
            if self._at_dynamic_label():
                labels.append(self._parse_dynamic_label())
                continue
            label_tok = self.expect_label()
            if label_tok.value:
                labels.append(label_tok.value)
            while self.peek().kind == TokenType.PIPE or (
                self.peek().kind == TokenType.IDENTIFIER
                and self.peek().value == "|"
            ):
                self.eat()
                labels_or = True
                alt_tok = self.expect_label()
                if alt_tok.value:
                    labels.append(alt_tok.value)

        props = {}
        has_map = False
        props_param = None
        if self.peek().kind == TokenType.PARAMETER:
            has_map = True
            props_param = self._parse_pattern_param()
        elif self.matches(TokenType.LBRACE):
            has_map = True
            props = self.parse_map_literal()
            self.expect(TokenType.RBRACE)

        if self.peek().kind == TokenType.WHERE and self.lexer.peek_ahead(1).kind != TokenType.RPAREN:
            self._parse_inline_where(inline_where)  # `(where)` is a reserved word where a name was expected, not this
        if label_tree is not None:
            inline_where.insert(mark, self._label_predicate(label_tree, var, rel=False))
        self.expect(TokenType.RPAREN)
        return ast.NodePattern(
            variable=var,
            labels=labels,
            properties=props,
            labels_or=labels_or,
            has_property_map=has_map,
            properties_param=props_param,
        )

    def parse_relationship_pattern(self, inline_where: Optional[list] = None) -> ast.RelationshipPattern:
        """Parse -[r:TYPE]-> or <-[r:TYPE]- or -[r:TYPE]- or --> or <-- or --

        Supports both explicit brackets -[r:TYPE]-> and anonymous relationships:
        - --> : outgoing anonymous (equivalent to -[]->)
        - <-- : incoming anonymous (equivalent to <-[]-)
        - -- : both anonymous (equivalent to -[]-)
        """
        direction = ast.Direction.BOTH

        if self.matches(TokenType.ARROW_LEFT):
            # <-[...]-  or <-- (anonymous incoming) or <--> (anonymous bidirected)
            # Lexer tokenizes <-- as ARROW_LEFT + MINUS, and <--> as ARROW_LEFT + ARROW_RIGHT.
            direction = ast.Direction.INCOMING
            if self.peek().kind == TokenType.ARROW_RIGHT:
                # <--> bidirectional anonymous relationship (lexer: ARROW_LEFT + ARROW_RIGHT)
                self.eat()  # consume ->
                return ast.RelationshipPattern(
                    variable=None,
                    types=[],
                    direction=ast.Direction.BOTH,
                    properties={},
                    variable_length=None,
                )
            elif self.peek().kind == TokenType.MINUS:
                # Consume the second MINUS
                self.eat()
                # Now check if it's <-- (anonymous) or <-[...-
                if self.peek().kind == TokenType.LBRACKET:
                    # <-[...] — has brackets, proceed with bracket parsing
                    pass
                else:
                    # <-- anonymous relationship (completed)
                    return ast.RelationshipPattern(
                        variable=None,
                        types=[],
                        direction=ast.Direction.INCOMING,
                        properties={},
                        variable_length=None,
                    )
            else:
                # Expected <-[ for explicit bracket syntax
                self.expect(TokenType.LBRACKET)
        else:
            self.expect(TokenType.MINUS)
            if self.matches(TokenType.LBRACKET):
                # -[...] pattern (explicit bracket)
                pass
            else:
                # Check what comes after the first MINUS
                if self.peek().kind == TokenType.ARROW_RIGHT:
                    # --> outgoing anonymous (MINUS already consumed, see ARROW_RIGHT)
                    self.eat()  # consume the ARROW_RIGHT
                    return ast.RelationshipPattern(
                        variable=None,
                        types=[],
                        direction=ast.Direction.OUTGOING,
                        properties={},
                        variable_length=None,
                    )
                elif self.peek().kind == TokenType.MINUS:
                    # -- both anonymous
                    self.eat()  # consume second MINUS
                    return ast.RelationshipPattern(
                        variable=None,
                        types=[],
                        direction=ast.Direction.BOTH,
                        properties={},
                        variable_length=None,
                    )
                else:
                    tok = self.peek()
                    raise CypherParseError("Expected '[' after '-'", tok.line, tok.column)

        # Inside brackets [...] — parse variable, types, variable_length, properties
        var = None
        if self.peek().kind == TokenType.IDENTIFIER:
            var = self.eat().value

        types = []
        type_tree = None
        type_tok0 = self.peek()
        mark = len(inline_where) if inline_where is not None else 0
        if self.peek().kind == TokenType.COLON and self._label_expression_is_extended():
            self.eat()
            tree = self._parse_label_expression()
            if tree[0] == "name":
                types = [tree[1]]
            elif tree[0] == "or" and all(t[0] == "name" for t in tree[1]):
                types = [t[1] for t in tree[1]]
            elif tree[0] == "any":
                types = []
            else:
                type_tree = tree
                if inline_where is None:
                    self._refuse_label_expression(
                        type_tok0, "is accepted in the patterns of MATCH and OPTIONAL MATCH only"
                    )
                if var is None:
                    var = self._synthetic_name()
        elif self.matches(TokenType.COLON):
            if self._at_dynamic_label():
                types.append(self._parse_dynamic_label())
                type_tok = None
            else:
                type_tok = self.expect_label()
            if type_tok is not None and type_tok.value:
                types.append(type_tok.value)
            while type_tok is not None and self.matches(TokenType.PIPE):
                self.matches(TokenType.COLON)  # optional colon after pipe: [:T|:U] or [:T|U]
                next_type_tok = self.expect_label()
                if next_type_tok.value:
                    types.append(next_type_tok.value)

        # Optional variable length *1..3
        # The lexer may tokenize "1..2" as INTEGER_LITERAL(1) DOT FLOAT_LITERAL(.2)
        # because ".2" looks like a float.  We handle that by extracting the integer
        # from the FLOAT_LITERAL token when it starts with '.'.
        var_len = None
        if self.matches(TokenType.STAR):
            min_h = 1
            max_h = 100
            if self.peek().kind == TokenType.INTEGER_LITERAL:
                min_tok = self.eat()
                if min_tok.value:
                    min_h = int(min_tok.value)
                if self.peek().kind == TokenType.DOT:
                    self.eat()
                    # Next token might be FLOAT_LITERAL '.N' (lexer consumed second dot+digit)
                    # or DOT followed by INTEGER_LITERAL (or nothing for unbounded *N..).
                    if self.peek().kind == TokenType.FLOAT_LITERAL and self.peek().value.startswith('.'):
                        # e.g. *1..3 tokenized as INTEGER(1) DOT FLOAT(.3)
                        max_tok = self.eat()
                        max_h = int(float(max_tok.value.lstrip('.')))
                    elif self.peek().kind == TokenType.DOT:
                        # Second DOT: *N.. (unbounded upper) or *N..M
                        self.eat()
                        if self.peek().kind == TokenType.INTEGER_LITERAL:
                            max_tok = self.eat()
                            if max_tok.value:
                                max_h = int(max_tok.value)
                        # else: *N.. with no upper bound — keep max_h = default (10)
                    elif self.peek().kind == TokenType.INTEGER_LITERAL:
                        # e.g. *1.2 treated as *1..2 where lexer split differently
                        max_tok = self.eat()
                        if max_tok.value:
                            max_h = int(max_tok.value)
                    # else: single DOT with no second DOT and no integer → treat as exact *N
                else:
                    max_h = min_h
            elif self.peek().kind == TokenType.DOT:
                self.eat()
                if self.peek().kind == TokenType.FLOAT_LITERAL and self.peek().value.startswith('.'):
                    # e.g. *..3 tokenized as DOT FLOAT(.3) — strip leading '.' before int parse
                    max_tok = self.eat()
                    max_h = int(max_tok.value.lstrip('.'))
                elif self.peek().kind == TokenType.DOT:
                    # Second DOT: *.. (unbounded) or *..M
                    self.eat()
                    if self.peek().kind == TokenType.INTEGER_LITERAL:
                        max_tok = self.eat()
                        if max_tok.value:
                            max_h = int(max_tok.value)
                    # else: *.. with no upper bound — keep max_h = default (10)
                elif self.peek().kind == TokenType.INTEGER_LITERAL:
                    max_tok = self.eat()
                    if max_tok.value:
                        max_h = int(max_tok.value)
                # else: single dot with no number — treat as plain * (unbounded)
            if max_h < min_h:
                # An empty interval (`*2..1`, `*..0`) matches no path (Match5 [11]-[13]):
                # one hop of a type no edge carries.
                types = [ast.EMPTY_INTERVAL_TYPE]
            else:
                var_len = ast.VariableLength(min_h, max_h)

        props = {}
        props_param = None
        if self.peek().kind == TokenType.PARAMETER:
            props_param = self._parse_pattern_param()
        elif self.peek().kind == TokenType.LBRACE:
            self.eat()
            props = self.parse_map_literal()
            self.expect(TokenType.RBRACE)

        if self.peek().kind == TokenType.WHERE:
            if var_len is not None:
                tok = self.peek()
                raise CypherParseError(
                    "UnsupportedFeature: WHERE inside a variable-length relationship pattern would test each "
                    "relationship of the path; write it as a WHERE on the clause with all(...)",
                    tok.line,
                    tok.column,
                )
            self._parse_inline_where(inline_where)
        if type_tree is not None:
            if var_len is not None:
                self._refuse_label_expression(
                    type_tok0, "on a variable-length relationship pattern would test each relationship of the path"
                )
            inline_where.insert(mark, self._label_predicate(type_tree, var, rel=True))
        self.expect(TokenType.RBRACKET)

        # Closing arrow
        if direction == ast.Direction.INCOMING:
            # <-[...]-> is the bidirected form, matched as undirected (Match5 [27])
            if self.matches(TokenType.ARROW_RIGHT):
                direction = ast.Direction.BOTH
            else:
                self.expect(TokenType.MINUS)
        else:
            if self.matches(TokenType.ARROW_RIGHT):
                direction = ast.Direction.OUTGOING
            else:
                self.expect(TokenType.MINUS)
                direction = ast.Direction.BOTH

        return ast.RelationshipPattern(
            variable=var, types=types, direction=direction, variable_length=var_len,
            properties=props, properties_param=props_param,
        )

    def _source_between(self, start: int, end: int) -> Optional[str]:
        """The query text from offset `start` up to `end`, trimmed; None if unavailable."""
        source = getattr(self.lexer, "source", None)
        if not isinstance(source, str) or not (0 <= start < end <= len(source)):
            return None
        return source[start:end].strip() or None

    def parse_return_clause(self) -> ast.ReturnClause:
        """Parse RETURN a, b.prop AS alias"""
        self.expect(TokenType.RETURN)

        distinct = self.matches(TokenType.DISTINCT)
        items = []

        while True:
            start = self.peek().pos
            expr = self.parse_expression()
            source_text = self._source_between(start, self.peek().pos)
            alias = None
            if self.matches(TokenType.AS):
                alias = self.expect_identifier_or_keyword().value

            items.append(ast.ReturnItem(expression=expr, alias=alias, source_text=source_text))

            if not self.matches(TokenType.COMMA):
                break

        return ast.ReturnClause(items=items, distinct=distinct)

    def parse_where_clause(self) -> Optional[ast.WhereClause]:
        """Parse WHERE ..."""
        if not self.matches(TokenType.WHERE):
            return None
        expr = self.parse_expression()
        return ast.WhereClause(expression=expr)

    def parse_expression(self) -> Any:
        """Parse boolean expression with OR precedence"""
        return self.parse_or_expression()

    def parse_or_expression(self) -> Any:
        left = self.parse_xor_expression()
        while self.matches(TokenType.OR):
            right = self.parse_xor_expression()
            left = ast.BooleanExpression(ast.BooleanOperator.OR, [left, right])
        return left

    def parse_xor_expression(self) -> Any:
        left = self.parse_and_expression()
        while self.matches(TokenType.XOR):
            right = self.parse_and_expression()
            left = ast.BooleanExpression(ast.BooleanOperator.XOR, [left, right])
        return left

    def parse_and_expression(self) -> Any:
        left = self.parse_not_expression()
        while self.matches(TokenType.AND):
            right = self.parse_not_expression()
            left = ast.BooleanExpression(ast.BooleanOperator.AND, [left, right])
        return left

    def parse_not_expression(self) -> Any:
        if self.matches(TokenType.NOT):
            if (
                self.peek().kind == TokenType.IDENTIFIER
                and self.peek().value
                and self.peek().value.lower() == "exists"
                and self.lexer.peek_ahead(1).kind == TokenType.LBRACE
            ):
                self.eat()
                self.eat()
                return self._parse_exists_body(negated=True)
            operand = self.parse_not_expression()
            return ast.BooleanExpression(ast.BooleanOperator.NOT, [operand])
        return self.parse_comparison_expression()

    def _parse_exists_body(self, negated: bool) -> ast.ExistsExpression:
        """The inside of `EXISTS { ... }` after its opening brace, through the closing one: an optional MATCH, one or
        more comma-separated patterns, WHERE, WITH, and a RETURN whose items (and their braces) are skipped, since a
        subquery answers only whether it has a row."""
        if self.peek().kind == TokenType.MATCH:
            self.eat()
        pattern = self.parse_graph_pattern()
        extra_patterns = []
        while self.matches(TokenType.COMMA):
            extra_patterns.append(self.parse_graph_pattern())
        where_cond = None
        if self.peek().kind == TokenType.WHERE:
            self.eat()
            where_cond = self.parse_expression()
        with_clause = None
        if self.peek().kind == TokenType.WITH:
            with_clause = self.parse_with_clause()
        if self.peek().kind == TokenType.RETURN:
            self.parse_return_clause()
            if self.peek().kind in (TokenType.ORDER, TokenType.SKIP, TokenType.LIMIT):
                # ORDER BY, SKIP and LIMIT of the subquery's RETURN are read past, as the RETURN always was
                depth = 0
                while self.peek().kind != TokenType.EOF and not (depth == 0 and self.peek().kind == TokenType.RBRACE):
                    if depth == 0 and self.peek().kind in (TokenType.SKIP, TokenType.LIMIT):
                        self._exists_skip_limit_is_a_no_op()
                        continue
                    if self.peek().kind == TokenType.LBRACE:
                        depth += 1
                    elif self.peek().kind == TokenType.RBRACE:
                        depth -= 1
                    self.eat()
        self.expect(TokenType.RBRACE)
        return ast.ExistsExpression(
            pattern=pattern,
            negated=negated,
            where_condition=where_cond,
            with_clause=with_clause,
            extra_patterns=extra_patterns,
        )

    def _exists_skip_limit_is_a_no_op(self) -> None:
        """At the SKIP or LIMIT of an EXISTS subquery's RETURN: read past it when it cannot change whether the
        subquery has a row (`SKIP 0`, `LIMIT n` for a positive integer written out), else refuse. 4.8.0: it was read
        past always, so `EXISTS { MATCH (n)-->(m) RETURN m SKIP 2 }` was true for a node with one neighbour."""
        word = self.peek()
        arg = self.lexer.peek_ahead(1)
        after = self.lexer.peek_ahead(2)
        if (
            arg.kind == TokenType.INTEGER_LITERAL
            and after.kind in (TokenType.ORDER, TokenType.SKIP, TokenType.LIMIT, TokenType.RBRACE)
            and (int(str(arg.value)) == 0 if word.kind == TokenType.SKIP else int(str(arg.value)) > 0)
        ):
            self.eat()
            self.eat()
            return
        raise CypherParseError(
            "UnsupportedFeature: SKIP or LIMIT in an EXISTS subquery is not supported (only SKIP 0 and a positive "
            "LIMIT, which do not change whether it has a row): drop it, or count the rows in a WITH",
            word.line,
            word.column,
        )

    def parse_additive_expression(self) -> Any:
        left = self.parse_multiplicative_expression()
        while self.peek().kind in (TokenType.PLUS, TokenType.MINUS, TokenType.CONCAT):
            if self.peek().kind == TokenType.CONCAT:
                left = self._parse_concat_operand(left)
                continue
            op = "+" if self.peek().kind == TokenType.PLUS else "-"
            self.eat()
            right = self.parse_multiplicative_expression()
            left = ast.FunctionCall(
                function_name=f"__arith_{op}", arguments=[left, right]
            )
        return left

    def _parse_concat_operand(self, left: Any) -> Any:
        """`left || right`: the text or list `left + right` is, with the operands a `+` would add refused."""
        tok = self.eat()
        right = self.parse_multiplicative_expression()
        for operand in (left, right):
            if _is_non_concatenable_literal(operand):
                raise CypherParseError(
                    "InvalidArgumentType: `||` joins strings or lists, got a number, boolean or map",
                    tok.line,
                    tok.column,
                )
        return ast.FunctionCall(function_name="__arith_+", arguments=[left, right])

    def parse_multiplicative_expression(self) -> Any:
        left = self.parse_power_expression()
        while self.peek().kind in (TokenType.STAR, TokenType.SLASH, TokenType.PERCENT):
            kind = self.peek().kind
            op = "*" if kind == TokenType.STAR else "/" if kind == TokenType.SLASH else "%"
            self.eat()
            right = self.parse_power_expression()
            left = ast.FunctionCall(
                function_name=f"__arith_{op}", arguments=[left, right]
            )
        return left

    def _check_function_arity(self, fn_name, args, written) -> None:
        """A scalar function called with a number of arguments its signature does not have is a compile-time error
        (4.8.0: `toString(1, 2)` dropped the 2, `abs()` was invalid SQL, `substring()` raised IndexError)."""
        sig = _FUNCTION_ARITY.get(fn_name)
        if sig is None:
            return
        lo, hi = sig
        if len(args) < lo or (hi is not None and len(args) > hi):
            want = f"{lo}" if lo == hi else (f"at least {lo}" if hi is None else f"{lo} to {hi}")
            tok = self.peek()
            raise CypherParseError(
                f"InvalidNumberOfArguments: {written}() takes {want} argument{'' if want in ('1', 'at least 1') else 's'}, "
                f"got {len(args)}",
                tok.line,
                tok.column,
            )

    def _dot_starts_range(self) -> bool:
        """The next token is the first dot of a slice's `..` (`l[i..]`, `l[i..j]`), not a property access: the lexer
        spells `..` as DOT DOT, or as DOT then a FLOAT_LITERAL that starts with '.' (`i..5`)."""
        if self.peek().kind != TokenType.DOT:
            return False
        nxt = self.lexer.peek_ahead(1)
        return nxt.kind == TokenType.DOT or (nxt.kind == TokenType.FLOAT_LITERAL and nxt.value.startswith("."))

    def parse_power_expression(self) -> Any:
        base = self.parse_primary_expression()
        while self.peek().kind == TokenType.CARET:
            self.eat()
            exp = self.parse_primary_expression()
            base = ast.FunctionCall(function_name="__arith_^", arguments=[base, exp])
        while self.peek().kind in (TokenType.LBRACKET, TokenType.DOT) and not (
            # DOT followed by FLOAT_LITERAL starting with '.' is the second half of
            # a slice range (e.g. n..m tokenized as INTEGER + DOT + FLOAT('.m')).
            # Do NOT consume it as a property access here.
            self.peek().kind == TokenType.DOT
            and self.lexer.peek_ahead(1).kind == TokenType.FLOAT_LITERAL
            and self.lexer.peek_ahead(1).value.startswith(".")
        ) and not (
            # DOT followed by another DOT is the dotdot separator in a slice range (N..M).
            # Do NOT consume it as a property access here either.
            self.peek().kind == TokenType.DOT
            and self.lexer.peek_ahead(1).kind == TokenType.DOT
        ):
            if self.peek().kind == TokenType.LBRACKET:
                self.eat()
                # Detect dotdot at start of bracket contents:
                # - DOT + DOT (e.g. list[..null], list[..])
                # - DOT + FLOAT_LITERAL('.N') (e.g. list[..2] tokenized as DOT+FLOAT(.2))
                _nxt_is_dotdot = (
                    (self.peek().kind == TokenType.DOT and self.lexer.peek_ahead(1).kind == TokenType.DOT)
                    or (
                        self.peek().kind == TokenType.DOT
                        and self.lexer.peek_ahead(1).kind == TokenType.FLOAT_LITERAL
                        and self.lexer.peek_ahead(1).value.startswith(".")
                    )
                )
                if _nxt_is_dotdot:
                    self.eat()  # consume first DOT
                    # Check for DOT+FLOAT (e.g. ..2) vs DOT+DOT (e.g. ..null, ..)
                    if self.peek().kind == TokenType.DOT:
                        self.eat()  # consume second DOT
                        if self.peek().kind == TokenType.RBRACKET:
                            # list[..] — implicit start and end
                            self.eat()
                            base = ast.SliceExpression(expression=base, start=None, end=None)
                        else:
                            end = self.parse_additive_expression()
                            self.expect(TokenType.RBRACKET)
                            base = ast.SliceExpression(expression=base, start=None, end=end)
                    else:
                        # FLOAT_LITERAL '.N' — extract integer end value
                        float_tok = self.eat()
                        end_val = int(float_tok.value.lstrip("."))
                        self.expect(TokenType.RBRACKET)
                        base = ast.SliceExpression(expression=base, start=None, end=ast.Literal(end_val))
                else:
                    # Parse the index/start as a full additive expression (e.g. 'nam'+'e', a+1)
                    # but not a comparison/boolean expression which would gobble up too much.
                    first = self.parse_additive_expression()
                    _nxt_is_dotdot2 = (
                        self.peek().kind == TokenType.DOT and self.lexer.peek_ahead(1).kind == TokenType.DOT
                    )
                    # Handle tokenization of N..M:
                    # - '1..3' → INTEGER(1) + DOT + FLOAT('.3') — three tokens
                    # - '1..null' → INTEGER(1) + DOT + DOT + NULL — four tokens
                    # - Sometimes: INTEGER(1) + FLOAT('.3') — two tokens
                    _nxt_is_float_dotdot = (
                        # Pattern: DOT + FLOAT('.M')
                        (
                            self.peek().kind == TokenType.DOT
                            and self.lexer.peek_ahead(1).kind == TokenType.FLOAT_LITERAL
                            and self.lexer.peek_ahead(1).value.startswith(".")
                        )
                        or
                        # Pattern: FLOAT('.M') directly
                        (
                            self.peek().kind == TokenType.FLOAT_LITERAL
                            and self.peek().value.startswith(".")
                        )
                    )
                    if _nxt_is_dotdot2:
                        self.eat()
                        self.eat()
                        if self.peek().kind == TokenType.RBRACKET:
                            # list[start..] — implicit end (use array length)
                            self.eat()
                            base = ast.SliceExpression(expression=base, start=first, end=None)
                        else:
                            second = self.parse_additive_expression()
                            self.expect(TokenType.RBRACKET)
                            base = ast.SliceExpression(expression=base, start=first, end=second)
                    elif _nxt_is_float_dotdot:
                        if self.peek().kind == TokenType.DOT:
                            self.eat()  # consume the DOT
                        float_tok = self.eat()  # consume .M as FLOAT_LITERAL
                        end_val = int(float_tok.value.lstrip("."))
                        self.expect(TokenType.RBRACKET)
                        base = ast.SliceExpression(expression=base, start=first, end=ast.Literal(end_val))
                    else:
                        self.expect(TokenType.RBRACKET)
                        base = ast.SubscriptExpression(expression=base, index=first)
            elif self.peek().kind == TokenType.DOT:
                self.eat()
                prop_tok = self.expect_property_key()
                if isinstance(base, ast.Variable) and not base.is_parameter:
                    # `(n).v` is `n.v` (4.8.0): as a property of the value the variable's column holds it was read
                    # by JSON_VALUE of a node id, which fails when run
                    base = ast.PropertyReference(variable=base.name, property_name=prop_tok.value or "")
                else:
                    base = ast.PropertyAccessExpression(
                        expression=base, property_name=prop_tok.value or ""
                    )
        return base

    def parse_string_list_null_expression(self) -> Any:
        """Parse additive expression with postfix IS NULL / IS NOT NULL / IN / string predicates.

        In the openCypher grammar, IS NULL, IS NOT NULL, IN, STARTS WITH, ENDS WITH,
        CONTAINS, and =~ (regex) bind tighter than binary comparison operators (= <> < > <= >=).
        This method corresponds to oC_StringOrListOrNullOperatorExpression and must be used
        for both the left and right operands of binary comparisons so that, e.g.,
        ``false = true IS NULL`` parses as ``false = (true IS NULL)``.
        """
        left = self.parse_additive_expression()

        # Handle label predicate (n:Label or conjunctive n:A:B:C)
        if isinstance(left, ast.Variable) and self.peek().kind == TokenType.COLON:
            if self._label_expression_is_extended(top_pipe=False):
                trees = []
                while self.matches(TokenType.COLON):
                    trees.append(self._parse_label_expression(top_pipe=False))
                tree = trees[0] if len(trees) == 1 else ("and", trees)
                return self._label_predicate(tree, left.name, rel=False)
            self.eat()
            label_tok = self.expect_label()
            labels = [label_tok.value or ""]
            # Collect additional labels for conjunctive label expression (n:A:B:C)
            while self.peek().kind == TokenType.COLON:
                self.eat()
                lbl = self.expect_label()
                labels.append(lbl.value or "")
            if len(labels) == 1:
                return ast.LabelPredicate(variable=left.name, label=labels[0])
            # Conjunctive: AND together multiple LabelPredicates
            predicates = [ast.LabelPredicate(variable=left.name, label=lbl) for lbl in labels]
            # Reduce: AND(pred1, AND(pred2, ...))
            result = predicates[0]
            for pred in predicates[1:]:
                result = ast.BooleanExpression(
                    operator=ast.BooleanOperator.AND, operands=[result, pred]
                )
            return result

        # Postfix predicates — these bind tighter than binary comparisons.
        # We loop to allow chaining (though most combinations are semantically odd,
        # the grammar permits it and tests like ``x IS NOT NULL IN [...]`` can arise).
        while True:
            tok = self.peek()
            match tok.kind:
                case TokenType.IS:
                    self.eat()  # IS
                    is_not = self.peek().kind == TokenType.NOT
                    after = self.lexer.peek_ahead(1 if is_not else 0)
                    if after.kind == TokenType.COLON or (
                        after.kind == TokenType.IDENTIFIER and (after.value or "").upper() == "TYPED"
                    ):
                        if is_not:
                            self.eat()
                        left = self._parse_type_predicate(left, is_not)
                        continue
                    if self.matches(TokenType.NOT):
                        self.expect(TokenType.NULL)
                        left = ast.BooleanExpression(
                            ast.BooleanOperator.IS_NOT_NULL, [left]
                        )
                    else:
                        self.expect(TokenType.NULL)
                        left = ast.BooleanExpression(ast.BooleanOperator.IS_NULL, [left])
                case TokenType.IN:
                    self.eat()
                    right = self.parse_additive_expression()
                    left = ast.BooleanExpression(ast.BooleanOperator.IN, [left, right])
                case TokenType.STARTS:
                    self.eat()
                    self.expect(TokenType.WITH_KW)
                    right = self.parse_additive_expression()
                    left = ast.BooleanExpression(ast.BooleanOperator.STARTS_WITH, [left, right])
                case TokenType.ENDS:
                    self.eat()
                    self.expect(TokenType.WITH_KW)
                    right = self.parse_additive_expression()
                    left = ast.BooleanExpression(ast.BooleanOperator.ENDS_WITH, [left, right])
                case TokenType.CONTAINS:
                    self.eat()
                    right = self.parse_additive_expression()
                    left = ast.BooleanExpression(ast.BooleanOperator.CONTAINS, [left, right])
                case TokenType.REGEX_MATCH:
                    self.eat()
                    right = self.parse_additive_expression()
                    left = ast.BooleanExpression(ast.BooleanOperator.REGEX_MATCH, [left, right])
                case _:
                    break

        return left

    def parse_comparison_expression(self) -> Any:
        left = self.parse_string_list_null_expression()

        # Binary comparisons (= <> < > <= >=) — these bind LESS tightly than IS NULL / IN.
        # Supports chained comparisons: `1 < n.num < 3` → `(1 < n.num) AND (n.num < 3)`.
        _CMP_OPS = {
            TokenType.EQUALS: ast.BooleanOperator.EQUALS,
            TokenType.NOT_EQUALS: ast.BooleanOperator.NOT_EQUALS,
            TokenType.LESS_THAN: ast.BooleanOperator.LESS_THAN,
            TokenType.LESS_THAN_OR_EQUAL: ast.BooleanOperator.LESS_THAN_OR_EQUAL,
            TokenType.GREATER_THAN: ast.BooleanOperator.GREATER_THAN,
            TokenType.GREATER_THAN_OR_EQUAL: ast.BooleanOperator.GREATER_THAN_OR_EQUAL,
        }
        op = _CMP_OPS.get(self.peek().kind)
        if not op:
            return left

        self.eat()
        right = self.parse_string_list_null_expression()
        result = ast.BooleanExpression(op, [left, right])

        # Chained: each additional comparison op ANDs with the previous, sharing the middle term.
        while True:
            next_op = _CMP_OPS.get(self.peek().kind)
            if not next_op:
                break
            self.eat()
            next_right = self.parse_string_list_null_expression()
            next_cmp = ast.BooleanExpression(next_op, [right, next_right])
            result = ast.BooleanExpression(ast.BooleanOperator.AND, [result, next_cmp])
            right = next_right

        return result

    def parse_primary_expression(self) -> Any:
        """Parse atomic expression elements"""
        tok = self.peek()

        if tok.kind == TokenType.CASE:
            return self.parse_case_expression()

        if tok.kind == TokenType.LPAREN:
            if self._is_pattern_predicate_start():
                # Pattern predicate: (n)-[r]->() in WHERE clause — treat as exists { pattern }
                pattern = self.parse_graph_pattern()
                where_cond = None
                if self.peek().kind == TokenType.WHERE:
                    self.eat()
                    where_cond = self.parse_expression()
                return ast.ExistsExpression(pattern=pattern, negated=False, where_condition=where_cond, is_pattern_predicate=True)
            self.eat()
            expr = self.parse_expression()
            self.expect(TokenType.RPAREN)
            return expr

        if tok.kind == TokenType.LBRACE:
            self.eat()
            entries = self.parse_map_literal()
            self.expect(TokenType.RBRACE)
            return ast.MapLiteral(entries=entries)

        if tok.kind == TokenType.IDENTIFIER:
            name = self.eat().value
            if name is None:
                raise CypherParseError(
                    "Expected identifier value", tok.line, tok.column
                )

            if name.lower() == "exists" and self.peek().kind == TokenType.LBRACE:
                self.eat()
                return self._parse_exists_body(negated=False)

            if name.lower() in ("count", "collect") and self.peek().kind == TokenType.LBRACE:
                return self._parse_subquery_value(name.upper(), tok)

            if name.lower() in ("shortestpath", "allshortestpaths") and self.peek().kind == TokenType.LPAREN:
                self.eat()
                pattern = self.parse_graph_pattern()
                self.expect(TokenType.RPAREN)
                is_all = name.lower() == "allshortestpaths"
                for rel in pattern.relationships:
                    if rel.variable_length is None:
                        rel.variable_length = ast.VariableLength(
                            min_hops=1, max_hops=5, shortest=not is_all, all_shortest=is_all
                        )
                    else:
                        rel.variable_length.shortest = not is_all
                        rel.variable_length.all_shortest = is_all
                return ast.FunctionCall(function_name=name.lower(), arguments=[ast.Literal(pattern)])

            if (
                name.lower() in ("any", "none", "single", "all")
                and self.peek().kind == TokenType.LPAREN
            ):
                self.eat()
                var_tok = self.expect_identifier_or_keyword()
                var_name = var_tok.value
                self.expect(TokenType.IN)
                source = self.parse_expression()
                predicate = None
                if self.matches(TokenType.WHERE):
                    predicate = self.parse_expression()
                self.expect(TokenType.RPAREN)
                return ast.ListPredicateExpression(
                    quantifier=name.lower(),
                    variable=var_name,
                    source=source,
                    predicate=predicate or ast.Literal(True),
                )

            if name.lower() == "reduce" and self.peek().kind == TokenType.LPAREN:
                self.eat()
                acc_tok = self.expect_identifier_or_keyword()
                acc_name = acc_tok.value
                self.expect(TokenType.EQUALS)
                init_expr = self.parse_expression()
                self.expect(TokenType.COMMA)
                var_tok = self.expect_identifier_or_keyword()
                var_name = var_tok.value
                self.expect(TokenType.IN)
                source = self.parse_expression()
                self.expect(TokenType.PIPE)
                body = self.parse_expression()
                self.expect(TokenType.RPAREN)
                return ast.ReduceExpression(
                    accumulator=acc_name,
                    init=init_expr,
                    variable=var_name,
                    source=source,
                    body=body,
                )

            if (
                name.lower() in ("filter", "extract")
                and self.peek().kind == TokenType.LPAREN
            ):
                self.eat()
                var_tok = self.expect_identifier_or_keyword()
                var_name = var_tok.value
                self.expect(TokenType.IN)
                source = self.parse_expression()
                predicate = None
                if self.matches(TokenType.WHERE):
                    predicate = self.parse_expression()
                projection = None
                if self.matches(TokenType.PIPE):
                    projection = self.parse_expression()
                self.expect(TokenType.RPAREN)
                return ast.ListComprehension(
                    variable=var_name,
                    source=source,
                    predicate=predicate,
                    projection=projection,
                )
            if self.matches(TokenType.LPAREN):
                # Function call or aggregation
                distinct = self.matches(TokenType.DISTINCT)
                args = []
                # 4.8.0: `*` as the whole argument is `count(*)`'s alone; `count(DISTINCT *)`, `sum(*)` and the rest are
                # syntax errors (they reached SQL as COUNT(DISTINCT *) and SUM(*))
                if self.peek().kind == TokenType.STAR and self.lexer.peek_ahead(1).kind == TokenType.RPAREN:
                    if name.lower() != "count" or distinct:
                        tok = self.peek()
                        raise CypherParseError(
                            f"InvalidArgumentType: `*` is the argument of count(*) only, not of "
                            f"{name}({'DISTINCT ' if distinct else ''}*)",
                            tok.line,
                            tok.column,
                        )
                if not self.matches(TokenType.RPAREN):
                    while True:
                        args.append(self.parse_expression())
                        if not self.matches(TokenType.COMMA):
                            break
                    self.expect(TokenType.RPAREN)

                if name.lower() == "exists" and len(args) == 1 and isinstance(args[0], ast.ExistsExpression) and args[0].is_pattern_predicate:
                    return args[0]  # exists((a)-[:R]->()) is the pattern predicate itself
                if name.lower() in ["count", "sum", "avg", "min", "max", "collect"]:
                    arg = args[0] if args else None
                    return ast.AggregationFunction(name.lower(), arg, distinct)
                else:
                    fn_name = name.lower()
                    # toIntegerOrNull(x) is toInteger(x): IVG's conversions answer null for a value they cannot convert;
                    # btrim(x) is trim(x) (4.8.0: both were emitted as bare SQL calls nothing defines)
                    if fn_name in _OR_NULL_FUNCTIONS:
                        fn_name = _OR_NULL_FUNCTIONS[fn_name]
                    elif fn_name == "btrim" and len(args) == 1:
                        fn_name = "trim"
                    self._check_function_arity(fn_name, args, name)
                    call = ast.FunctionCall(fn_name, args)
                if not self._dot_starts_range() and self.matches(TokenType.DOT):
                    prop_tok = self.expect_property_key()
                    if (
                        call.function_name == "properties"
                        and len(args) == 1
                        and isinstance(args[0], ast.Variable)
                        and not args[0].is_parameter
                    ):
                        # 4.6.0 R286: `properties(x).k` is `x.k` for a node, a relationship, a map or null; read as
                        # one, it failed -25 (the key was glued onto the function's SQL)
                        return ast.PropertyReference(variable=args[0].name, property_name=prop_tok.value)
                    return ast.FunctionCall(
                        "__prop__",
                        [call, ast.Literal(prop_tok.value)]
                    )
                return call

            if not self._dot_starts_range() and self.matches(TokenType.DOT):
                prop_tok = self.expect_property_key()
                if prop_tok.value is None:
                    raise CypherParseError(
                        "Expected property name", prop_tok.line, prop_tok.column
                    )
                # Check if this is a namespace.function(...) call, e.g. duration.between(...)
                extra_parts = self._dotted_name_ahead()
                if self.peek().kind == TokenType.LPAREN or extra_parts:
                    ns_fn_name = f"{name.lower()}.{prop_tok.value.lower()}"
                    for _ in range(extra_parts):  # `a.b.c(...)`: a function in a package of a dotted name
                        self.eat()  # the dot
                        ns_fn_name += "." + (self.eat().value or "").lower()
                    self.expect(TokenType.LPAREN)
                    args = []
                    if not self.matches(TokenType.RPAREN):
                        while True:
                            args.append(self.parse_expression())
                            if not self.matches(TokenType.COMMA):
                                break
                        self.expect(TokenType.RPAREN)
                    return ast.FunctionCall(ns_fn_name, args)
                return ast.PropertyReference(name, prop_tok.value)
            if self.peek().kind == TokenType.LBRACE:
                lookahead = self.lexer.peek_ahead(1)
                after = self.lexer.peek_ahead(2)
                if lookahead.kind in (TokenType.DOT, TokenType.RBRACE) or (
                    # `n {k: expr}` (any word is a key) and `n {x}` / `n {x, ...}` (a variable selector)
                    (lookahead.kind == TokenType.IDENTIFIER or lookahead.kind.name in _KEYWORDS)
                    and after.kind == TokenType.COLON
                ) or (
                    (lookahead.kind == TokenType.IDENTIFIER or lookahead.kind.name in _KEYWORDS)
                    and after.kind in (TokenType.COMMA, TokenType.RBRACE)
                ):
                    return self._parse_map_projection(name)
            return ast.Variable(name)

        if tok.kind == TokenType.PARAMETER:
            return ast.Variable(self.eat().value or "", is_parameter=True)

        if tok.kind == TokenType.LBRACKET:
            self.eat()
            items = []
            if not self.matches(TokenType.RBRACKET):
                # [p = (pattern) WHERE pred | proj] — named-path pattern comprehension
                if (
                    self.peek().kind == TokenType.IDENTIFIER
                    and self.lexer.peek_ahead(1).kind == TokenType.EQUALS
                    and self.lexer.peek_ahead(2).kind == TokenType.LPAREN
                ):
                    path_var = self.eat().value
                    self.eat()  # consume =
                    pattern = self.parse_graph_pattern()
                    predicate = None
                    if self.matches(TokenType.WHERE):
                        predicate = self.parse_expression()
                    projection = None
                    if self.matches(TokenType.PIPE):
                        projection = self.parse_expression()
                    self.expect(TokenType.RBRACKET)
                    return ast.PatternComprehension(
                        pattern=pattern, predicate=predicate, projection=projection,
                        path_variable=path_var
                    )
                if self.peek().kind == TokenType.LPAREN and self._is_pattern_comprehension_start():
                    pattern = self.parse_graph_pattern()
                    predicate = None
                    if self.matches(TokenType.WHERE):
                        predicate = self.parse_expression()
                    projection = None
                    if self.matches(TokenType.PIPE):
                        projection = self.parse_expression()
                    self.expect(TokenType.RBRACKET)
                    return ast.PatternComprehension(
                        pattern=pattern, predicate=predicate, projection=projection
                    )
                if (
                    self.peek().kind == TokenType.IDENTIFIER
                    and self.lexer.peek_ahead(1).kind == TokenType.IN
                ):
                    var_name = self.eat().value
                    self.eat()
                    source = self.parse_expression()
                    predicate = None
                    if self.matches(TokenType.WHERE):
                        predicate = self.parse_expression()
                    projection = None
                    if self.matches(TokenType.PIPE):
                        projection = self.parse_expression()
                    self.expect(TokenType.RBRACKET)
                    return ast.ListComprehension(
                        variable=var_name,
                        source=source,
                        predicate=predicate,
                        projection=projection,
                    )
                first = self.parse_expression()
                items.append(first)
                while self.matches(TokenType.COMMA):
                    items.append(self.parse_expression())
                self.expect(TokenType.RBRACKET)
            return ast.Literal(items)

        if tok.kind == TokenType.PLUS:
            # Unary plus: a number stays itself. Any other operand takes the type check of unary minus by being
            # negated twice, so `+'a'` is the error `-'a'` is and `+x` is x for a number, null for null.
            self.eat()
            inner = self.parse_primary_expression()
            if isinstance(inner, ast.Literal) and isinstance(inner.value, (int, float)) and not isinstance(
                inner.value, bool
            ):
                return inner
            negated = ast.FunctionCall(function_name="__arith_-", arguments=[ast.Literal(0), inner])
            return ast.FunctionCall(function_name="__arith_-", arguments=[ast.Literal(0), negated])

        if tok.kind == TokenType.MINUS:
            self.eat()
            # Special-case: INTEGER_LITERAL token for 2^63 is rejected by the literal
            # parser (> max), but -2^63 is valid. Handle it here directly.
            next_tok = self.peek()
            if next_tok.kind == TokenType.INTEGER_LITERAL:
                raw = int(next_tok.value) if next_tok.value is not None else 0
                if raw == 9223372036854775808:
                    self.eat()
                    return ast.Literal(-9223372036854775808)
            inner = self.parse_primary_expression()
            if isinstance(inner, ast.Literal) and isinstance(inner.value, (int, float)):
                return ast.Literal(-inner.value)
            # Emit (0 - inner) so the translator generates correct SQL negation.
            return ast.FunctionCall(function_name="__arith_-", arguments=[ast.Literal(0), inner])

        if (
            tok.kind == TokenType.ALL
            and self.lexer.peek_ahead(1).kind == TokenType.LPAREN
        ):
            self.eat()
            self.eat()
            var_tok = self.expect_identifier_or_keyword()
            var_name = var_tok.value
            self.expect(TokenType.IN)
            source = self.parse_expression()
            predicate = None
            if self.matches(TokenType.WHERE):
                predicate = self.parse_expression()
            self.expect(TokenType.RPAREN)
            return ast.ListPredicateExpression(
                quantifier="all",
                variable=var_name,
                source=source,
                predicate=predicate or ast.Literal(True),
            )

        if tok.kind == TokenType.INTEGER_LITERAL:
            val = self.eat().value
            int_val = int(val) if val is not None else 0
            if int_val > 9223372036854775807:
                raise CypherParseError(
                    "SyntaxError: IntegerOverflow: integer literal out of range"
                )
            return ast.Literal(int_val)

        if tok.kind == TokenType.FLOAT_LITERAL:
            val = self.eat().value
            float_val = float(val) if val is not None else 0.0
            import math as _math
            if _math.isinf(float_val) or _math.isnan(float_val):
                raise CypherParseError(
                    f"SyntaxError: FloatingPointOverflow: float literal {val} overflows"
                )
            return ast.Literal(float_val)

        if tok.kind == TokenType.STRING_LITERAL:
            return ast.Literal(self.eat().value)

        if tok.kind == TokenType.STAR:
            self.eat()
            return ast.Literal("*")

        if tok.kind == TokenType.TRUE:
            self.eat()
            return ast.Literal(True)

        if tok.kind == TokenType.FALSE:
            self.eat()
            return ast.Literal(False)

        if tok.kind == TokenType.NULL:
            self.eat()
            return ast.Literal(None)

        # Contextual keywords used as variable/function names (e.g. ROWS, FIRST, etc.)
        if tok.value and tok.value.replace("_", "").replace("-", "").isalnum():
            name = self.eat().value
            # Check for function call
            if self.peek().kind == TokenType.LPAREN:
                self.eat()
                args = []
                distinct = False
                if self.peek().kind == TokenType.DISTINCT:
                    distinct = True
                    self.eat()
                while self.peek().kind not in (TokenType.RPAREN, TokenType.EOF):
                    args.append(self.parse_expression())
                    if not self.matches(TokenType.COMMA):
                        break
                self.expect(TokenType.RPAREN)
                return ast.FunctionCall(
                    function_name=name,
                    arguments=args,
                    distinct=distinct,
                )
            # Plain variable reference
            return ast.Variable(name=name)

        raise CypherParseError(
            f"Unexpected token in expression: {tok.kind}", tok.line, tok.column
        )

    def parse_map_literal(self) -> Dict[str, Any]:
        """Parse {key: value, ...}"""
        props = {}
        _NOT_KEY = frozenset({
            TokenType.COLON, TokenType.COMMA, TokenType.RBRACE,
            TokenType.LPAREN, TokenType.RPAREN, TokenType.EOF,
            TokenType.LBRACE,
        })
        while True:
            # Accept identifiers or keyword tokens as property keys when followed by COLON.
            # e.g. {end: 1} — 'end' is an END keyword token, not an IDENTIFIER.
            tok = self.peek()
            next_tok = self.lexer.peek_ahead(1)
            is_key = (
                tok.kind not in _NOT_KEY
                and isinstance(tok.value, str)
                and next_tok.kind == TokenType.COLON
            )
            if not is_key:
                break
            key_tok = self.eat()
            key = key_tok.value
            if key is None:
                raise CypherParseError(
                    "Expected property key", key_tok.line, key_tok.column
                )
            self.expect(TokenType.COLON)
            val = self.parse_expression()
            props[key] = val
            if not self.matches(TokenType.COMMA):
                break
        return props

    def parse_order_by_clause(self) -> Optional[ast.OrderByClause]:
        if not self.matches(TokenType.ORDER):
            return None
        self.expect(TokenType.BY)
        items = []
        while True:
            expr = self.parse_expression()
            asc = True
            if self.matches(TokenType.DESC):
                asc = False
            elif self.peek().kind == TokenType.IDENTIFIER and self.peek().value.upper() == "DESCENDING":
                self.eat()
                asc = False
            elif self.matches(TokenType.ASC):
                pass
            elif self.peek().kind == TokenType.IDENTIFIER and self.peek().value.upper() == "ASCENDING":
                self.eat()

            if expr is not None:
                items.append(ast.OrderByItem(expr, asc))
            if not self.matches(TokenType.COMMA):
                break
        return ast.OrderByClause(items=items)

    def _parse_page_value(self) -> Any:
        """The value after SKIP or LIMIT: an integer literal (as an int), or an expression (a parameter is a
        Variable). openCypher asks only that it holds no row variable; the translator evaluates it (4.8.0: it took a
        literal, a parameter or a function, so `SKIP $page * $size` and `LIMIT 5 - 2` did not parse)."""
        start = self.lexer.token_index
        tok = self.peek()
        expr = self.parse_expression()
        if tok.kind == TokenType.INTEGER_LITERAL and self.lexer.token_index == start + 1 and tok.value is not None:
            return int(tok.value)
        return expr

    def parse_limit(self) -> Any:
        """Parse LIMIT clause: an integer literal, a parameter, or a constant expression."""
        if self.matches(TokenType.LIMIT):
            return self._parse_page_value()
        return None

    def parse_skip(self) -> Any:
        """Parse SKIP clause: an integer literal, a parameter, or a constant expression."""
        if self.matches(TokenType.SKIP):
            return self._parse_page_value()
        return None


@lru_cache(maxsize=256)
def _parse_query_cached(query_str: str) -> ast.CypherQuery:
    """Internal cached parse — returns a pristine AST. Callers must deepcopy before mutating."""
    lexer = Lexer(query_str)
    parser = Parser(lexer)
    query = parser.parse()
    if parser._pattern_param_maps:
        query.pattern_param_maps = True
    if parser._dynamic_names:
        query.dynamic_names = True
    if parser._has_path_group:
        from .quantified_paths import lower_path_groups

        query = lower_path_groups(query)
    return query


def parse_query(
    query_str: str, params: Optional[Dict[str, Any]] = None
) -> ast.CypherQuery:
    """Parse a Cypher query string, returning a cached AST.

    The cached AST is returned directly — callers must not mutate it. A
    rewrite works on a copy (4.6.0, R115: three translator rewrites changed
    the cached tree, and one made a repeated `DELETE l[$i]` delete the first
    run's element); params are bound in TranslationContext, not written into
    AST nodes. The read-only verdict never reads this tree.
    """
    return _parse_query_cached(query_str)
