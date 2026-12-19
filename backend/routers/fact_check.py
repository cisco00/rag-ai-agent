"""POST /fact-check — the deeper check of an answer (SQL review + claim check), run after the answer is shown."""
import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

import fact_check as fc
import knowledge as kb
from auth import get_current_user
from dependencies import get_current_org

logger = logging.getLogger(__name__)
router = APIRouter()


class FactCheckIn(BaseModel):
    question: str = Field("", max_length=2000)
    response: str = Field(..., min_length=1, max_length=30000)
    sql_query: str = Field("", max_length=6000)


def _schema_text(org, sql: str) -> str:
    try:
        import data_health
        schema = {t["name"]: t["columns"] for t in kb.list_schema(org)}
        used = data_health.tables_in_sql(sql, list(schema)) if sql else []
        return "\n".join(f"{t}: " + ", ".join(f"{c['name']} ({c['type']})" for c in schema[t]) for t in used if t in schema)
    except Exception as exc:
        logger.info("[fact-check] schema text skipped: %s", exc)
        return ""


def _work(org, user, body: FactCheckIn) -> dict:
    restricted = kb.user_has_data_rules(org, user)
    rows = None
    if body.sql_query.strip() and not restricted:
        try:
            rows = kb.run_rows(org, body.sql_query, max_rows=200)
        except Exception as exc:
            logger.info("[fact-check] could not re-run the SQL: %s", exc)
    try:
        from llm_client import simple_completion as llm
    except Exception:
        llm = None
    sample = ""
    if rows:
        import json
        sample = json.dumps(rows[:3], default=str)
    return fc.full_check(body.question, body.response, body.sql_query, rows,
                         schema_text=_schema_text(org, body.sql_query), sample=sample,
                         llm=llm, share_rows_with_llm=not restricted)


@router.post("/fact-check")
async def fact_check_answer(body: FactCheckIn, org=Depends(get_current_org), user=Depends(get_current_user)):
    try:
        return await run_in_threadpool(_work, org, user, body)
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("[fact-check] failed: %s", exc)
        raise HTTPException(status_code=500, detail="The check could not be completed.")
