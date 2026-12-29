import os
"""
routers/analytics.py — Data analytics, forecasting, and anomaly detection.
"""

import json
import logging
from fastapi import APIRouter, HTTPException, Depends, Query as QueryParam
from fastapi.concurrency import run_in_threadpool
import re
from friendly_errors import humanize  # plain-language errors

# Accepts letters, digits, underscores, hyphens, spaces, and dots —
# all characters commonly found in CSV-imported table/column names.
# Double-quoting the result keeps every such name safe in SQL.
_SAFE_IDENT_RE = re.compile(r'^[a-zA-Z_][a-zA-Z0-9_ \-\.]*$')

def _safe_identifier(name: str) -> str:
    """Validate and double-quote a SQL identifier to prevent injection.

    Supports table/column names that contain hyphens, spaces, or dots
    (e.g. ``Healthcare-Insurance-Sample-Data``) in addition to the
    standard alphanumeric+underscore names.  Double-quoting the result
    makes any such name safe for use in SQL without further escaping.
    """
    # Embedded double-quotes would break the quoting scheme — reject them.
    if not name or '"' in name or '\x00' in name:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid identifier: '{name}'."
        )
    if not _SAFE_IDENT_RE.match(name):
        raise HTTPException(
            status_code=400,
            detail=(
                f"Invalid identifier: '{name}'. "
                "Identifiers may contain letters, numbers, underscores, hyphens, spaces, and dots."
            )
        )
    return f'"{name}"'

from database import DatabaseManager
from dependencies import (
    get_current_org, get_org_connection_string, get_cached_schema_summary,
    require_permission
)
from auth import get_current_user
from models import get_org_history, get_db, QueryHistory, AnalyticsSnapshot
from typing import Optional
from schemas import (
    ForecastRequest, AnomalyRequest, CorrelationRequest, SuggestQueriesResponse,
    ClusterRequest, InsightRequest,
    RegressionRequest, ClassificationRequest, PCARequest, HypothesisRequest,
)
from pydantic import BaseModel as _BM

class SnapshotSaveRequest(_BM):
    name:          str
    analysis_type: str           # forecast | anomaly | correlation | cluster
    config:        dict          # form inputs
    result:        dict          # full API response payload
    engine:        Optional[str] = None

logger = logging.getLogger(__name__)
router = APIRouter()

# ── Routes ──

@router.post("/analytics/forecast")
async def get_forecast(request: ForecastRequest, org=Depends(get_current_org),
                       user=Depends(require_permission("VIEW_ADVANCED"))):
    """Generate a time-series forecast."""
    try:
        db_conn = get_org_connection_string(org)
        if not db_conn:
            raise HTTPException(status_code=400, detail="No database or file configured for this organization.")
            
        import pandas as pd
        db_manager = DatabaseManager(connection_string=db_conn)
        
        tbl = _safe_identifier(request.table_name)
        date_col = _safe_identifier(request.date_column)
        val_col = _safe_identifier(request.value_column)
        query = f"SELECT {date_col}, {val_col} FROM {tbl} ORDER BY {date_col} DESC LIMIT 10000"
        # Offload blocking SQL read
        df = await run_in_threadpool(pd.read_sql, query, db_manager.get_engine())
        db_manager.close()
        
        from analytics import perform_forecast
        # Offload heavy forecasting computation
        result = await run_in_threadpool(
            perform_forecast, 
            df, 
            request.date_column, 
            request.value_column, 
            request.periods, 
            request.freq
        )
        
        if isinstance(result, dict) and "error" in result:
             raise HTTPException(status_code=400, detail=result["error"])

        # New response shape: {"chart": [...], "stats": {...}}
        # Old shape was a plain list — keep backward compat
        if isinstance(result, list):
            return {"chart": result, "stats": {}}
        return result

    except HTTPException:
        raise
    except Exception as e:
         logger.error(f"Forecast failed: {e}", exc_info=True)
         raise HTTPException(status_code=500, detail="Forecasting engine failed. Please verify that your date and value columns are correctly formatted.")


