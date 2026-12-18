"""Data Catalog: every table in the connected database with what is known about it.

Unlike /column-descriptions (which only lists columns that already have text), this starts from the
real schema, so undocumented tables and columns show up too, together with row counts, types, keys,
coverage, table notes and tags.
"""
import csv
import io
import json
import logging
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import inspect, text

import knowledge as kb
from auth import get_current_user
from dependencies import get_current_org, require_permission
from models import CatalogTableMeta, ColumnDescription, get_db

logger = logging.getLogger(__name__)
router = APIRouter()

MAX_TABLES = 200
MAX_TAGS = 8


def _clean_tags(tags) -> List[str]:
    out: List[str] = []
    for t in tags or []:
        t = " ".join(str(t).split())[:30].lower()
        if t and t not in out:
            out.append(t)
    return out[:MAX_TAGS]


def _row_count(engine, table: str) -> Optional[int]:
    """Exact count, or the planner estimate on PostgreSQL for big tables. None if it cannot be had."""
    try:
        with engine.connect() as con:
            if engine.dialect.name == "postgresql":
                est = con.execute(text("SELECT reltuples::bigint FROM pg_class WHERE oid = to_regclass(:t)"),
                                  {"t": engine.dialect.identifier_preparer.quote(table)}).scalar()
                if est and est > 100_000:
                    return int(est)
            q = engine.dialect.identifier_preparer.quote(table)
            return int(con.execute(text(f"SELECT COUNT(*) FROM {q}")).scalar() or 0)
    except Exception as exc:
        logger.info("[catalog] row count failed for %s: %s", table, exc)
        return None


def _meta_map(org_id: int) -> dict:
    with get_db() as db:
        rows = db.query(CatalogTableMeta).filter_by(org_id=org_id).all()
        return {r.table_name: {"description": r.description or "", "owner": r.owner or "",
                               "tags": json.loads(r.tags or "[]")} for r in rows}


def _desc_rows(org_id: int, table: Optional[str] = None) -> list:
    with get_db() as db:
        q = db.query(ColumnDescription).filter_by(org_id=org_id)
        if table:
            q = q.filter_by(table_name=table)
        return [{"table_name": r.table_name, "column_name": r.column_name, "description": r.description or "",
                 "generated_by": r.generated_by or "ai", "generated_at": r.generated_at,
                 "sample_values": r.sample_values} for r in q.all()]


def _freshness(org_id: int) -> dict:
    try:
        from models import engine as admin_engine
        with admin_engine.connect() as con:
            rows = con.execute(text("SELECT table_name, last_updated FROM table_freshness WHERE org_id = :o"),
                               {"o": org_id}).fetchall()
        return {r[0]: str(r[1]) for r in rows}
    except Exception:
        return {}


def _need_table(db, table: str) -> None:
    if table not in db.list_tables():
        raise HTTPException(status_code=404, detail=f"There is no table called '{table}'.")


def _db(org):
    try:
        return kb._manager(org)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/catalog/overview")
async def catalog_overview(org=Depends(get_current_org), user=Depends(get_current_user)):
    from starlette.concurrency import run_in_threadpool

    def work():
        db = _db(org)
        try:
            engine = db.get_engine()
            insp = inspect(engine)
            tables = sorted(db.list_tables())[:MAX_TABLES]
            descs = _desc_rows(org.id)
            by_table: dict = {}
            for d in descs:
                by_table.setdefault(d["table_name"], []).append(d)
            meta = _meta_map(org.id)
            fresh = _freshness(org.id)
            out = []
            for t in tables:
                try:
                    ncols = len(insp.get_columns(t))
                except Exception:
                    ncols = 0
                ds = [d for d in by_table.get(t, []) if d["description"]]
                m = meta.get(t, {"description": "", "owner": "", "tags": []})
                out.append({
                    "table_name": t, "rows": _row_count(engine, t), "column_count": ncols,
                    "documented": min(len(ds), ncols) if ncols else len(ds),
                    "ai": sum(1 for d in ds if d["generated_by"] == "ai"),
                    "manual": sum(1 for d in ds if d["generated_by"] == "manual"),
                    "last_updated": fresh.get(t), **m,
                })
            return out
        finally:
            db.close()

    tables = await run_in_threadpool(work)
    cols = sum(t["column_count"] for t in tables)
    documented = sum(t["documented"] for t in tables)
    return {"tables": tables, "summary": {
        "tables": len(tables), "columns": cols, "documented": documented,
        "coverage_pct": round(100.0 * documented / cols) if cols else 0,
        "tables_without_notes": sum(1 for t in tables if not t["description"]),
        "tables_undocumented": sum(1 for t in tables if t["documented"] == 0),
    }}


