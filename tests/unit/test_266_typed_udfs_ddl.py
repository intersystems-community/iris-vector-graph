"""Spec 266 T015: the typed SQL functions are in the install list, under new names only, as DDL the DB-API accepts."""

from __future__ import annotations

import re

import pytest

from iris_vector_graph.schema import GraphSchema

NEW = ("CY_TYPED_T", "CY_PKIND_T", "CY_PROPS_MAP_T", "CY_RPROP_T", "CY_RPROPS_MAP_T", "CY_SORT_T", "CY_JCMP_T", "Prop_SetT",
       "CY_QSET_T", "CY_TYPED_ID", "CY_SORT_ID", "CY_STAGE_PROP_T", "CY_STAGE_QUAL_T", "CY_SET_PROP_T", "CY_SET_QUAL_T")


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
    ddl = [d for d in GraphSchema.get_procedures_sql_list("IVGALT") if "CY_TYPED_T(" in d and "FUNCTION" in d]
    assert ddl and "IVGALT.CY_TYPED_T(" in ddl[0]
    assert '##class(Graph.KG.Cypher.TypedProps).TypedTChecked(v, g, s, k, "IVGALT.rdf_props")' in ddl[0]


#: reader -> (its TypedProps method, its arguments before the table, the table its globals stand for)
TYPED_READERS = {"CY_TYPED_ID": ("TypedIdChecked", "id", "rdf_props"),
                 "CY_SORT_ID": ("SortIdChecked", "id", "rdf_props"),
                 "CY_TYPED_T": ("TypedTChecked", "v, g, s, k", "rdf_props"),
                 "CY_PKIND_T": ("PKindChecked", "g, s, k", "rdf_props"),
                 "CY_PROPS_MAP_T": ("PropsMapChecked", "nid, tbl, gid", "rdf_props"),
                 "CY_RPROP_T": ("RPropChecked", "j, g, s, p, o, ek, lf", "rdf_edges"),
                 "CY_RPROPS_MAP_T": ("RPropsMapChecked", "j, g, s, p, o, ek", "rdf_edges")}
TYPED_WRITERS = {"CY_STAGE_PROP_T": ("rdf_props", "u"), "CY_STAGE_QUAL_T": ("rdf_edges", "u"),
                 "CY_SET_PROP_T": ("rdf_props", "iu"), "CY_SET_QUAL_T": ("rdf_edges", "iu")}


def _ddl(schema, name):
    ddl = [d for d in GraphSchema.get_procedures_sql_list(schema) if f"FUNCTION {schema}.{name}(" in d]
    assert len(ddl) == 1, name
    return ddl[0][ddl[0].index("{"):]


@pytest.mark.parametrize("name", sorted(TYPED_READERS))
def test_a_typed_reader_is_one_call_of_the_method_that_checks_its_table(name):
    """4.6.0 R280, spec 266 SC-005: the body is one call, so a value costs one method call; the method checks SELECT
    on the table it is given before it reads (tests/unit/test_460_r280_sql_readers_check_select.py), and the body
    names no global."""
    method, args, table = TYPED_READERS[name]
    for schema in ("Graph_KG", "IVGALT"):
        body = _ddl(schema, name).strip()
        assert body == f'{{ Quit ##class(Graph.KG.Cypher.TypedProps).{method}({args}, "{schema}.{table}") }}', body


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
    """The deploy's rewrite names the IVG Schema's table in the reader's argument, and TypedProps keys the layout by
    ($Namespace, that table), so a process reading Graph_KG.rdf_props and IVGALT.rdf_props of one namespace keeps one
    layout for each."""
    method = TYPED_READERS[name][0]
    for schema in ("Graph_KG", "IVGALT"):
        assert f'##class(Graph.KG.Cypher.TypedProps).{method}(id, "{schema}.rdf_props")' in _ddl(schema, name)
    from iris_vector_graph._engine.class_deploy import packaged_class_dir, read_class_sources

    from iris_vector_graph._engine import legacy

    src = legacy._code(read_class_sources(packaged_class_dir())["Graph.KG.Cypher.TypedProps"])
    # RowLayout's $Data and Set, and the $Get of Row, TypedIdChecked and SortIdChecked
    assert src.count('^||IVG.TypedRead("L", $Namespace, pTable)') == 5
    assert "PropWrite).Layout" not in src and "%Dictionary.CompiledClass" not in src
