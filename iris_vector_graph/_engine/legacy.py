"""The objects 4.5.x left in `SQLUser` and `User`: find them by the frozen manifest, copy their grants to the IVG
Schema's replacements, and remove them when the operator asks (spec 262, FR-010, FR-010a, FR-011, FR-012).

Nothing here matches a name by pattern. An object is IVG's to list, copy or remove only when its exact name is in
:data:`iris_vector_graph.legacy_manifest.LEGACY_MANIFEST`; an application's own `CY_MINE` in SQLUser is never touched.
And a name is not enough (4.6.3): an object is IVG's to copy or remove only when its text is one a release shipped
(:mod:`iris_vector_graph.legacy_bodies`), so an operator's own `JSON_VALUE` under the manifest's name is listed as not
IVG's and kept.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional

from iris_vector_graph.legacy_manifest import LEGACY_MANIFEST
from iris_vector_graph.legacy_text import (
    SOURCE_CHECKED_CLASSES,
    class_fingerprint,
    derived_class,
    routine_fingerprint,
    view_fingerprint,
    view_query,
)

logger = logging.getLogger(__name__)

LEGACY_SCHEMA = "SQLUser"
_IDENT = re.compile(r"[A-Za-z%][A-Za-z0-9_.%]*\Z")


def _rows(conn, sql: str, params=None) -> list:
    cur = conn.cursor()
    try:
        cur.execute(sql, params or [])
        return [tuple(r) for r in cur.fetchall()]
    finally:
        cur.close()


def _short(sql_name: str) -> str:
    return sql_name.split(".", 1)[1]


def _derived_class(entry: Dict[str, Any]) -> bool:
    """A function whose class `CREATE FUNCTION` generated (`User.func<NAME>`), as against a shipped class's SqlProc."""
    return derived_class(entry)


def class_source(iris_obj, name: str) -> str:
    """Class `name`'s UDL text, from ``%Compiler.UDL.TextServices.GetTextAsString`` (its text comes back in an
    output argument: ``iris.IRISReference`` over the Native API, ``iris.ref`` under irispython). Raises when there is
    no native handle or IRIS refuses."""
    if iris_obj is None:
        raise RuntimeError("no Native API connection")
    import iris

    make = getattr(iris, "IRISReference", None)
    ref = make(None) if make is not None else iris.ref("")
    status = iris_obj.classMethodValue("%Compiler.UDL.TextServices", "GetTextAsString", "", name, ref)
    if not int(str(iris_obj.classMethodValue("%SYSTEM.Status", "IsOK", status) or 0)):
        raise RuntimeError(str(iris_obj.classMethodValue("%SYSTEM.Status", "GetErrorText", status)))
    value = ref.getValue() if make is not None else ref.value
    return "" if value is None else str(value)


def _not_ivgs(what: str, reason: str) -> str:
    return f"{what} is not IVG's ({reason}) and is kept: remove_legacy_objects never removes it"


def _class_verdicts(iris_obj, names) -> Dict[str, str]:
    """``{class: note}`` for each of `names`: ``""`` when its source is one a release shipped
    (:data:`iris_vector_graph.legacy_bodies.CLASS_SOURCES`), else why it is not known to be IVG's."""
    from iris_vector_graph.legacy_bodies import CLASS_SOURCES

    out = {}
    for name in sorted(names):
        try:
            text = class_source(iris_obj, name)
        except Exception as exc:  # recorded in the item's note; the class is kept, never deleted unread
            out[name] = f"{name}'s source could not be read ({exc}), so it is not known to be IVG's and is kept"
            continue
        known = class_fingerprint(name, text) in CLASS_SOURCES.get(name, ())
        out[name] = "" if known else _not_ivgs(name, "its source is not one IVG shipped")
    return out


def _texts_by_name(conn, sql: str) -> Dict[str, str]:
    """``{NAME: text}`` from a ``(name, text)`` query over SQLUser; a NULL text is ``""``."""
    return {str(r[0]).upper(): "" if r[1] is None else str(r[1]) for r in _rows(conn, sql, [LEGACY_SCHEMA])}


def _defined_classes(conn, iris_obj, wanted: List[str]) -> set:
    """Which of ``wanted`` the class dictionary defines. In SQL; for a user refused that SELECT (ADMIN_GUIDE §3's
    reading role, whose ``status()`` reported "schema record probe failed" for it, 4.6.0 R202), through
    ``%Dictionary.ClassDefinition.IDKEYExists`` over the Native API, a method with no ``%`` (iris_vector_graph/
    _dictionary.py)."""
    from iris_vector_graph._dictionary import sql_refused

    marks = ", ".join("?" for _ in wanted)
    try:
        return {str(r[0]) for r in _rows(
            conn, f"SELECT Name FROM %Dictionary.ClassDefinition WHERE Name IN ({marks})", wanted)}
    except Exception as exc:
        if iris_obj is None or not sql_refused(exc):
            raise
        return {name for name in wanted
                if int(str(iris_obj.classMethodValue("%Dictionary.ClassDefinition", "IDKEYExists", name) or 0))}