@router.get("/catalog/tables/{table}")
async def catalog_table(table: str, org=Depends(get_current_org), user=Depends(get_current_user)):
    from starlette.concurrency import run_in_threadpool
    hide_samples = kb.user_has_data_rules(org, user)

    def work():
        db = _db(org)
        try:
            _need_table(db, table)
            insp = inspect(db.get_engine())
            pk = set((insp.get_pk_constraint(table) or {}).get("constrained_columns") or [])
            fks = {c: f"{fk['referred_table']}.{fk['referred_columns'][0]}"
                   for fk in insp.get_foreign_keys(table)
                   for c in fk.get("constrained_columns", []) if fk.get("referred_columns")}
            have = {d["column_name"]: d for d in _desc_rows(org.id, table)}
            cols = []
            for c in insp.get_columns(table):
                d = have.get(c["name"])
                samples = None
                if d and d["sample_values"] and not hide_samples:
                    samples = d["sample_values"]
                cols.append({
                    "column_name": c["name"], "data_type": str(c.get("type")), "nullable": bool(c.get("nullable", True)),
                    "primary_key": c["name"] in pk, "references": fks.get(c["name"]),
                    "description": d["description"] if d else "", "generated_by": d["generated_by"] if d else None,
                    "sample_values": samples,
                })
            return cols
        finally:
            db.close()

    cols = await run_in_threadpool(work)
    meta = _meta_map(org.id).get(table, {"description": "", "owner": "", "tags": []})
    return {"table_name": table, "columns": cols, **meta}


class TableMetaIn(BaseModel):
    description: str = Field("", max_length=2000)
    owner: str = Field("", max_length=255)
    tags: List[str] = []

    @field_validator("description", "owner")
    @classmethod
    def _strip(cls, v: str) -> str:
        return (v or "").strip()


@router.put("/catalog/tables/{table}")
async def save_table_meta(table: str, body: TableMetaIn, org=Depends(get_current_org),
                          user=Depends(require_permission("WRITE_DATA"))):
    db = _db(org)
    try:
        _need_table(db, table)
    finally:
        db.close()
    tags = _clean_tags(body.tags)
    with get_db() as s:
        row = s.query(CatalogTableMeta).filter_by(org_id=org.id, table_name=table).first()
        if not row:
            row = CatalogTableMeta(org_id=org.id, table_name=table)
            s.add(row)
        row.description, row.owner, row.tags = body.description, body.owner, json.dumps(tags)
        row.updated_at = datetime.utcnow()
    return {"table_name": table, "description": body.description, "owner": body.owner, "tags": tags}


@router.post("/catalog/generate-missing")
async def generate_missing(background_tasks: BackgroundTasks, org=Depends(get_current_org),
                           user=Depends(require_permission("WRITE_DATA"))):
    """Queue AI descriptions for every table that has none yet. Existing text, including manual edits, is untouched."""
    from dependencies import get_org_connection_string
    from column_describer import generate_and_store_descriptions
    conn = get_org_connection_string(org)
    if not conn:
        raise HTTPException(status_code=400, detail="No database configured.")
    db = _db(org)
    try:
        tables = db.list_tables()
    finally:
        db.close()
    done = {d["table_name"] for d in _desc_rows(org.id) if d["description"]}
    todo = [t for t in sorted(tables) if t not in done][:MAX_TABLES]
    for t in todo:
        background_tasks.add_task(generate_and_store_descriptions, org.id, t, conn, False)
    return {"queued": todo}


@router.get("/catalog/export")
async def export_catalog(format: str = Query("csv", pattern="^(csv|md)$"),
                         org=Depends(get_current_org), user=Depends(get_current_user)):
    """The whole catalog as a CSV (one row per column) or a Markdown document."""
    from starlette.concurrency import run_in_threadpool

    def work():
        db = _db(org)
        try:
            insp = inspect(db.get_engine())
            return {t: [(c["name"], str(c.get("type"))) for c in insp.get_columns(t)]
                    for t in sorted(db.list_tables())[:MAX_TABLES]}
        finally:
            db.close()

    schema = await run_in_threadpool(work)
    meta = _meta_map(org.id)
    desc = {(d["table_name"], d["column_name"]): d["description"] for d in _desc_rows(org.id)}
    if format == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["table", "table_description", "tags", "column", "type", "description"])
        for t, cols in schema.items():
            m = meta.get(t, {})
            for name, typ in cols:
                w.writerow([t, m.get("description", ""), ", ".join(m.get("tags", [])), name, typ, desc.get((t, name), "")])
        return PlainTextResponse(buf.getvalue(), media_type="text/csv",
                                 headers={"Content-Disposition": 'attachment; filename="data-catalog.csv"'})
    lines = ["# Data catalog", ""]
    for t, cols in schema.items():
        m = meta.get(t, {})
        lines += [f"## {t}", ""]
        if m.get("description"):
            lines += [m["description"], ""]
        if m.get("tags"):
            lines += ["Tags: " + ", ".join(m["tags"]), ""]
        lines += ["| Column | Type | Description |", "|---|---|---|"]
        for name, typ in cols:
            d = desc.get((t, name), "").replace("|", "\\|").replace("\n", " ")
            lines.append(f"| {name} | {typ} | {d} |")
        lines.append("")
    return PlainTextResponse("\n".join(lines), media_type="text/markdown",
                             headers={"Content-Disposition": 'attachment; filename="data-catalog.md"'})