@router.post("/analytics/anomaly")
async def get_anomalies(request: AnomalyRequest, org=Depends(get_current_org),
                        user=Depends(require_permission("VIEW_ADVANCED"))):
    """Detect anomalies — univariate (single column) or multivariate (2–4 columns)."""
    try:
        db_conn = get_org_connection_string(org)
        if not db_conn:
             raise HTTPException(status_code=400, detail="No database or file configured for this organization.")

        import pandas as pd
        db_manager = DatabaseManager(connection_string=db_conn)

        tbl = _safe_identifier(request.table_name)

        # Determine which columns to SELECT
        if request.multivariate and request.columns and len(request.columns) >= 2:
            cols_to_fetch = list({request.value_column, *request.columns})  # deduplicate
        else:
            cols_to_fetch = [request.value_column]

        select_clause = ", ".join(_safe_identifier(c) for c in cols_to_fetch)
        query = f"SELECT {select_clause} FROM {tbl} LIMIT 10000"

        df = await run_in_threadpool(pd.read_sql, query, db_manager.get_engine())
        db_manager.close()

        from analytics import detect_anomalies
        result = await run_in_threadpool(
            detect_anomalies,
            df,
            request.value_column,
            request.contamination,
            request.columns if request.multivariate else None,
            request.multivariate,
        )

        if isinstance(result, dict) and "error" in result:
             raise HTTPException(status_code=400, detail=result["error"])

        return result

    except HTTPException:
        raise
    except Exception as e:
         logger.error(f"Anomaly detection failed: {e}", exc_info=True)
         raise HTTPException(status_code=500, detail="Anomaly detection failed. This usually occurs if there are too few data points or invalid numeric values.")


@router.post("/analytics/correlation")
async def get_correlation_matrix(request: CorrelationRequest, org=Depends(get_current_org),
                                 user=Depends(require_permission("VIEW_ADVANCED"))):
    """Calculate correlation matrix for a table."""
    db_conn = get_org_connection_string(org)
    
    if not db_conn:
         raise HTTPException(status_code=400, detail="No database or file configured for this organization.")
         
    try:
        db_manager = DatabaseManager(connection_string=db_conn)
        if request.table_name not in db_manager.list_tables():
            db_manager.close()
            raise HTTPException(status_code=404, detail=f"Table '{request.table_name}' not found")
            
        import pandas as pd
        if request.columns:
            col_list = ", ".join(_safe_identifier(c) for c in request.columns)
        else:
            col_list = "*"
        tbl = _safe_identifier(request.table_name)
        query = f"SELECT {col_list} FROM {tbl} LIMIT 10000"
        # Offload blocking SQL read
        df = await run_in_threadpool(pd.read_sql, query, db_manager.get_engine())
        db_manager.close()
        
        from analytics import calculate_correlation
        result = await run_in_threadpool(
            calculate_correlation, 
            df, 
            request.columns, 
            request.method
        )
        
        if "error" in result:
            raise HTTPException(status_code=400, detail=result["error"])
            
        return result
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Correlation API failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Correlation calculation failed. Please ensure you have selected columns with numeric data.")


@router.post("/analytics/cluster")
async def get_cluster(request: ClusterRequest, org=Depends(get_current_org),
                      user=Depends(require_permission("VIEW_ADVANCED"))):
    """K-Means cluster analysis on two numeric columns."""
    try:
        db_conn = get_org_connection_string(org)
        if not db_conn:
            raise HTTPException(status_code=400, detail="No database or file configured for this organization.")

        import pandas as pd
        db_manager = DatabaseManager(connection_string=db_conn)

        cols = [request.x_column, request.y_column]
        if request.color_column:
            cols.append(request.color_column)
        col_list = ", ".join(_safe_identifier(c) for c in cols)
        tbl = _safe_identifier(request.table_name)
        query = f"SELECT {col_list} FROM {tbl} LIMIT 10000"
        df = await run_in_threadpool(pd.read_sql, query, db_manager.get_engine())
        db_manager.close()

        from analytics import perform_cluster
        result = await run_in_threadpool(
            perform_cluster, df, request.x_column, request.y_column,
            request.n_clusters, request.color_column
        )

        if isinstance(result, dict) and "error" in result:
            raise HTTPException(status_code=400, detail=result["error"])

        return result

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Cluster failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Clustering failed. Ensure the selected columns contain numeric data.")