def present_legacy_objects(conn, iris_obj, with_grants: bool = True) -> List[Dict[str, Any]]:
    """Every manifest entry found in the namespace, with its direct grants (an empty list each when ``with_grants``
    is False: a count needs no grant reads), and whether it is IVG's.

    A name on the manifest is not enough (4.6.3): 4.5.x and earlier made their SQLUser functions with ``CREATE OR
    REPLACE``, over a namespace's own ``JSON_VALUE`` or ``RAND``, and an operator who installs theirs again after
    upgrading has a function the manifest names. An item is IVG's (``ivg_owned`` True, ``note`` empty) when its text
    is one a release shipped (:mod:`iris_vector_graph.legacy_bodies`): a function's body
    (``INFORMATION_SCHEMA.ROUTINES.ROUTINE_DEFINITION``), a view's query (``INFORMATION_SCHEMA.VIEWS``), and the
    source of a class removal would delete (:data:`~iris_vector_graph.legacy_text.SOURCE_CHECKED_CLASSES`; for a
    class's SqlProc, its body and its class's). Otherwise ``ivg_owned`` is False and ``note`` says why it is kept."""
    from iris_vector_graph.legacy_bodies import ROUTINE_BODIES, VIEW_QUERIES

    routines = _texts_by_name(
        conn, "SELECT ROUTINE_NAME, ROUTINE_DEFINITION FROM INFORMATION_SCHEMA.ROUTINES WHERE ROUTINE_SCHEMA = ?")
    views = _texts_by_name(
        conn, "SELECT TABLE_NAME, VIEW_DEFINITION FROM INFORMATION_SCHEMA.VIEWS WHERE TABLE_SCHEMA = ?")
    wanted = sorted({e["class_name"] for e in LEGACY_MANIFEST})
    classes = _defined_classes(conn, iris_obj, wanted)
    found = []
    for entry in LEGACY_MANIFEST:
        if entry["sql_name"]:
            name = _short(entry["sql_name"]).upper()
            present = name in (views if entry["kind"] == "view" else routines)
        else:
            present = entry["class_name"] in classes
        if not present:
            continue
        item = {
            "kind": entry["kind"], "sql_name": entry["sql_name"], "class_name": entry["class_name"],
            "replacement": entry["replacement"], "present": True, "removed": False,
            "class_present": entry["class_name"] in classes, "grants": [], "ivg_owned": True, "note": "",
        }
        spelled = _short(entry["sql_name"]) if entry["sql_name"] else ""  # the tables' keys: the manifest's spelling
        if entry["kind"] == "view":
            if view_fingerprint(view_query(views[name])) not in VIEW_QUERIES.get(spelled, ()):
                item["note"] = _not_ivgs(entry["sql_name"], "its query is not one IVG shipped")
        elif entry["sql_name"] and routine_fingerprint(routines[name]) not in ROUTINE_BODIES.get(spelled, ()):
            item["note"] = _not_ivgs(entry["sql_name"], "its body is not one IVG shipped")
        found.append(item)
    checked = {i["class_name"] for i in found
               if i["class_name"] in SOURCE_CHECKED_CLASSES and i["class_present"] and not i["note"]}
    verdicts = _class_verdicts(iris_obj, checked)
    for item in found:
        verdict = verdicts.get(item["class_name"], "")
        if verdict and not item["note"]:
            if item["sql_name"]:
                item["note"] = (f"{item['sql_name']} is a method of {item['class_name']}, "
                                f"which removing it would delete: {verdict}")
            else:
                item["note"] = verdict
        item["ivg_owned"] = not item["note"]
    if with_grants:
        grants = grants_by_object(conn, [i["sql_name"] for i in found if i["sql_name"]])  # one read for all of them
        for item in found:
            if item["sql_name"]:
                item["grants"] = _direct(grants[item["sql_name"]])
    return found


#: The columns `grants_by_object` reads. GRANTED_BY is a %List that the SQL gateway cannot convert (<LIST> in
#: LogicalToOdbc), so it is read as %INTERNAL, the $List's text `_grantors` reads.
_PRIVILEGE_COLUMNS = ("OBJECT_NAME, SUBJECT_NAME, SUBJECT_TYPE, PRIVILEGE_NAME, HAS_GRANT_OPTION, GRANTED_VIA, "
                      "%INTERNAL(GRANTED_BY)")


def grants_by_object(conn, sql_names) -> Dict[str, List[Dict[str, Any]]]:
    """Every privilege a user or role holds on each of `sql_names`, ``{name: [grant, ...]}`` keyed by the names as
    given (matched without regard to case), from ``%Library.SQLCatalogPriv:SQLAllPrivileges`` (a class query;
    INFORMATION_SCHEMA has no ROUTINE_PRIVILEGES or TABLE_PRIVILEGES on 2026.1 or 2026.3). Each grant has ``via``, how
    it is held: ``Direct``, ``Schema Privilege`` (a grant on the object's schema), ``SuperUser`` or ``Owner
    Privilege``. A table privilege granted on some columns only is a row whose ``privilege`` is ``"None"``.

    One SQL statement for all the objects, filtered in the server, which the DB-API fetches in batches. It was a Native
    API %ResultSet per object, read one column of one row per round trip: over a link of 83 ms, setup's 64 reads took
    hours (4.6.0 fixes74, round 3's walkthrough). The query is called once: its rows in a UNION of several calls are
    not each call's (measured on 2026.3)."""
    names = list(dict.fromkeys(sql_names))
    if not names:
        return {}
    by_upper = {n.upper(): n for n in names}
    marks = ", ".join("?" for _ in by_upper)
    rows = _rows(conn, f'SELECT {_PRIVILEGE_COLUMNS} FROM "%Library".SQLAllPrivileges(?) '
                       f"WHERE %UPPER(OBJECT_NAME) IN ({marks})", [""] + list(by_upper))
    out: Dict[str, List[Dict[str, Any]]] = {n: [] for n in names}
    for obj, subject, subject_type, privilege, grant_option, via, granted_by in rows:
        name = by_upper.get(str(obj).upper())
        if name is None:
            continue
        out[name].append({"subject": str(subject), "subject_type": str(subject_type), "privilege": str(privilege),
                          "with_grant": str(grant_option).lower() in ("yes", "1"), "via": str(via),
                          "granted_by": _grantors(granted_by)})
    return out


