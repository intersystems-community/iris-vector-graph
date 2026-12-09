"""Spec 266 T015: the typed SQL functions are in the install list, under new names only, as DDL the DB-API accepts."""

from __future__ import annotations

import re

import pytest

from iris_vector_graph.schema import GraphSchema

NEW = ("CY_TYPED_T", "CY_PKIND_T", "CY_PROPS_MAP_T", "CY_RPROP_T", "CY_RPJSON_T", "CY_RPROPS_MAP_T", "CY_SORT_T", "CY_JCMP_T", "Prop_SetT",
       "CY_QSET_T", "CY_TYPED_ID", "CY_SORT_ID", "CY_STAGE_PROP_T", "CY_STAGE_QUAL_T", "CY_SET_PROP_T", "CY_SET_QUAL_T",
       "CY_VLP_PATHS_T", "CY_VLP_CHAIN_T", "CY_QMERGE_T", "CY_QCOPY_T",
       "CY_JLEAF_T", "CY_MARK_PROP_T", "CY_TYPED_AT", "CY_RPROP_AT")


def _functions():
    out = {}
    for ddl in GraphSchema.get_procedures_sql_list("Graph_KG"):
        m = re.search(r"CREATE OR REPLACE FUNCTION Graph_KG\.(\w+)\(", ddl)
        if m:
            out.setdefault(m.group(1), []).append(ddl)
    return out


@pytest.mark.parametrize("name", NEW)
def test_defined_once(name):
    assert len(_functions().get(name, [])) == 1


@pytest.mark.parametrize("name", NEW)
def test_body_is_ddl_the_dbapi_accepts(name):
    """A `'`, `?` or `:<digit>` in a LANGUAGE OBJECTSCRIPT body breaks DB-API DDL tokenizing (")QC" errors)."""
    ddl = _functions()[name][0]
    body = ddl[ddl.index("LANGUAGE OBJECTSCRIPT"):]
    assert "'" not in body and "?" not in body and not re.search(r":\d", body), name


@pytest.mark.parametrize("name", NEW)
def test_generated_class_name_is_new(name):
    """IRIS projects Graph_KG.CY_X_T to Graph.KG.funcCYXT: no old function may already own that class."""
    cls = name.replace("_", "")
    owners = [n for n in _functions() if n.replace("_", "") == cls]
    assert owners == [name]


def test_new_schema_moves_the_typed_functions():
    """The function and the table it checks move to the IVG Schema; the code class it reads through does not."""
    from iris_vector_graph._engine import legacy

    ddl = [d for d in GraphSchema.get_procedures_sql_list("IVGALT") if "CY_TYPED_T(" in d and "FUNCTION" in d]
    assert ddl and "IVGALT.CY_TYPED_T(" in ddl[0]
    body = ddl[0][ddl[0].index("{"):].strip()
    assert body.startswith("{ " + legacy.typed_select_check("IVGALT.rdf_props"))
    assert body.endswith("Quit ##class(Graph.KG.Cypher.TypedProps).TypedT(v, g, s, k) }")


#: reader -> (the table its globals stand for, the TypedProps call it ends in, or None for a body read inline)
TYPED_READERS = {"CY_TYPED_ID": ("rdf_props", None), "CY_SORT_ID": ("rdf_props", None),
                 "CY_RPROP_T": ("rdf_edges", None), "CY_PROPS_MAP_T": ("rdf_props", None),
                 "CY_TYPED_T": ("rdf_props", "TypedT(v, g, s, k)"),
                 "CY_PKIND_T": ("rdf_props", "PKind(g, s, k)"),
                 "CY_PJSON_T": ("rdf_props", None),
                 "CY_RPROPS_MAP_T": ("rdf_edges", "RPropsMap(j, g, s, p, o, ek)"),
                 "CY_RPJSON_T": ("rdf_edges", "RLeafJson(j, g, s, p, o, ek, lf)")}
TYPED_WRITERS = {"CY_STAGE_PROP_T": ("rdf_props", "u"), "CY_STAGE_QUAL_T": ("rdf_edges", "u"),
                 "CY_SET_PROP_T": ("rdf_props", "iu"), "CY_SET_QUAL_T": ("rdf_edges", "iu"),
                 "CY_QMERGE_T": ("rdf_edges", "u"),
                 "CY_MARK_PROP_T": ("rdf_props", "i")}