@router.post("/analytics/regression")
async def get_regression(request: RegressionRequest, org=Depends(get_current_org),
                         user=Depends(require_permission("VIEW_ADVANCED"))):
    """Multiple linear regression — coefficients, R², RMSE, actual-vs-predicted scatter."""
    try:
        db_conn = get_org_connection_string(org)
        if not db_conn:
            raise HTTPException(status_code=400, detail="No database configured.")
        import pandas as pd
        db_manager = DatabaseManager(connection_string=db_conn)
        cols = [request.target_column] + request.feature_columns
        col_list = ", ".join(_safe_identifier(c) for c in cols)
        tbl = _safe_identifier(request.table_name)
        df = await run_in_threadpool(pd.read_sql, f"SELECT {col_list} FROM {tbl} LIMIT 10000", db_manager.get_engine())
        db_manager.close()
        from analytics import perform_regression
        result = await run_in_threadpool(
            perform_regression, df, request.target_column, request.feature_columns,
            request.test_size, request.include_residuals
        )
        if isinstance(result, dict) and "error" in result:
            raise HTTPException(status_code=400, detail=result["error"])
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Regression route failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Regression analysis failed.")


@router.post("/analytics/classification")
async def get_classification(request: ClassificationRequest, org=Depends(get_current_org),
                              user=Depends(require_permission("VIEW_ADVANCED"))):
    """Random Forest classification — accuracy, per-class metrics, confusion matrix, feature importances."""
    try:
        db_conn = get_org_connection_string(org)
        if not db_conn:
            raise HTTPException(status_code=400, detail="No database configured.")
        import pandas as pd
        db_manager = DatabaseManager(connection_string=db_conn)
        cols = [request.target_column] + request.feature_columns
        col_list = ", ".join(_safe_identifier(c) for c in cols)
        tbl = _safe_identifier(request.table_name)
        df = await run_in_threadpool(pd.read_sql, f"SELECT {col_list} FROM {tbl} LIMIT 10000", db_manager.get_engine())
        db_manager.close()
        from analytics import perform_classification
        result = await run_in_threadpool(
            perform_classification, df, request.target_column, request.feature_columns,
            request.test_size, request.max_depth
        )
        if isinstance(result, dict) and "error" in result:
            raise HTTPException(status_code=400, detail=result["error"])
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Classification route failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Classification analysis failed.")


@router.post("/analytics/pca")
async def get_pca(request: PCARequest, org=Depends(get_current_org),
                  user=Depends(require_permission("VIEW_ADVANCED"))):
    """PCA — explained variance per component, loadings, 2-D scatter of PC1 vs PC2."""
    try:
        db_conn = get_org_connection_string(org)
        if not db_conn:
            raise HTTPException(status_code=400, detail="No database configured.")
        import pandas as pd
        db_manager = DatabaseManager(connection_string=db_conn)
        if request.columns:
            col_list = ", ".join(_safe_identifier(c) for c in request.columns)
        else:
            col_list = "*"
        tbl = _safe_identifier(request.table_name)
        df = await run_in_threadpool(pd.read_sql, f"SELECT {col_list} FROM {tbl} LIMIT 10000", db_manager.get_engine())
        db_manager.close()
        from analytics import perform_pca
        result = await run_in_threadpool(perform_pca, df, request.columns, request.n_components)
        if isinstance(result, dict) and "error" in result:
            raise HTTPException(status_code=400, detail=result["error"])
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"PCA route failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="PCA analysis failed.")


@router.post("/analytics/hypothesis")
async def get_hypothesis(request: HypothesisRequest, org=Depends(get_current_org),
                         user=Depends(require_permission("VIEW_ADVANCED"))):
    """Statistical hypothesis test — t-test, Mann-Whitney U, or chi-square."""
    try:
        db_conn = get_org_connection_string(org)
        if not db_conn:
            raise HTTPException(status_code=400, detail="No database configured.")
        import pandas as pd
        db_manager = DatabaseManager(connection_string=db_conn)
        cols = [request.column1]
        if request.column2:
            cols.append(request.column2)
        col_list = ", ".join(_safe_identifier(c) for c in cols)
        tbl = _safe_identifier(request.table_name)
        df = await run_in_threadpool(pd.read_sql, f"SELECT {col_list} FROM {tbl} LIMIT 10000", db_manager.get_engine())
        db_manager.close()
        from analytics import perform_hypothesis_test
        result = await run_in_threadpool(
            perform_hypothesis_test, df, request.column1, request.column2,
            request.test_type, request.alpha, request.popmean
        )
        if isinstance(result, dict) and "error" in result:
            raise HTTPException(status_code=400, detail=result["error"])
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Hypothesis route failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Hypothesis test failed.")