def grants_on(conn, sql_name: str) -> List[Dict[str, Any]]:
    """:func:`grants_by_object` for one object."""
    return grants_by_object(conn, [sql_name])[sql_name]


def user_roles(conn, user: str) -> set:
    """The roles `user` holds, from ``%Library.SQLCatalogPriv:SQLUserRole`` in SQL (one statement; as
    :func:`grants_by_object` reads, never more than one call of the query a statement)."""
    return {str(r[0]) for r in _rows(conn, 'SELECT ROLE_NAME FROM "%Library".SQLCatalogPriv_SQLUserRole(?)', [user])}


def _grantors(value) -> List[str]:
    """SQLAllPrivileges' GRANTED_BY as a list of user names. A grant a user made is a ``$List`` of them (measured
    2026-11-04 on 2026.3.0AI: ``'\\x13\\x01FIXES46_P_GRANTOR'``); the rows the query makes up (SuperUser, Owner
    Privilege) hold the name as text. Elements of type 1 are 8-bit text, of type 2 UTF-16LE. Read as
    ``%INTERNAL(GRANTED_BY)`` over the DB-API the value comes as bytes (measured on Community 2026.1, fixes74)."""
    if isinstance(value, (bytes, bytearray)):
        value = bytes(value).decode("latin-1")
    text = "" if value is None else str(value)
    out, i = [], 0
    while i < len(text):
        n = ord(text[i])
        if n < 2 or i + n > len(text) or text[i + 1] not in "\x01\x02":
            return out + [text[i:]]
        raw = text[i + 2:i + n]
        out.append(raw if text[i + 1] == "\x01" else raw.encode("latin-1").decode("utf-16-le"))
        i += n
    return out


def _direct(grants) -> List[Dict[str, Any]]:
    return [{k: g[k] for k in ("subject", "subject_type", "privilege", "with_grant")}
            for g in grants if g["via"] == "Direct"]


def direct_grants(conn, sql_name: str) -> List[Dict[str, Any]]:
    """The privileges granted on `sql_name` directly to a user or role (research R4): :func:`grants_on`'s ``Direct``
    rows. Rows held via SuperUser, Owner Privilege or a schema grant are not grants made on the object."""
    return _direct(grants_on(conn, sql_name))


def copy_grants(conn, items: List[Dict[str, Any]], schema: str, dry_run: bool) -> List[Dict[str, Any]]:
    """Grant each direct privilege on a legacy object again on its replacement in `schema` (FR-010a). A view has no
    replacement (FR-008); its grants are reported with `replacement` empty and not copied."""
    copied = []
    for item in items:
        for g in item["grants"]:
            target = f"{schema}.{item['replacement']}" if item["replacement"] else ""
            record = {"object": item["sql_name"], "replacement": target, "subject": g["subject"],
                      "privilege": g["privilege"], "with_grant": g["with_grant"], "copied": False}
            if target and not dry_run:
                if not (_IDENT.match(g["subject"]) and _IDENT.match(target) and g["privilege"].isalpha()):
                    raise ValueError(f"refusing to copy a grant with an unexpected name: {record}")
                tail = " WITH GRANT OPTION" if g["with_grant"] else ""
                cur = conn.cursor()
                try:
                    cur.execute(f"GRANT {g['privilege']} ON {target} TO {g['subject']}{tail}")
                finally:
                    cur.close()
                record["copied"] = True
            copied.append(record)
    return copied


#: Read-path routines setup never grants by itself, whatever their bodies read. R278 left out CY_VLP_* (Tom's words)
#: while CY_VLP_ENDS walked ^KG around SQL privileges; since R280 it checks SELECT before the walk, and since R279
#: CY_VLP_CHAIN and CY_VLP_OPT raise a refused read, so each reads only what the caller may SELECT, and none is left out.
#: 4.6.4: Txn_Begin / Txn_End / Txn_Undo (Graph.KG.Txn) bracket a write; a reader never calls them.
READ_PATH_EXCLUDED_PREFIXES: tuple = ("Txn_",)

#: IVG classes that read a global, which a body may name once it has checked SELECT on the table the global stands
#: for (Graph.KG.SqlPrivilege.RequireSelect, before the first call): Graph.KG.VarLength walks ^KG("out"/"in"), the
#: rows of the edge table CY_VLP_ENDS checks. Spec 266: Graph.KG.Cypher.TypedProps reads rdf_props' data global and
#: the type markers (^IVG.PropType for rdf_props rows, ^IVG.QualType for rdf_edges rows), which each typed reader
#: checks SELECT on first; Graph.KG.TypedStore writes the markers, which each typed writer checks SELECT and the write
#: privilege on (RequireWrite) first. Not the algorithm classes: they are not the read path.
_CHECKED_READERS = frozenset({"Graph.KG.VarLength", "Graph.KG.Cypher.TypedProps", "Graph.KG.TypedStore"})
_SELECT_CHECK = "##class(Graph.KG.SqlPrivilege).RequireSelect("


