import contextlib
import types

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from tests.kb_env import kbenv, run  # noqa: F401


@pytest.fixture
def cat(kbenv, monkeypatch):
    import models
    from routers import catalog
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(eng, tables=[models.ColumnDescription.__table__, models.CatalogTableMeta.__table__])
    S = sessionmaker(bind=eng, expire_on_commit=False)

    @contextlib.contextmanager
    def gdb():
        s = S()
        try:
            yield s
            s.commit()
        finally:
            s.close()
    monkeypatch.setattr(catalog, "get_db", gdb)
    monkeypatch.setattr(catalog, "_freshness", lambda org_id: {})
    monkeypatch.setattr(catalog.kb, "user_has_data_rules", lambda o, u: False)
    return types.SimpleNamespace(c=catalog, env=kbenv, gdb=gdb, models=models)


def test_overview_lists_undocumented_tables_with_counts(cat):
    out = run(cat.c.catalog_overview(cat.env.org, cat.env.user))
    t = next(x for x in out["tables"] if x["table_name"] == "orders")
    assert t["rows"] == 6 and t["column_count"] == 5 and t["documented"] == 0
    assert out["summary"]["coverage_pct"] == 0 and out["summary"]["tables_undocumented"] >= 1


def test_table_notes_and_tags_roundtrip_and_cleaning(cat):
    body = cat.c.TableMetaIn(description="  One row per order  ", owner="Finance", tags=["Sales", "sales", " Core  Data ", ""])
    saved = run(cat.c.save_table_meta("orders", body, cat.env.org, cat.env.user))
    assert saved["tags"] == ["sales", "core data"] and saved["description"] == "One row per order"
    t = run(cat.c.catalog_table("orders", cat.env.org, cat.env.user))
    assert t["description"] == "One row per order" and t["owner"] == "Finance"
    # other organisations do not see it
    assert cat.c._meta_map(2) == {}


def test_table_detail_includes_columns_without_descriptions(cat):
    with cat.gdb() as s:
        s.add(cat.models.ColumnDescription(org_id=1, table_name="orders", column_name="region",
                                           description="Sales region", generated_by="manual", sample_values='["West"]'))
    t = run(cat.c.catalog_table("orders", cat.env.org, cat.env.user))
    by = {c["column_name"]: c for c in t["columns"]}
    assert by["id"]["primary_key"] and by["region"]["description"] == "Sales region"
    assert by["status"]["description"] == "" and by["status"]["generated_by"] is None
    assert by["region"]["sample_values"] == '["West"]'
    ov = run(cat.c.catalog_overview(cat.env.org, cat.env.user))
    assert next(x for x in ov["tables"] if x["table_name"] == "orders")["documented"] == 1


def test_sample_values_hidden_for_users_with_data_rules(cat, monkeypatch):
    with cat.gdb() as s:
        s.add(cat.models.ColumnDescription(org_id=1, table_name="orders", column_name="region",
                                           description="x", sample_values='["West"]'))
    monkeypatch.setattr(cat.c.kb, "user_has_data_rules", lambda o, u: True)
    t = run(cat.c.catalog_table("orders", cat.env.org, cat.env.user))
    assert all(c["sample_values"] is None for c in t["columns"])


def test_unknown_table_is_404_and_export_works(cat):
    with pytest.raises(HTTPException) as e:
        run(cat.c.catalog_table("nope", cat.env.org, cat.env.user))
    assert e.value.status_code == 404
    csv_ = run(cat.c.export_catalog("csv", cat.env.org, cat.env.user)).body.decode()
    assert csv_.splitlines()[0].startswith("table,table_description") and "orders" in csv_
    md = run(cat.c.export_catalog("md", cat.env.org, cat.env.user)).body.decode()
    assert "## orders" in md and "| Column | Type | Description |" in md