@router.post("/analytics/insights")
async def get_insights(request: InsightRequest, org=Depends(get_current_org),
                       user=Depends(require_permission("VIEW_ADVANCED"))):
    """
    Generate LLM-powered plain-English insight sentences from analytics stats.
    Returns { insights: ["...", "...", "..."] }
    """
    try:
        from config import get_agent_config
        from llm_client import get_llm_client

        config = get_agent_config()
        try:
            client = get_llm_client(config.model_provider, config)
        except Exception as e:
            logger.warning(f"LLM unavailable for insights: {e}")
            return {"insights": []}

        type_desc = {
            "forecast":    "time-series forecast",
            "anomaly":     "anomaly detection run",
            "correlation": "correlation matrix analysis",
            "cluster":     "K-Means cluster analysis",
        }.get(request.analysis_type, "data analysis")

        stats_text = json.dumps(request.stats, default=str)

        prompt = (
            f"You are a Senior Data Analyst reviewing the results of a {type_desc}. "
            f"Here are the key statistics:\n\n{stats_text}\n\n"
            "Write exactly 3 short, plain-English insight sentences a business user would find valuable. "
            "Each sentence should highlight something meaningful: a trend, risk, anomaly, or action to take. "
            "Be specific — use the numbers. No bullet points, no headers. "
            'Respond ONLY with valid JSON: {"insights": ["sentence1", "sentence2", "sentence3"]}'
        )

        response = await run_in_threadpool(
            client.chat_completion,
            model=config.model_name,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=250,
        )

        content = response.choices[0].message.content
        try:
            from utils import clean_llm_json_content
            data = json.loads(clean_llm_json_content(content))
            insights = [str(i) for i in data.get("insights", [])][:3]
        except Exception:
            # Fallback: treat content as plain text, split into sentences
            insights = [s.strip() for s in content.replace("\n", " ").split(". ") if s.strip()][:3]

        return {"insights": insights}

    except Exception as e:
        logger.error(f"Insights generation failed: {e}", exc_info=True)
        return {"insights": []}


_SUGGESTION_CACHE: dict = {}          # schema fingerprint -> (time, [questions])
_SUGGESTION_TTL = 6 * 3600
_SUGGESTION_TIMEOUT = float(os.getenv("SUGGESTIONS_TIMEOUT", "25"))


def _parse_suggestions(content: str) -> list:
    """Pull up to 4 questions out of whatever the model returned (JSON, fenced JSON, or a plain list)."""
    import re
    from utils import clean_llm_json_content
    text = content or ""
    try:
        data = json.loads(clean_llm_json_content(text))
        qs = data.get("queries", []) if isinstance(data, dict) else data
        if isinstance(qs, list):
            return [str(q).strip() for q in qs if str(q).strip()][:4]
    except Exception:
        pass
    m = re.search(r"\[(.*?)\]", text, re.S)           # a JSON list buried in other text
    if m:
        try:
            qs = json.loads("[" + m.group(1) + "]")
            return [str(q).strip() for q in qs if str(q).strip()][:4]
        except Exception:
            pass
    quoted = re.findall(r'"([^"\n]{15,200}\?)"', text)  # quoted questions in a cut-off reply
    if quoted:
        return quoted[:4]
    lines = [re.sub(r"^[\s\-*\d.)]+", "", l).strip() for l in text.splitlines()]
    return [l for l in lines if l.endswith("?") and len(l) > 15][:4]


def _fallback_suggestions(schema_summary: str) -> list:
    """Generic starters built from table names, so the box is never empty when the model is slow."""
    import re
    tables = re.findall(r"(?im)^\s*(?:table[:\s]+)?[\"`]?([A-Za-z_][\w]{2,40})[\"`]?\s*(?:\(|:|$)", schema_summary or "")
    names = [t for t in dict.fromkeys(tables) if t.lower() not in ("table", "schema", "columns", "column")][:2]
    qs = []
    for t in names:
        pretty = t.replace("_", " ")
        qs += [f"How many records are in {pretty}?", f"Show me the main trends in {pretty}."]
    return qs[:4] or ["What does my data contain?", "Show me a summary of my data."]