def typed_select_check(table: str) -> str:
    """The inline SELECT check a spec 266 typed reader's body starts with, for `table` (the table its globals stand
    for). It passes for a process holding %All (``",%All,"`` in ``"," _ $Roles _ ","``), or when this
    process's last check of `table` passed under the same ``$Namespace``, ``$Username`` and ``$Roles`` no more than 1
    second ago: ``%IVGTyped(table, $Namespace, $Username, $Roles)`` holds ``$ZHorolog`` + 1 at that pass, which counts
    only while it lies between now and now + 1. Otherwise it runs RequireSelect, and stores the expiry only once
    RequireSelect returns, so a refusal is never cached and a REVOKE takes effect on a live connection within 1 second.

    A %All caller touches no variable: the body is no procedure block, where a ``New`` slows every later access to
    the names it news; the others ``New`` the two the cache test uses. ``%IVGTyped`` is a process-local public
    variable, not a global. Only ObjectScript running in the process can set it, and such code can already read the
    tables' globals directly; a caller with SQL only cannot set a local. No apostrophe, question mark or colon before a
    digit: DDL text."""
    entry = f'%IVGTyped("{table}", $Namespace, $Username, $Roles)'
    return ('If (("," _ $Roles _ ",") [ ",%All,") = 0 { New zc, zn '
            f"Set zc = $Get({entry}), zn = $ZHorolog If (zc < zn) || ((zc - zn) > 1) {{ "
            f'Do {_SELECT_CHECK}"{table}") Set {entry} = $ZHorolog + 1 }} }} ')


#: A body that starts with typed_select_check(t) has checked SELECT on t before anything after it, which may then read
#: the globals t stands for (spec 266: the typed readers read the row, its layout and the markers inline).
_TYPED_CHECK = re.compile(r"\{ " + re.escape(typed_select_check("@T@")).replace("@T@", r"(?P<t>[\w.]+)", 1)
                          .replace("@T@", r"(?P=t)"))
#: Calls that read the class dictionary only.
_DICTIONARY_PROBES = ("##class(Graph.KG.Adjacency).Indexed()",)

#: What a routine's body may name and still read nothing outside the caller's SQL privileges: the dynamic objects and
#: arrays, the regular-expression matcher, exceptions, and dynamic SQL, which IRIS checks for the caller (a refused
#: %Prepare or fetch is SQLCODE -99). The dictionary class answers only whether a method is compiled. The privilege
#: check, Graph.KG.SqlPrivilege, reads no global (tests/unit/test_460_r280_sql_readers_check_select.py). Spec 266's
#: typed comparison, Graph.KG.Cypher.TypedCmp, compares its two operands and reads no global; the classes it names are
#: read-path functions' or Graph.KG.Cypher.SortKey, CY_SORT_KEY's body as a class, which names no global and no class
#: but the dynamic array (tests/unit/test_266_typed_cmp.py); CY_RPROP_T names it to tell a temporal value's text.
#: The classes of PURE_CLASSES answer from their arguments alone (tests/unit/test_266_typed_set_pure.py reads their
#: sources).
PURE_CLASSES = frozenset({"Graph.KG.Cypher.TypedSet"})
_WITHIN_PRIVILEGES = frozenset({
    "%Library.DynamicArray", "%Library.DynamicObject", "%DynamicArray", "%DynamicObject", "%Regex.Matcher",
    "%Exception.General", "%Exception.StatusException", "%Exception.SQL", "%SQL.Statement",
    "%Dictionary.CompiledMethod", "Graph.KG.SqlPrivilege", "Graph.KG.Cypher.TypedCmp", "Graph.KG.Cypher.SortKey",
}) | PURE_CLASSES
_CLASS_REF = re.compile(r"##class\(([%\w.]+)\)")
#: A global named (`^KG(`, `^||x`), and indirection (`@name@(...)`, `@name`), which can read any global and is looked
#: for outside string literals (`"@"` is a character, CY_EXP_ORDKEY's map key).
_GLOBAL_REF = re.compile(r"\^[%\w(|]")
_INDIRECTION = re.compile(r"@")
_STRING = re.compile(r'"(?:[^"]|"")*"')
_DDL_FUNCTION = re.compile(r"CREATE OR REPLACE FUNCTION Graph_KG\.(\w+)\(")
_SQLPROC = re.compile(r"\nClassMethod \w+\([^\n]*\[[^\]\n]*SqlName = (\w+)[^\]\n]*SqlProc[^\]\n]*\]\s*\n\{(.*?)\n\}", re.S)


def _code(text: str) -> str:
    """`text` without its ObjectScript comments (`//` and `///` to the line's end, `;` at a line's start)."""
    lines = (re.sub(r"(^|\s)//.*$", "", line) for line in text.splitlines())
    return "\n".join(line for line in lines if not line.lstrip().startswith(";"))


def _routine_bodies() -> Dict[str, str]:
    """``{routine: body}`` for every function setup's DDL creates and every SqlProc method ``Graph.KG.SqlProcs``
    projects. A procedure (``CREATE PROCEDURE``, a class query) is not a function and is not here. A SqlProc's body is
    its forwarder followed by the source of each IVG class it names."""
    from iris_vector_graph._engine.class_deploy import packaged_class_dir, read_class_sources
    from iris_vector_graph.schema import GraphSchema

    bodies: Dict[str, str] = {}
    for ddl in GraphSchema.get_procedures_sql_list(table_schema="Graph_KG"):
        m = _DDL_FUNCTION.search(ddl)
        if m and "{" in ddl:
            bodies[m.group(1)] = ddl[ddl.index("{"):]
    class_dir = packaged_class_dir()
    if class_dir is not None:
        sources = read_class_sources(class_dir)
        for name, body in _SQLPROC.findall(sources.get("Graph.KG.SqlProcs", "")):
            named = [c for c in _CLASS_REF.findall(body) if c in sources]
            bodies[name] = "\n".join([body] + [sources[c] for c in named])
    return bodies