def _ddl(schema, name):
    ddl = [d for d in GraphSchema.get_procedures_sql_list(schema) if f"FUNCTION {schema}.{name}(" in d]
    assert len(ddl) == 1, name
    return ddl[0][ddl[0].index("{"):]


@pytest.mark.parametrize("name", sorted(TYPED_READERS))
def test_a_typed_reader_checks_select_on_its_table_first(name):
    """4.6.0 R280, spec 266 SC-005: the body starts with the inline check of the table its globals stand for
    (legacy.typed_select_check: %All, or this process's pass of the last second, or RequireSelect), then reads the row
    and marker itself or makes one TypedProps call, so a value costs no call beyond the function's own."""
    from iris_vector_graph._engine import legacy

    table, call = TYPED_READERS[name]
    for schema in ("Graph_KG", "IVGALT"):
        body = _ddl(schema, name).strip()
        assert body.startswith("{ " + legacy.typed_select_check(f"{schema}.{table}")), body[:300]
        rest = body[len("{ " + legacy.typed_select_check(f"{schema}.{table}")):]
        if call:
            assert rest == f"Quit ##class(Graph.KG.Cypher.TypedProps).{call} }}", rest
        else:
            assert "##class(Graph.KG.Cypher.TypedProps)" not in rest.replace("##class(Graph.KG.Cypher.TypedProps).RowLayout(", "")


@pytest.mark.parametrize("name", sorted(TYPED_WRITERS))
def test_a_typed_writer_checks_select_and_the_write_before_it_calls_anything(name):
    """4.6.0 R280, R289: SELECT and the write privileges on the table whose rows the marker describes, before
    TypedStore."""
    table, actions = TYPED_WRITERS[name]
    body = _ddl("IVGALT", name)
    assert body.startswith(f'{{ Do ##class(Graph.KG.SqlPrivilege).RequireSelect("IVGALT.{table}") '
                           f'Do ##class(Graph.KG.SqlPrivilege).RequireWrite("IVGALT.{table}", "{actions}") '
                           "Do ##class(Graph.KG.TypedStore).CheckDeployed() "), body


def test_prop_set_t_checks_select_then_update_before_it_reads_the_row():
    assert _ddl("IVGALT", "Prop_SetT").startswith('{ Do ##class(Graph.KG.SqlPrivilege).RequireSelect("IVGALT.rdf_props") ')
    from iris_vector_graph._engine.class_deploy import packaged_class_dir, read_class_sources

    src = read_class_sources(packaged_class_dir())["Graph.KG.TypedPropWrite"]
    body = src[src.index("ClassMethod SetValT("):]
    assert body.index('RequireWrite(..#TABLE, "u")') < body.index("TypedProps).Row(")


@pytest.mark.parametrize("name", ["CY_TYPED_ID", "CY_SORT_ID"])
def test_row_readers_key_their_layout_by_the_schemas_table(name):
    """The deploy's rewrite names the IVG Schema's table in the reader's body, and the layout is keyed by
    ($Namespace, that table), so a process reading Graph_KG.rdf_props and IVGALT.rdf_props of one namespace keeps one
    layout for each."""
    for schema in ("Graph_KG", "IVGALT"):
        body = _ddl(schema, name)
        assert f'$Get(^||IVG.TypedRead("L", $Namespace, "{schema}.rdf_props"))' in body
        assert f'##class(Graph.KG.Cypher.TypedProps).RowLayout("{schema}.rdf_props")' in body
    from iris_vector_graph._engine.class_deploy import packaged_class_dir, read_class_sources

    from iris_vector_graph._engine import legacy

    src = legacy._code(read_class_sources(packaged_class_dir())["Graph.KG.Cypher.TypedProps"])
    assert src.count('^||IVG.TypedRead("L", $Namespace, pTable)') == 3  # RowLayout's $Data and Set, Row's $Get
    assert "PropWrite).Layout" not in src and "%Dictionary.CompiledClass" not in src


@pytest.mark.parametrize("name", ["CY_TYPED_AT", "CY_RPROP_AT"])
def test_the_as_of_readers_read_only_their_arguments(name):
    """Spec 266 T055: an as-of read passes each scratch row's markers to CY_TYPED_AT / CY_RPROP_AT as arguments, so
    they read no global (the live markers are not the revision's) and check no table (the scratch rows are the
    reader's own)."""
    ddl = _functions()[name][0]
    body = ddl[ddl.index("{"):]
    assert "^" not in body and "RequireSelect" not in body and "%IVGTyped" not in body