@router.get("/analytics/suggested-queries", response_model=SuggestQueriesResponse)
async def get_suggested_queries(org=Depends(get_current_org)):
    """Suggest questions to ask. Cached per data set and never makes the page wait long."""
    import hashlib, time, asyncio
    try:
        conn_str = get_org_connection_string(org)
        if not conn_str:
            return SuggestQueriesResponse(queries=[])
        schema_summary = get_cached_schema_summary(conn_str)
        if not schema_summary:
            return SuggestQueriesResponse(queries=[])

        fp = hashlib.sha256(f"{org.id}|{schema_summary}".encode()).hexdigest()
        hit = _SUGGESTION_CACHE.get(fp)
        if hit and time.time() - hit[0] < _SUGGESTION_TTL:
            return SuggestQueriesResponse(queries=hit[1])

        from config import get_agent_config
        from llm_client import get_llm_client
        config = get_agent_config()
        try:
            client = get_llm_client(config.model_provider, config)
        except Exception as e:
            logger.error(f"Failed to initialize LLM for suggestions: {e}")
            return SuggestQueriesResponse(queries=_fallback_suggestions(schema_summary))

        prompt = (
            "You are a Senior Data Analyst. Based on the following database schema, "
            "generate exactly 4 distinct, insightful, and relevant analytical questions "
            "that a business executive would want to ask about this data.\n\n"
            f"SCHEMA:\n{schema_summary[:6000]}\n\n"
            "Output ONLY a valid JSON object with a single key 'queries' containing a list of 4 strings. "
            "Do not include markdown formatting or any other text.\n"
            'Example: {"queries": ["What are the top 5 products by revenue?", "Show me sales trends over time.", ...]}'
        )
        try:
            response = await asyncio.wait_for(
                run_in_threadpool(client.chat_completion, model=config.model_name,
                                  messages=[{"role": "user", "content": prompt}], max_tokens=1200),
                timeout=_SUGGESTION_TIMEOUT)
            queries = _parse_suggestions(response.choices[0].message.content)
        except asyncio.TimeoutError:
            logger.warning("Suggested questions: the AI took longer than %ss; using starter questions", _SUGGESTION_TIMEOUT)
            return SuggestQueriesResponse(queries=_fallback_suggestions(schema_summary))
        if not queries:
            logger.warning("Suggested questions: could not read the AI's reply; using starter questions")
            return SuggestQueriesResponse(queries=_fallback_suggestions(schema_summary))

        _SUGGESTION_CACHE[fp] = (time.time(), queries)
        if len(_SUGGESTION_CACHE) > 200:
            _SUGGESTION_CACHE.pop(next(iter(_SUGGESTION_CACHE)))
        return SuggestQueriesResponse(queries=queries)

    except Exception as e:
        logger.error(f"Error generating suggested queries: {e}", exc_info=True)
        return SuggestQueriesResponse(queries=[])


# ── Analytics Snapshots ──────────────────────────────────────────────────────

def _snapshot_row(s: AnalyticsSnapshot) -> dict:
    return {
        "id":            s.id,
        "name":          s.name,
        "analysis_type": s.analysis_type,
        "engine":        s.engine,
        "config":        json.loads(s.config),
        "result":        json.loads(s.result),
        "created_at":    s.created_at.isoformat(),
        "updated_at":    s.updated_at.isoformat(),
    }


@router.post("/analytics/snapshots", status_code=201)
async def save_snapshot(
    request: SnapshotSaveRequest,
    org=Depends(get_current_org),
    user=Depends(get_current_user),
):
    """Save (or update if same name+type) an analytics result for the current user."""
    user_id = user.get("id", 0) if user else 0
    with get_db() as db:
        # Upsert by (org_id, user_id, name, analysis_type)
        existing = (
            db.query(AnalyticsSnapshot)
            .filter(
                AnalyticsSnapshot.org_id        == org.id,
                AnalyticsSnapshot.user_id       == user_id,
                AnalyticsSnapshot.name          == request.name,
                AnalyticsSnapshot.analysis_type == request.analysis_type,
            )
            .first()
        )
        if existing:
            existing.config = json.dumps(request.config, default=str)
            existing.result = json.dumps(request.result, default=str)
            existing.engine = request.engine
            db.commit()
            db.refresh(existing)
            return _snapshot_row(existing)
        else:
            snap = AnalyticsSnapshot(
                org_id        = org.id,
                user_id       = user_id,
                name          = request.name,
                analysis_type = request.analysis_type,
                config        = json.dumps(request.config,  default=str),
                result        = json.dumps(request.result,  default=str),
                engine        = request.engine,
            )
            db.add(snap)
            db.commit()
            db.refresh(snap)
            return _snapshot_row(snap)