def _reads_within_privileges(name: str, bodies: Dict[str, str], seen: frozenset = frozenset()) -> bool:
    """Whether routine `name` reads nothing outside the caller's SQL privileges: its code names no global, and every
    class it names is in :data:`_WITHIN_PRIVILEGES` or is the class ``CREATE FUNCTION`` made for another such routine
    (``Graph.KG.funcCYSORTKEY`` for ``CY_SORT_KEY``), or in :data:`_CHECKED_READERS` and first named after the body
    checks SELECT (R280). A body naming any other class (``Graph.KG.PageRank``) or a global (``^KG``) reads around
    them."""
    body = _code(bodies.get(name, ""))
    for probe in _DICTIONARY_PROBES:
        body = body.replace(probe, "")
    stripped = body.strip()
    typed = _TYPED_CHECK.match(stripped)
    if typed:  # checked first: what follows may read the table's globals
        rest = _INDIRECTION.sub("", _GLOBAL_REF.sub("", stripped[typed.end():]))
        body = f'{{ {_SELECT_CHECK}"{typed.group("t")}") {rest}'
    if not body or _GLOBAL_REF.search(body) or _INDIRECTION.search(_STRING.sub('""', body)):
        return False
    generated = {"Graph.KG.func" + r.replace("_", ""): r for r in bodies}
    check = body.find(_SELECT_CHECK)
    for cls in set(_CLASS_REF.findall(body)):
        if cls in _WITHIN_PRIVILEGES or generated.get(cls) == name or re.search(rf"^Class {re.escape(cls)} ", body,
                                                                                 re.M):
            continue  # a class whose source is part of the body (a SqlProc's target) is checked with it
        if cls in _CHECKED_READERS and 0 <= check < body.index(f"##class({cls})"):
            continue
        target = generated.get(cls)
        if target is None or target in seen or not _reads_within_privileges(target, bodies, seen | {name}):
            return False
    return True


def read_path_routines() -> List[str]:
    """The functions Cypher's translation may call that read nothing outside the caller's SQL privileges: each function
    setup creates, and each SqlProc function the IVG Schema's class (``Graph.KG.SqlProcs``) projects, whose body passes
    :func:`_reads_within_privileges`, less :data:`READ_PATH_EXCLUDED_PREFIXES`. Derived from the DDL and the class
    sources, so a routine a later release adds is on it unless it reads a global (4.6.0 R170, R278). The graph
    algorithms, the index searches and the edge scans read ``^KG``, ``^NKG`` or an index global and are not."""
    bodies = _routine_bodies()
    return sorted(n for n in bodies
                  if not n.startswith(READ_PATH_EXCLUDED_PREFIXES) and _reads_within_privileges(n, bodies))


#: 4.6.0 R278 (Tom, 2026-11-04): a grantee holding SELECT on this table, which every property read needs, gets EXECUTE
#: on the read path, as a holder of one read-path routine does (R170).
READ_PATH_SELECT_TABLE = "rdf_props"
#: How a privilege is held when it counts: granted on the object, or on its schema.
_HELD_VIA = ("Direct", "Schema Privilege")
#: How a routine's EXECUTE is held when it counts: SQLAllPrivileges lists `GRANT EXECUTE ON SCHEMA` once per routine
#: with GRANTED_VIA null (read as "None"), not "Schema Privilege" as a schema SELECT shows; setup granted 63 routines
#: again to such a role (round 3, expert W13; measured 2026-11-07 on 2026.3.0AI.113.0).
_EXECUTE_HELD_VIA = _HELD_VIA + ("None",)


