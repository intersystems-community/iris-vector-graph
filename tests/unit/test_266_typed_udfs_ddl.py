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
    ddl = [d for d in GraphSchema.get_procedures_sql_list("IVGALT") if "CY_TYPED_T(" in d and "FUNCTION" in d]
    assert ddl and "IVGALT.CY_TYPED_T(" in ddl[0] and "^IVG.PropType" in ddl[0]


@pytest.mark.parametrize("name", ["CY_TYPED_ID", "CY_SORT_ID"])
def test_row_readers_key_their_layout_by_the_schemas_table(name):
    """The deploy's rewrite names the IVG Schema's table in the layout cache key and in RowLayout's argument, so a
    process reading Graph_KG.rdf_props and IVGALT.rdf_props of one namespace keeps one layout for each."""
    for schema in ("Graph_KG", "IVGALT"):
        ddl = [d for d in GraphSchema.get_procedures_sql_list(schema) if f"FUNCTION {schema}.{name}(" in d]
        assert len(ddl) == 1
        assert f'^||IVG.TypedRead("L", $Namespace, "{schema}.rdf_props")' in ddl[0]
        assert f'##class(Graph.KG.Cypher.TypedProps).RowLayout("{schema}.rdf_props")' in ddl[0]
        assert "PropWrite).Layout" not in ddl[0]