@router.get("/analytics/snapshots")
async def list_snapshots(
    analysis_type: Optional[str] = None,
    org=Depends(get_current_org),
    user=Depends(get_current_user),
):
    """List all saved snapshots for this org / user, newest first."""
    user_id = user.get("id", 0) if user else 0
    with get_db() as db:
        q = db.query(AnalyticsSnapshot).filter(
            AnalyticsSnapshot.org_id  == org.id,
            AnalyticsSnapshot.user_id == user_id,
        )
        if analysis_type:
            q = q.filter(AnalyticsSnapshot.analysis_type == analysis_type)
        rows = q.order_by(AnalyticsSnapshot.updated_at.desc()).all()
        return {"snapshots": [_snapshot_row(r) for r in rows]}


@router.get("/analytics/snapshots/{snapshot_id}")
async def load_snapshot(
    snapshot_id: int,
    org=Depends(get_current_org),
    user=Depends(get_current_user),
):
    """Load a single snapshot by id."""
    user_id = user.get("id", 0) if user else 0
    with get_db() as db:
        snap = db.query(AnalyticsSnapshot).filter(
            AnalyticsSnapshot.id      == snapshot_id,
            AnalyticsSnapshot.org_id  == org.id,
            AnalyticsSnapshot.user_id == user_id,
        ).first()
        if not snap:
            raise HTTPException(status_code=404, detail="Snapshot not found")
        return _snapshot_row(snap)


@router.delete("/analytics/snapshots/{snapshot_id}", status_code=204)
async def delete_snapshot(
    snapshot_id: int,
    org=Depends(get_current_org),
    user=Depends(get_current_user),
):
    """Delete a snapshot."""
    user_id = user.get("id", 0) if user else 0
    with get_db() as db:
        snap = db.query(AnalyticsSnapshot).filter(
            AnalyticsSnapshot.id      == snapshot_id,
            AnalyticsSnapshot.org_id  == org.id,
            AnalyticsSnapshot.user_id == user_id,
        ).first()
        if not snap:
            raise HTTPException(status_code=404, detail="Snapshot not found")
        db.delete(snap)
        db.commit()
    return None