def grant_read_path(conn, iris_obj, schema: str, dry_run: bool,
                    pending: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """Give EXECUTE on every read-path routine (:func:`read_path_routines`) in `schema` to each grantee holding EXECUTE
    on one of them (4.6.0 R170) or SELECT on `schema`'s ``rdf_props`` (R278), granted on the object or on the schema,
    and return one record per grant: ``{"routine", "subject", "privilege", "granted", "because"}``; ``because`` is the
    privilege that qualified the grantee (``"EXECUTE on Graph_KG.CY_CMP"``, ``"SELECT on Graph_KG.rdf_props"``). A user
    holding a role that qualifies gets nothing of its own: the role's grants serve it (4.6.0 R050).

    Spec 262 copies each 4.5.x grant to its replacement (:func:`copy_grants`), and that alone left users who could run
    Cypher before the upgrade refused after it (-99): 4.6.0's translation also calls routines 4.5.x did not have (since
    R218 every ``RETURN n.prop`` reads through ``CY_TYPED``), which neither a role granted EXECUTE on what its 4.5.x
    queries called nor a user holding SELECT alone may run. The routines read nothing outside the caller's SQL
    privileges, so EXECUTE on them shows no row the grantee could not SELECT. Run on every setup, so a routine a later
    release adds reaches the same grantees; idempotent, as a routine already held (on the object or by a schema grant)
    is not granted again. EXECUTE on routines only, never a table. ``pending`` (the dry run): the legacy items whose
    grants the copy would carry, counted as held. A column-only grant on ``rdf_props`` does not qualify."""
    routines = read_path_routines()
    existing = {str(r[0]) for r in _rows(
        conn, "SELECT ROUTINE_NAME FROM INFORMATION_SCHEMA.ROUTINES WHERE ROUTINE_SCHEMA = ?", [schema])}
    present = set(routines) if dry_run else existing  # a dry run's setup would create them all
    if not present & set(routines):
        return []  # nothing to grant, so no grant is read
    held: Dict[str, set] = {}
    because: Dict[str, str] = {}
    users = set()  # the qualifying subjects that are users
    table = f"{schema}.{READ_PATH_SELECT_TABLE}"
    created = [n for n in routines if n in existing]
    grants = grants_by_object(conn, [f"{schema}.{n}" for n in created] + [table])  # one read
    for name in created:
        for g in grants[f"{schema}.{name}"]:
            if g["privilege"].upper() == "EXECUTE" and g["via"] in _EXECUTE_HELD_VIA:
                held.setdefault(g["subject"], set()).add(name)
                if g["via"] == "Direct":
                    because.setdefault(g["subject"], f"EXECUTE on {schema}.{name}")
                    if str(g.get("subject_type")).upper() == "USER":
                        users.add(g["subject"])
    for item in pending or []:
        if item.get("replacement") in routines:
            for g in item["grants"]:
                if g["privilege"].upper() == "EXECUTE":
                    held.setdefault(g["subject"], set()).add(item["replacement"])
                    because.setdefault(g["subject"], f"EXECUTE on {item.get('sql_name') or item['replacement']}")
    for g in grants[table]:
        if g["privilege"].upper() == "SELECT" and g["via"] in _HELD_VIA:
            held.setdefault(g["subject"], set())
            because.setdefault(g["subject"], f"SELECT on {table}")
            if str(g.get("subject_type")).upper() == "USER":
                users.add(g["subject"])
    # SQLAllPrivileges lists a role's privilege again under each member user, held the same way (4.6.0 R050, measured
    # on 2026.3.0AI), so a user is left to its role when one of its roles qualifies: the role's grants serve it.
    for user in users:
        if user_roles(conn, user) & set(because):
            del because[user]
    out = []
    for subject in sorted(because):  # a grantee holding the routines through a schema grant alone qualifies for none
        for name in routines:
            if name not in present or name in held[subject]:
                continue
            target = f"{schema}.{name}"
            if not (_IDENT.match(subject) and _IDENT.match(target)):
                raise ValueError(f"refusing to grant EXECUTE on {target} to an unexpected name: {subject!r}")
            if not dry_run:
                cur = conn.cursor()
                try:
                    cur.execute(f"GRANT EXECUTE ON {target} TO {subject}")
                finally:
                    cur.close()
            out.append({"routine": target, "subject": subject, "privilege": "EXECUTE", "granted": not dry_run,
                        "because": because[subject]})
    return out


#: The Arno SQL functions any release created: the manifest's ivg_arno_* names in SQLUser (4.6.0 R293). 4.5.x made them
#: with unqualified DDL, in the instance's default SQL schema, which is SQLUser unless configured otherwise
#: (ivg-iris-enterprise's is Graph_KG), so a copy of one may be in any schema. Exact names, never a pattern.
ARNO_WRAPPERS = frozenset(_short(e["sql_name"]) for e in LEGACY_MANIFEST
                          if str(e["sql_name"]).startswith(LEGACY_SCHEMA + ".ivg_arno_"))
_ARNO_UPPER = {n.upper() for n in ARNO_WRAPPERS}
_ZF = re.compile(r"\$ZF\(", re.I)
_CALLOUT_CHECK = re.compile(r"##class\(Graph\.KG\.ArnoAccel\)\.RequireCallout\(", re.I)
#: A schema or routine name setup puts into a REVOKE or CREATE unquoted.
_SQL_NAME = re.compile(r"[A-Za-z%_][A-Za-z0-9_%]*\Z")


def unchecked_arno_body(body: str) -> bool:
    """Whether a routine body calls ``$ZF`` before it calls ``Graph.KG.ArnoAccel.RequireCallout``: a 4.5.x Arno
    wrapper, which opens any library and calls any function in it (the R288 hole)."""
    text = _code(body or "")
    zf = _ZF.search(text)
    if zf is None:
        return False
    check = _CALLOUT_CHECK.search(text)
    return check is None or check.start() > zf.start()


def arno_copies(conn) -> List[Dict[str, Any]]:
    """Every routine named as one of :data:`ARNO_WRAPPERS`, in any schema: ``{"schema", "name", "body"}``, the body
    as INFORMATION_SCHEMA.ROUTINES holds it."""
    rows = _rows(conn, "SELECT ROUTINE_SCHEMA, ROUTINE_NAME, ROUTINE_DEFINITION FROM INFORMATION_SCHEMA.ROUTINES "
                       "WHERE ROUTINE_NAME %STARTSWITH 'ivg_arno_'")
    return [{"schema": str(s), "name": str(n), "body": "" if b is None else str(b)}
            for s, n, b in rows if str(n).upper() in _ARNO_UPPER]


def _qualified(schema: str, name: str) -> str:
    if not (_SQL_NAME.match(schema) and _SQL_NAME.match(name)):
        raise ValueError(f"refusing an Arno function with an unexpected name: {schema!r}.{name!r}")
    return f"{schema}.{name}"


def replace_arno_wrappers(conn, iris_obj, schema: str, copies: List[Dict[str, Any]], items: List[Dict[str, Any]],
                          dry_run: bool) -> List[Dict[str, Any]]:
    """Make the IVG Schema's Arno functions the checked ones the bridge creates (4.6.0 R293), and return one record
    per function made: ``{"routine", "because", "replaced"}``.

    A copy in `schema` whose body is unchecked (:func:`unchecked_arno_body`: a 4.5.x one, made there on an instance
    whose default schema it was) is replaced; ``CREATE OR REPLACE`` keeps its grants. So is a missing replacement of
    a legacy SQLUser function in `items` whose grants :func:`copy_grants` is about to carry over: 4.5.x made them on
    first use, so the replacement may not exist, and a GRANT on it would fail. The routine record (R153) is rewritten
    for each, so the bridge does not create it again; a body read back unchecked is replaced whatever the record
    says. ``dry_run`` makes nothing."""
    from iris_vector_graph.routine_record import RoutineRecord
    from iris_vector_graph.schema_name import same_schema
    from iris_vector_graph.stores.arno_bridge import wrapper_ddls

    ddls = wrapper_ddls(schema)
    held = {c["name"].upper(): c for c in copies if same_schema(c["schema"], schema)}
    wanted: Dict[str, str] = {name: "its body calls $ZF unchecked" for name, copy in sorted(held.items())
                              if unchecked_arno_body(copy["body"])}
    for item in items:
        target = str(item.get("replacement") or "").upper()
        if target in ddls and item.get("grants") and target not in held and target not in wanted:
            wanted[target] = f"{item['sql_name']}'s grants are copied to it"
    if not wanted:
        return []
    out = []
    cur = conn.cursor()
    try:
        record = None if dry_run else RoutineRecord(iris_obj, cur, schema, force=True)
        for name, because in wanted.items():
            ddl = ddls[name]
            declared = re.search(r"FUNCTION\s+\S+?\.(\w+)\(", ddl).group(1)
            if not dry_run:
                record.forget(ddl)
                cur.execute(ddl)
                record.created(ddl)
            out.append({"routine": _qualified(schema, declared), "because": because, "replaced": not dry_run})
    finally:
        cur.close()
    if not dry_run:
        record.save()
        conn.commit()
    return out


def _delimited(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def revoke_legacy_arno(conn, iris_obj, schema: str, copies: List[Dict[str, Any]],
                       dry_run: bool) -> "tuple[List[Dict[str, Any]], List[str]]":
    """Revoke EXECUTE on every Arno function outside the IVG Schema from each grantee but a ``%All`` holder (4.6.0
    R293, Tom's decision of 2026-11-04): ``(records, warnings)``. The functions stay.

    A record per grant: ``{"routine", "schema", "subject", "subject_type", "privilege", "granted_by", "revoked"}``.
    Each grant is revoked ``AS`` each of its grantors: without AS a REVOKE removes only the current user's own grants
    and answers SQLCODE 100, no error (R147). ``CASCADE`` takes the grants the grantee passed on with it. A ``%All``
    holder is the role ``%All`` and every user or role SQLAllPrivileges says holds it (``SuperUser``,
    ``Role:%All``): a revoke changes nothing it may run. Every grant is read again after the REVOKEs, and one still
    held raises. A grant held through a grant on the schema cannot be revoked on one object and is not: it is a
    warning naming the grantee and the way out, ``remove_legacy_objects``. ``dry_run`` lists and revokes nothing."""
    from iris_vector_graph.schema_name import same_schema

    out: List[Dict[str, Any]] = []
    warnings: List[str] = []
    pairs = [(c, _qualified(c["schema"], c["name"])) for c in copies if not same_schema(c["schema"], schema)]
    grants = grants_by_object(conn, [t for _, t in pairs])  # one read for every copy
    for copy, target in pairs:
        rows = [g for g in grants[target] if g["privilege"].upper() == "EXECUTE"]
        all_holders = {"%All"} | {g["subject"] for g in rows if g["via"] in ("SuperUser", "Role:%All")}
        for g in rows:
            if g["subject"] in all_holders:
                continue
            if g["via"] == "Schema Privilege":
                warnings.append(f"{g['subject']} holds EXECUTE on {target}, an Arno function 4.5.x created that opens "
                                f"any library, through a grant on the schema {copy['schema']}, which setup does not "
                                "revoke: revoke it, or remove the function (engine.remove_legacy_objects("
                                "dry_run=False) for SQLUser's)")
            elif g["via"] == "Direct":
                out.append({"routine": target, "schema": copy["schema"], "subject": g["subject"],
                            "subject_type": g.get("subject_type"), "privilege": "EXECUTE",
                            "granted_by": list(g.get("granted_by") or []), "revoked": False})
    if dry_run or not out:
        return out, warnings
    cur = conn.cursor()
    try:
        for r in out:
            for grantor in r["granted_by"] or [None]:
                tail = "" if grantor is None else f" AS {_delimited(grantor)}"
                cur.execute(f"REVOKE EXECUTE ON {r['routine']} FROM {_delimited(r['subject'])} CASCADE{tail}")
    finally:
        cur.close()
    conn.commit()
    after = grants_by_object(conn, sorted({r["routine"] for r in out}))  # read again, once
    for routine in sorted(after):
        left = {g["subject"] for g in after[routine]
                if g["via"] == "Direct" and g["privilege"].upper() == "EXECUTE"}
        for r in out:
            if r["routine"] == routine:
                if r["subject"] in left:
                    raise RuntimeError(f"{r['subject']} still holds EXECUTE on {routine} after REVOKE ... AS "
                                       f"{r['granted_by']}")
                r["revoked"] = True
    return out, warnings


#: The ledger's persistent tables. In 4.5.x their classes (`Graph.KG.LedgerRevision`, `Graph.KG.LedgerStats`) project
#: into `Graph_KG` whatever the engine's schema_prefix; in 4.6.0 they compile into the IVG Schema's package (R084).
LEDGER_TABLES = ("ledger_revisions", "ledger_stats")
_LEDGER_SOURCE = "Graph_KG"


def _columns(conn, schema: str, table: str) -> List[str]:
    return [str(r[0]) for r in _rows(
        conn, "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ? "
              "ORDER BY ORDINAL_POSITION", [schema, table])]


def _row_count(conn, schema: str, table: str) -> int:
    return int(_rows(conn, f"SELECT COUNT(*) FROM {schema}.{table}")[0][0])


def copy_ledger_history(conn, schema: str, dry_run: bool) -> Dict[str, int]:
    """Copy the 4.5.x ledger tables' rows into the IVG Schema's own, when that schema is not `Graph_KG` and its
    tables are empty (4.6.0 R114): `{table: rows}` for each table copied, or that a run would copy.

    The ledger itself (`^IVG.Ledger`: the head, the records, the statement index) belongs to the namespace and is not
    moved; only the revision and counter rows were left behind in `Graph_KG`, so `history()` answered nothing and
    `verify()` found no row for the head. A table that already holds rows is never added to, so a second run copies
    nothing. The `Graph_KG` rows stay where they are.
    """
    from iris_vector_graph.schema_name import same_schema

    if same_schema(schema, _LEDGER_SOURCE):
        return {}
    copied: Dict[str, int] = {}
    for table in LEDGER_TABLES:
        source = _columns(conn, _LEDGER_SOURCE, table)
        if not source:
            continue
        have = _row_count(conn, _LEDGER_SOURCE, table)
        if not have:
            continue
        target = _columns(conn, schema, table)
        if target and _row_count(conn, schema, table):
            continue
        if dry_run:
            copied[table] = have
            continue
        if not target:
            raise RuntimeError(f"{schema}.{table} does not exist after setup; the ledger history in "
                               f"{_LEDGER_SOURCE}.{table} ({have} rows) was not copied")
        names = [c for c in source if c in target]
        if not all(_IDENT.match(c) for c in names):
            raise ValueError(f"refusing to copy {_LEDGER_SOURCE}.{table}: unexpected column names {names}")
        cols = ", ".join(names)
        cur = conn.cursor()
        try:
            cur.execute(f"INSERT INTO {schema}.{table} ({cols}) SELECT {cols} FROM {_LEDGER_SOURCE}.{table}")
        finally:
            cur.close()
        copied[table] = have
    return copied


def _delete_class(iris_obj, name: str) -> bool:
    status = iris_obj.classMethodValue("%SYSTEM.OBJ", "Delete", name, "-d")
    return bool(int(iris_obj.classMethodValue("%SYSTEM.Status", "IsOK", status)))


def remove_legacy_objects(conn, iris_obj, dry_run: bool = True) -> List[Dict[str, Any]]:
    """List (``dry_run=True``, the default) or remove the manifest objects present in the namespace that are IVG's.

    Every manifest object present is listed (:func:`present_legacy_objects`); one whose text no release shipped
    (``ivg_owned`` False: an operator's own ``JSON_VALUE``, installed again after 4.5.x overwrote it) is never
    removed, and its ``note`` says so. A view is dropped as a view; a function `CREATE FUNCTION` made is dropped as a
    function, which removes its generated class; a shipped class (`User.CypherFn`, `User.Exec`, the benchmark
    classes) is deleted as a class, once, which removes every SqlProc it projects.
    """
    items = present_legacy_objects(conn, iris_obj)
    if dry_run:
        return items
    classes_done = set()
    for item in items:
        if not item["ivg_owned"]:
            continue
        if item["kind"] == "view":
            _drop(conn, f"DROP VIEW {item['sql_name']}")
            item["removed"] = True
        elif item["sql_name"] and _derived_class(item):
            if not _drop(conn, f"DROP FUNCTION {item['sql_name']}"):
                item["removed"] = _delete_class(iris_obj, item["class_name"])
            else:
                item["removed"] = True
        else:
            cls = item["class_name"]
            if cls not in classes_done:
                classes_done.add(cls)
                item["removed"] = _delete_class(iris_obj, cls)
            else:
                item["removed"] = True
    conn.commit()
    return items


def _drop(conn, sql: str) -> bool:
    cur = conn.cursor()
    try:
        cur.execute(sql)
        return True
    except Exception as exc:  # the caller falls back to deleting the class, and reports what it removed
        logger.info("%s failed (%s); deleting the class instead", sql, exc)
        return False
    finally:
        cur.close()


def legacy_count(conn, iris_obj) -> int:
    """How many of IVG's own 4.5.x objects are still here: an operator's same-named function is not counted."""
    return sum(1 for i in present_legacy_objects(conn, iris_obj, with_grants=False) if i["ivg_owned"])


#: Namespaces whose leftovers notice this process has logged.
_LEFTOVERS_LOGGED: set = set()


def log_leftovers(count: int, namespace: str) -> None:
    """Log :func:`leftovers_message` at INFO, once per namespace per process.

    INFO, not WARNING: the objects are harmless and removing them is optional until 5.0, and 4.6.0 keeps WARNING for
    what an operator must act on. Once: every engine's ``initialize_schema()`` finds the same objects.
    """
    message = leftovers_message(count)
    if message and namespace not in _LEFTOVERS_LOGGED:
        _LEFTOVERS_LOGGED.add(namespace)
        logger.info("IVG setup: %s", message)


def leftovers_message(count: int) -> Optional[str]:
    if not count:
        return None
    return (f"This namespace still holds {count} object(s) IVG 4.5.x created in SQLUser and the User package; IVG no "
            "longer uses them, and SQL that calls them keeps working. engine.remove_legacy_objects() lists them, and "
            "remove_legacy_objects(dry_run=False) removes them.")