@router.get("/analytics/history")
async def get_history(
    page: int = 1,
    per_page: int = 20,
    search: Optional[str] = None,
    saved_only: bool = False,
    org=Depends(get_current_org),
    user=Depends(get_current_user),
):
    """
    Paginated, searchable query history for the organisation.

    Query params:
      page       – 1-based page number (default 1)
      per_page   – rows per page, max 100 (default 20)
      search     – case-insensitive substring filter on the query text
      saved_only – if true, return only bookmarked queries
    """
    per_page = min(per_page, 100)
    offset = (max(page, 1) - 1) * per_page

    try:
        with get_db() as db:
            q = db.query(QueryHistory).filter(QueryHistory.org_id == org.id)
            if user and user.get("id"):
                q = q.filter(QueryHistory.user_id == user["id"])
            if saved_only:
                q = q.filter(QueryHistory.is_saved == 1)
            if search:
                term = f"%{search}%"
                q = q.filter(QueryHistory.query.ilike(term))

            total = q.count()
            items = q.order_by(QueryHistory.created_at.desc()).offset(offset).limit(per_page).all()

            return {
                "total": total,
                "page": page,
                "per_page": per_page,
                "pages": max(1, -(-total // per_page)),  # ceiling div
                "history": [
                    {
                        "id": h.id,
                        "query": h.query,
                        "response": h.response,
                        "visualization": json.loads(h.visualization) if h.visualization else None,
                        "sql_query": h.sql_query,
                        "created_at": h.created_at.isoformat(),
                        "is_saved": bool(h.is_saved),
                        "saved_title": h.saved_title,
                    }
                    for h in items
                ],
            }
    except Exception as e:
        logger.error(f"Error fetching history: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to fetch history")


# ── Semantic search over query history ───────────────────────────────────────

@router.get("/query-history/semantic-search")
async def semantic_search_queries(
    q: str = QueryParam(""),
    limit: int = QueryParam(10, le=50),
    org=Depends(get_current_org),
    user=Depends(get_current_user),
):
    """
    Find semantically similar queries in this org's query history.

    Uses TF-IDF cosine similarity (scikit-learn) when available; falls back to
    Jaccard word-overlap when sklearn is not installed.  Returns results sorted
    by similarity score, highest first.

    Query params:
      q     – the search phrase
      limit – max results (default 10, max 50)
    """
    if not q or not q.strip():
        return {"results": [], "method": "empty"}

    # Pull up to 500 recent queries for this user/org to build the corpus
    with get_db() as db:
        rows = (
            db.query(QueryHistory)
            .filter(
                QueryHistory.org_id == org.id,
                QueryHistory.user_id == user["id"],
            )
            .order_by(QueryHistory.created_at.desc())
            .limit(500)
            .all()
        )
        for r in rows:
            db.expunge(r)

    if not rows:
        return {"results": [], "method": "empty"}

    queries_text = [r.query for r in rows]

    try:
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.metrics.pairwise import cosine_similarity
        import numpy as np

        all_texts = [q.strip()] + queries_text
        vec = TfidfVectorizer(ngram_range=(1, 2), stop_words="english", max_features=8000)
        tfidf = vec.fit_transform(all_texts)
        scores: np.ndarray = cosine_similarity(tfidf[0:1], tfidf[1:])[0]
        top_idx = np.argsort(scores)[::-1][:limit]

        results = []
        for idx in top_idx:
            if scores[idx] < 0.05:
                break
            r = rows[int(idx)]
            results.append(
                {
                    "id": r.id,
                    "query": r.query,
                    "sql_query": r.sql_query,
                    "created_at": r.created_at.isoformat(),
                    "similarity": round(float(scores[idx]), 4),
                }
            )
        return {"results": results, "method": "tfidf"}

    except ImportError:
        # Fallback: Jaccard word-overlap score
        q_words = set(q.lower().split())
        scored = []
        for r in rows:
            rw = set(r.query.lower().split())
            union = q_words | rw
            score = len(q_words & rw) / len(union) if union else 0.0
            if score > 0:
                scored.append((score, r))
        scored.sort(reverse=True)
        return {
            "results": [
                {
                    "id": r.id,
                    "query": r.query,
                    "sql_query": r.sql_query,
                    "created_at": r.created_at.isoformat(),
                    "similarity": round(score, 4),
                }
                for score, r in scored[:limit]
            ],
            "method": "word_overlap",
        }
    except Exception as exc:
        logger.warning(f"[semantic-search] failed: {exc}")
        return {"results": [], "method": "error", "error": humanize(exc)}


# ── AI Chart Builder ──────────────────────────────────────────────────────────

class AiChartBuilderRequest(_BM):
    prompt: str
    table_hint: Optional[str] = None   # optional table to focus on

@router.post("/analytics/ai-chart-builder")
async def ai_chart_builder(
    request: AiChartBuilderRequest,
    org=Depends(get_current_org),
    user=Depends(get_current_user),
):
    """
    Natural language → SQL → preview data ready to pin as a dashboard card.

    Returns:
        sql_query    – the generated SELECT
        data         – up to 50 rows as list[dict]
        columns      – column names
        visualization – suggested chart config (type, x, y, …)
        title        – short card title derived from the prompt
        response_text – LLM narrative
    """
    from dependencies import get_org_connection_string
    conn_str = get_org_connection_string(org)
    if not conn_str:
        raise HTTPException(status_code=400, detail="No database configured.")

    schema_summary = get_cached_schema_summary(conn_str)

    # Augment prompt: ask the agent to stay concise and chart-friendly
    table_ctx = f" Focus on the table '{request.table_hint}'." if request.table_hint else ""
    chart_prompt = (
        f"{request.prompt}{table_ctx} "
        "Return data suitable for a chart. Keep the result to at most 50 rows, "
        "ordered so a time-series or ranked chart reads naturally."
    )

    try:
        from main import AnalyticsAgent
        agent = AnalyticsAgent(
            connection_string=conn_str,
            schema_summary=schema_summary,
        )
        result = await run_in_threadpool(agent.run_query, chart_prompt)
    except Exception as exc:
        logger.error(f"[ai-chart-builder] agent failed: {exc}")
        raise HTTPException(status_code=500, detail=f"Chart generation failed: {exc}")

    # Clamp data to 50 rows
    data = result.get("data") or []
    if len(data) > 50:
        data = data[:50]

    return {
        "sql_query":     result.get("sql_query", ""),
        "data":          data,
        "columns":       result.get("columns", []),
        "visualization": result.get("visualization"),
        "title":         request.prompt[:80],
        "response_text": result.get("response", ""),
    }
