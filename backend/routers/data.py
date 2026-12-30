"""
routers/data.py — routes migrated from monolithic api.py
"""

import os, io, json, math, time, threading, asyncio
from pathlib import Path
from typing import List, Optional, Any, Dict
from datetime import datetime, timedelta
import logging

from fastapi import APIRouter, BackgroundTasks, HTTPException, Depends, UploadFile, File, Form, Header, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse, FileResponse
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from models import (
    get_org_by_api_key, create_org, update_org_db, update_branding,
    create_shared_report, get_shared_report, get_org_shared_reports,
    ScheduledReport, get_db, create_feedback, create_query_history,
    get_org_history, DataSource, ChatSession, ChatMessage,
    create_chat_session, add_chat_message, get_chat_history,
    create_data_source
)
from database import DatabaseManager
from dependencies import get_current_org, get_org_connection_string, FILE_DB_CACHE, FILE_DB_CACHE_LOCK, require_permission, invalidate_schema_cache
from utils import clean_llm_json_content
from email_service import send_email_mock
from validators import sanitize_table_name, URLValidator
from export_manager import ExportManager
from scheduler import schedule_job_for_report
import pandas as pd
from profiler import profile_table

logger = logging.getLogger(__name__)
from schemas import (
    CreateDatabaseRequest, FeedbackRequest, DataSourceResponse, 
    ApiImportRequest, ApiPreviewRequest, CleaningConfig, 
    ApiCleanImportRequest, UpdateCellRequest, FillMissingRequest, 
    RenameColumnRequest
)

router = APIRouter()



# ── Helpers ──

_MAX_IMPORT_ROWS = 500_000  # guard against RAM exhaustion on huge files


def _check_row_limit(df: pd.DataFrame, filename: str) -> None:
    """Raise ValueError if the DataFrame exceeds the import row limit."""
    if len(df) > _MAX_IMPORT_ROWS:
        raise ValueError(
            f"File '{filename}' contains {len(df):,} rows, which exceeds the "
            f"{_MAX_IMPORT_ROWS:,}-row import limit. Split the file and import in batches."
        )


def _read_df_from_content(content: bytes, filename: str) -> Optional[pd.DataFrame]:
    """Helper to read DataFrame from bytes content (blocking)."""
    if filename.endswith('.csv'):
        try:
            df = pd.read_csv(io.BytesIO(content), encoding='utf-8')
        except UnicodeDecodeError:
            try:
                df = pd.read_csv(io.BytesIO(content), encoding='latin1')
            except Exception:
                df = pd.read_csv(io.BytesIO(content), encoding='cp1252', errors='replace')
        _check_row_limit(df, filename)
        return df
    elif filename.endswith(('.xls', '.xlsx')):
        df = pd.read_excel(io.BytesIO(content))
        _check_row_limit(df, filename)
        return df
    elif filename.lower().endswith('.pdf'):
        return _read_pdf_to_df(content)
    elif filename.lower().endswith(('.docx', '.doc')):
        return _read_docx_to_df(content)
    return None


def _read_pdf_to_df(content: bytes) -> Optional[pd.DataFrame]:
    """Extract tables and text from a PDF into a DataFrame."""
    try:
        import pdfplumber
    except ImportError:
        raise ValueError("PDF support requires pdfplumber. Run: pip install pdfplumber")

    rows = []
    text_rows = []
    with pdfplumber.open(io.BytesIO(content)) as pdf:
        for page_num, page in enumerate(pdf.pages, start=1):
            # Try to extract tables first
            tables = page.extract_tables()
            for tbl in tables:
                if not tbl:
                    continue
                headers = tbl[0]
                if headers and any(h for h in headers):
                    for data_row in tbl[1:]:
                        if any(cell for cell in data_row):
                            row = {"_page": page_num}
                            for h, cell in zip(headers, data_row):
                                row[h or f"col_{len(row)}"] = cell
                            rows.append(row)
            # If no tables found, extract raw text per page
            if not tables:
                text = page.extract_text() or ""
                for line in text.splitlines():
                    line = line.strip()
                    if line:
                        text_rows.append({"page": page_num, "text": line})

    if rows:
        return pd.DataFrame(rows)
    if text_rows:
        return pd.DataFrame(text_rows)
    return None


def _read_docx_to_df(content: bytes) -> Optional[pd.DataFrame]:
    """Extract tables and paragraphs from a Word document into a DataFrame."""
    try:
        from docx import Document
    except ImportError:
        raise ValueError("Word document support requires python-docx. Run: pip install python-docx")

    doc = Document(io.BytesIO(content))
    rows = []
    text_rows = []

    # Extract tables
    for table in doc.tables:
        if not table.rows:
            continue
        headers = [cell.text.strip() for cell in table.rows[0].cells]
        for row in table.rows[1:]:
            cells = [cell.text.strip() for cell in row.cells]
            if any(cells):
                row_dict = dict(zip(headers, cells))
                rows.append(row_dict)

    if rows:
        return pd.DataFrame(rows)

    # Fallback: extract paragraphs
    for para in doc.paragraphs:
        text = para.text.strip()
        if text:
            text_rows.append({"text": text, "style": para.style.name})

    if text_rows:
        return pd.DataFrame(text_rows)

    return None

def _import_file_to_db_sync(uploader, tmp_path, table_name, if_exists):
    """Helper to perform the blocking DB upload."""
    return uploader.upload_file_to_db(
        file_path=tmp_path,
        table_name=table_name,
        if_exists=if_exists
    )

def _enqueue_column_descriptions(background_tasks: "BackgroundTasks", org_id: int, table_name: str, conn_str: str):
    """Fire-and-forget: generate AI column descriptions after a successful import."""
    try:
        from column_describer import generate_and_store_descriptions
        background_tasks.add_task(generate_and_store_descriptions, org_id, table_name, conn_str)
    except Exception as exc:
        logger.warning("Failed to enqueue column description generation: %s", exc)

def clean_dataframe(df):
    """Clean dataframe by handling missing and null values"""
    cleaning_report = []
    
    # 1. Drop columns that are entirely null
    null_cols = df.columns[df.isnull().all()].tolist()
    if null_cols:
        df = df.drop(columns=null_cols)
        cleaning_report.append(f"Removed {len(null_cols)} empty columns")
    
    # 2. Drop rows where more than 50% of values are null
    threshold = len(df.columns) * 0.5
    df = df.dropna(thresh=threshold)
    
    # 3. Handle remaining nulls by column type
    for col in df.columns:
        null_count = df[col].isnull().sum()
        if null_count > 0:
            # For numeric columns, fill with median
            if pd.api.types.is_numeric_dtype(df[col]):
                median_val = df[col].median()
                df[col] = df[col].fillna(median_val)
                cleaning_report.append(f"Filled {null_count} nulls in '{col}' with median ({median_val})")
            
            # For categorical/text columns, fill with mode or 'Unknown'
            else:
                if df[col].mode().empty:
                    df[col] = df[col].fillna('Unknown')
                    cleaning_report.append(f"Filled {null_count} nulls in '{col}' with 'Unknown'")
                else:
                    mode_val = df[col].mode()[0]
                    df[col] = df[col].fillna(mode_val)
                    cleaning_report.append(f"Filled {null_count} nulls in '{col}' with mode ('{mode_val}')")
    
    return df, cleaning_report

# ── Routes ──

@router.get("/database/overview")
async def get_database_overview(org=Depends(get_current_org)):
    """
    Return a rich summary of the connected database:
    name, engine, version, schemas, table/view/column/relationship counts,
    per-table metadata (column count, estimated rows, has_pk, relationship count).

    Uses SQLAlchemy reflection only — never reads row data.
    """
    conn_str = get_org_connection_string(org)
    if not conn_str:
        raise HTTPException(status_code=400, detail="No database configured for this organization.")

    def _inspect_sync() -> dict:
        from sqlalchemy import create_engine, inspect as sa_inspect, text
        from datetime import timezone

        engine = create_engine(conn_str, pool_pre_ping=True)
        try:
            insp = sa_inspect(engine)
            dialect = engine.dialect.name  # postgresql | mysql | sqlite | mssql

            # ── Server version ──────────────────────────────────────────────
            server_version = ""
            try:
                with engine.connect() as conn:
                    if dialect == "postgresql":
                        row = conn.execute(text("SELECT version()")).fetchone()
                        server_version = row[0].split(" on ")[0] if row else ""
                    elif dialect == "mysql":
                        row = conn.execute(text("SELECT VERSION()")).fetchone()
                        server_version = row[0] if row else ""
                    elif dialect == "sqlite":
                        import sqlite3
                        server_version = f"SQLite {sqlite3.sqlite_version}"
                    elif dialect == "mssql":
                        row = conn.execute(text("SELECT @@VERSION")).fetchone()
                        server_version = str(row[0]).split("\n")[0] if row else ""
            except Exception:
                pass

            # ── Schemas & tables ────────────────────────────────────────────
            try:
                schema_names = insp.get_schema_names()
                # Filter out internal schemas
                schema_names = [s for s in schema_names
                                if s not in ("information_schema", "pg_catalog", "pg_toast",
                                             "pg_temp_1", "pg_toast_temp_1", "sys", "INFORMATION_SCHEMA")]
            except Exception:
                schema_names = ["default"]

            all_tables: list[dict] = []
            total_columns = 0
            total_views = 0

            # Work through default / public schema; also iterate schemas if small
            scan_schemas = schema_names[:5]  # cap to avoid huge scans
            seen_tables: set[str] = set()

            for schema in scan_schemas:
                try:
                    table_names = insp.get_table_names(schema=schema if schema != "default" else None)
                except Exception:
                    table_names = []
                try:
                    view_names = insp.get_view_names(schema=schema if schema != "default" else None)
                except Exception:
                    view_names = []

                total_views += len(view_names)

                for tname in table_names:
                    if tname in seen_tables:
                        continue
                    seen_tables.add(tname)
                    try:
                        cols = insp.get_columns(tname, schema=schema if schema != "default" else None)
                        pk   = insp.get_pk_constraint(tname, schema=schema if schema != "default" else None)
                        fks  = insp.get_foreign_keys(tname, schema=schema if schema != "default" else None)
                    except Exception:
                        cols, pk, fks = [], {}, []

                    pk_cols = pk.get("constrained_columns", []) if pk else []
                    col_count = len(cols)
                    total_columns += col_count

                    all_tables.append({
                        "name":         tname,
                        "schema":       schema,
                        "type":         "table",
                        "column_count": col_count,
                        "has_pk":       bool(pk_cols),
                        "fk_count":     len(fks),
                        "pk_columns":   pk_cols,
                    })

            # ── Relationship count (declared FKs) ───────────────────────────
            total_relationships = sum(t["fk_count"] for t in all_tables)
            tables_with_rels    = [t for t in all_tables if t["fk_count"] > 0]
            tables_without_rels = [t for t in all_tables if t["fk_count"] == 0]

            # ── Estimated row counts (best-effort, never scans rows) ────────
            row_counts: dict[str, int] = {}
            try:
                with engine.connect() as conn:
                    if dialect == "postgresql":
                        rows = conn.execute(text("""
                            SELECT relname, reltuples::bigint
                            FROM pg_class
                            WHERE relkind = 'r' AND reltuples >= 0
                        """)).fetchall()
                        row_counts = {r[0]: r[1] for r in rows}
                    elif dialect == "mysql":
                        rows = conn.execute(text("""
                            SELECT table_name, table_rows
                            FROM information_schema.tables
                            WHERE table_schema = DATABASE()
                        """)).fetchall()
                        row_counts = {r[0]: r[1] or 0 for r in rows}
                    elif dialect == "sqlite":
                        for t in all_tables:
                            try:
                                r = conn.execute(text(f'SELECT COUNT(*) FROM "{t["name"]}"')).fetchone()
                                row_counts[t["name"]] = r[0] if r else 0
                            except Exception:
                                pass
            except Exception:
                pass

            for t in all_tables:
                t["estimated_rows"] = row_counts.get(t["name"])

            # ── Top tables by column count ──────────────────────────────────
            top_by_columns = sorted(all_tables, key=lambda x: x["column_count"], reverse=True)[:10]

            # ── DB name from connection string ──────────────────────────────
            try:
                from sqlalchemy.engine import make_url
                db_name = make_url(conn_str).database or ""
                db_name = db_name.lstrip("/")
            except Exception:
                db_name = ""

            return {
                "db_name":             db_name,
                "db_type":             dialect,
                "server_version":      server_version,
                "schemas":             schema_names,
                "schema_count":        len(schema_names),
                "table_count":         len(all_tables),
                "view_count":          total_views,
                "column_count":        total_columns,
                "relationship_count":  total_relationships,
                "tables":              all_tables,
                "top_by_columns":      top_by_columns,
                "tables_with_rels":    [t["name"] for t in tables_with_rels[:20]],
                "tables_without_rels": [t["name"] for t in tables_without_rels[:20]],
                "synced_at":           datetime.now(timezone.utc).isoformat(),
            }
        finally:
            engine.dispose()

    try:
        return await run_in_threadpool(_inspect_sync)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"database/overview error: {e}")
        raise HTTPException(status_code=500, detail=f"Schema inspection failed: {e}")


@router.get("/database/available")
async def get_available_databases(org=Depends(get_current_org)):
    """Fetch connection history for the organization."""
    from models import get_org_connection_history
    history = get_org_connection_history(org.id)
    return {"status": "success", "databases": history}


@router.post("/database/create-postgres")
async def create_postgres_database(request: CreateDatabaseRequest, org=Depends(get_current_org),
                                   user=Depends(require_permission("MANAGE_ORG"))):
    """Create a new Postgres database, a new user, and update org config"""
    import psycopg2
    from psycopg2 import sql
    from psycopg2.extensions import ISOLATION_LEVEL_AUTOCOMMIT
    
    # Resolve admin credentials (prefer provided from frontend, fallback to env vars)
    admin_user = request.admin_user or os.getenv("POSTGRES_SYS_ADMIN_USER", "postgres")
    admin_password = request.admin_password or os.getenv("POSTGRES_SYS_ADMIN_PASSWORD", "")
    host = os.getenv("POSTGRES_HOST", "localhost")
    port = os.getenv("POSTGRES_PORT", "5432")
    
    # 1. Connect to postgres system db
    try:
        conn = psycopg2.connect(
            user=admin_user, 
            password=admin_password, 
            host=host, 
            port=port, 
            dbname='postgres'
        )
        conn.set_isolation_level(ISOLATION_LEVEL_AUTOCOMMIT)
        cur = conn.cursor()
        
        # 2. Create User if not exists
        # Check existence
        cur.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (request.new_user,))
        if not cur.fetchone():
             # Create Role
             # Use sql.SQL to safely identifier quoting
             cur.execute(sql.SQL("CREATE ROLE {} WITH LOGIN PASSWORD {} CREATEDB").format(
                sql.Identifier(request.new_user),
                sql.Literal(request.new_password)
             ))
        
        # 3. Check if DB exists
        cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (request.new_db_name,))
        if cur.fetchone():
             pass 
        else:
            # Create it with new user as owner
            if not request.new_db_name.isalnum():
                 raise HTTPException(status_code=400, detail="Database name must be alphanumeric")
            
            # CREATE DATABASE cannot be executed with sql parameters easily for identifier?
            # actually sql.Identifier works
            cur.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(
                sql.Identifier(request.new_db_name),
                sql.Identifier(request.new_user)
            ))
            
        conn.close()
        
        # Grant permissions on public schema (required for PG15+)
        try:
            conn_new = psycopg2.connect(
                user=admin_user, 
                password=admin_password, 
                host=host, 
                port=port, 
                dbname=request.new_db_name
            )
            conn_new.set_isolation_level(ISOLATION_LEVEL_AUTOCOMMIT)
            cur_new = conn_new.cursor()
            cur_new.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                sql.Identifier(request.new_db_name),
                sql.Identifier(request.new_user)
            ))
            cur_new.execute(sql.SQL("GRANT ALL ON SCHEMA public TO {}").format(sql.Identifier(request.new_user)))
            cur_new.execute(sql.SQL("GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO {}").format(sql.Identifier(request.new_user)))
            conn_new.close()
        except Exception as e:
             logger.error(f"Failed to grant permissions: {e}")
        
        # 4. Formulate new connection string using NEW USER credentials
        new_conn_str = f"postgresql://{request.new_user}:{request.new_password}@{host}:{port}/{request.new_db_name}"
        
        # Update cache to point to the file instead of full DB
        update_org_db(org.api_key, new_conn_str)
        invalidate_schema_cache(new_conn_str)
        # Log to connection history
        from models import log_connection
        log_connection(org.id, new_conn_str)

        with FILE_DB_CACHE_LOCK:
            FILE_DB_CACHE.pop(org.api_key, None)
            
        # 6. Send Email using org.email if available, fallback to request.email
        recipient_email = getattr(org, 'email', None)
        if recipient_email:
            subject = "Your New Database & User Details"
            body = f"""
Hello,

A new PostgreSQL database and user have been created for you.

Details:
Host: {host}
Port: {port}
Database Name: {request.new_db_name}
New Username: {request.new_user}
New Password: {request.new_password}

You can now use these credentials to connect external tools.
The Vela Agent is already configured to use this connection.

Regards,
Vela Team
"""
            try:
                send_email_mock(recipient_email, subject, body.strip())
            except Exception as e:
                logger.error(f"Failed to send create DB email: {e}")
        else:
             logger.warning("No email available to send database creation notification.")
                
        return {
            "status": "success", "message": f"Database '{request.new_db_name}' created with user '{request.new_user}'."}
        
    except Exception as e:
        logger.error(f"Failed to create database: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to create the database. Please verify your administrative credentials and ensure the database name is unique.")



def _resolve_import_target(org, destination: Optional[str], consent: bool = False) -> tuple:
    """
    Decide where an uploaded file is written. Returns (connection_string, is_platform).
    Default is the platform store. The org's connected database is written to ONLY when the
    user explicitly chose destination='connected' AND gave consent (confirm_connected=true).
    """
    from platform_store import platform_store_conn
    dest = (destination or "platform").strip().lower()
    if dest not in ("platform", "connected"):
        raise HTTPException(status_code=400, detail="destination must be 'platform' or 'connected'.")
    if dest == "connected":
        if not org.db_connection_string:
            raise HTTPException(status_code=400, detail="No connected database is configured. Save the file on the platform instead.")
        if not consent:
            raise HTTPException(status_code=403, detail="Permission required: confirm that Vela may write this data to your connected database, or save it on the platform.")
        return org.db_connection_string, False
    conn = platform_store_conn(org.api_key)
    with FILE_DB_CACHE_LOCK:
        FILE_DB_CACHE[org.api_key] = conn
    return conn, True


@router.get("/file-backup/status")
async def file_backup_status(org=Depends(get_current_org), user=Depends(require_permission("WRITE_DATA"))):
    """Is the off-server backup of uploaded files switched on, and is it working?"""
    import file_backup
    return file_backup.status()


@router.post("/file-backup/test")
async def file_backup_test(org=Depends(get_current_org), user=Depends(require_permission("WRITE_DATA"))):
    """Check the backup bucket settings with a tiny test file and explain any problem in plain words."""
    import file_backup
    from fastapi.concurrency import run_in_threadpool
    return await run_in_threadpool(file_backup.diagnose)


@router.post("/file-backup/run")
async def file_backup_run(org=Depends(get_current_org), user=Depends(require_permission("WRITE_DATA"))):
    """Back up this organization's uploaded data now."""
    import file_backup
    from fastapi.concurrency import run_in_threadpool
    if not file_backup.enabled():
        raise HTTPException(status_code=400, detail="Off-server backup isn't set up on this server yet.")
    ok = await run_in_threadpool(file_backup.backup_org_file, org.api_key)
    return {"backed_up": ok}


@router.get("/import/destinations")
async def import_destinations(org=Depends(get_current_org)):
    """Tell the UI which save destinations exist (the connected DB is opt-in per upload)."""
    conn = org.db_connection_string or ""
    return {
        "platform": True,
        "connected": bool(conn),
        "connected_type": conn.split("://")[0] if conn else None,
        "default": "platform",
    }

@router.post("/import")
async def import_file_to_database(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    table_name: Optional[str] = Form(None),
    if_exists: str = Form('replace'),
    cleaning_config: Optional[str] = Form(None),
    destination: str = Form('platform'),
    confirm_connected: bool = Form(False),
    org=Depends(get_current_org),
    user=Depends(require_permission("WRITE_DATA"))
):
    """
    Import a CSV or Excel file directly into the organization's configured database.
    This creates a permanent table that can be queried for analysis.
    
    Args:
        file: The CSV or Excel file to upload
        table_name: Name for the database table (optional, defaults to filename)
        if_exists: How to handle existing table: 'fail', 'replace', or 'append'
    
    Returns:
        Import status with table details
    """
    # Save to the platform unless the user explicitly chose their connected database
    target_conn, is_platform = _resolve_import_target(org, destination, confirm_connected)
    
    content = await file.read()
    filename = file.filename
    
    try:
        # Read file into DataFrame in threadpool
        df = await run_in_threadpool(_read_df_from_content, content, filename)
        
        if df is None:
            raise HTTPException(status_code=400, detail="Unsupported file format. Use CSV, Excel (.csv, .xls, .xlsx), PDF (.pdf), or Word (.docx)")
        
        # Validate file is not empty
        if df.empty:
            raise HTTPException(status_code=400, detail="File is empty or contains no data")
        
        # Apply cleaning config if provided
        cleaning_report = []
        if cleaning_config:
            import json
            from schemas import CleaningConfig
            try:
                config_dict = json.loads(cleaning_config)
                config = CleaningConfig(**config_dict)
                # Offload cleaning to threadpool
                df, cleaning_report = await run_in_threadpool(apply_cleaning_config, df, config)
            except Exception as e:
                raise HTTPException(status_code=400, detail=f"Error applying cleaning config: {str(e)}")

        # Store stats
        original_rows = len(df)
        original_cols = len(df.columns)
        
        # Create database manager with org's connection string
        db_manager = DatabaseManager(connection_string=target_conn)
        
        # Create file uploader instance
        from file_uploader import FileUploader
        uploader = FileUploader(db_manager)
        
        # L-1 fix: initialise tmp_path to None so the finally block never
        # raises NameError if the NamedTemporaryFile call itself fails.
        import tempfile
        tmp_path = None
        try:
            if cleaning_config:
                # If we cleaned the DataFrame, save it as a new CSV
                with tempfile.NamedTemporaryFile(mode='wb', suffix='.csv', delete=False) as tmp_file:
                    tmp_path = tmp_file.name
                df.to_csv(tmp_path, index=False)
            else:
                with tempfile.NamedTemporaryFile(mode='wb', suffix=Path(filename).suffix, delete=False) as tmp_file:
                    tmp_file.write(content)
                    tmp_path = tmp_file.name

            if not table_name:
                table_name = sanitize_table_name(filename)

            # Upload file to database in threadpool
            result = await run_in_threadpool(
                _import_file_to_db_sync,
                uploader,
                tmp_path,
                table_name,
                if_exists
            )

            if result['success']:
                invalidate_schema_cache(target_conn)
                final_table = result['table_name']
                # Kick off AI column description generation in the background
                _enqueue_column_descriptions(background_tasks, org.id, final_table, target_conn)
                if is_platform:
                    import file_backup
                    background_tasks.add_task(file_backup.backup_org_file, org.api_key)
                res_data = {
                    "status": "success",
                    "message": f"File '{filename}' imported successfully",
                    "table_name": final_table,
                    "rows_imported": result['rows_imported'],
                    "columns": result['columns'],
                    "column_names": result['column_names'],
                    "column_types": result['column_types'],
                    "action": if_exists,
                    "database": target_conn.split('://')[0],
                    "destination": "platform" if is_platform else "connected"
                }
                if cleaning_report:
                    res_data["cleaning_summary"] = {"actions": cleaning_report}
                # Log file upload activity
                try:
                    from auth import log_activity
                    log_activity(user.get("id"), user.get("org_id"), "File Uploaded",
                                 {"filename": filename, "table": table_name, "rows": result['rows_imported']})
                except Exception:
                    pass
                return res_data
            else:
                raise HTTPException(status_code=500, detail=result.get('error', 'Import failed'))

        finally:
            # L-1 fix: only unlink if tmp_path was successfully assigned
            if tmp_path and os.path.exists(tmp_path):
                os.unlink(tmp_path)
            db_manager.close()
            
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error importing file: {str(e)}")


@router.post("/import/batch")
async def import_multiple_files(
    background_tasks: BackgroundTasks,
    files: List[UploadFile] = File(...),
    table_prefix: Optional[str] = None,
    if_exists: str = 'replace',
    cleaning_config: Optional[str] = Form(None),
    destination: str = Form('platform'),
    confirm_connected: bool = Form(False),
    org=Depends(get_current_org),
    user=Depends(require_permission("WRITE_DATA"))
):
    """
    Import multiple CSV or Excel files at once into the organization's database.
    Each file creates a separate table.
    
    Args:
        files: List of CSV or Excel files to upload
        table_prefix: Optional prefix for all table names (e.g., 'import_2024')
        if_exists: How to handle existing tables: 'fail', 'replace', or 'append'
        cleaning_options: JSON string mapping filenames to column cleaning strategies
                          e.g. {"file.csv": {"col1": "fill_mean", "col2": "drop_rows"}}
    
    Returns:
        Batch import status with results for each file
    """
    # Save to the platform unless the user explicitly chose their connected database
    target_conn, is_platform = _resolve_import_target(org, destination, confirm_connected)
    
    if not files:
        raise HTTPException(status_code=400, detail="No files provided")
    
    # Parse global cleaning config
    import json
    global_cleaning_config = None
    if cleaning_config:
        try:
            from schemas import CleaningConfig
            config_dict = json.loads(cleaning_config)
            global_cleaning_config = CleaningConfig(**config_dict)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Invalid cleaning config: {str(e)}")
    
    # Limit number of files to prevent abuse
    max_files = 20
    if len(files) > max_files:
        raise HTTPException(
            status_code=400, 
            detail=f"Too many files. Maximum {max_files} files allowed per batch."
        )
    
    results = {
        "destination": "platform" if is_platform else "connected",
        "status": "success",
        "total_files": len(files),
        "successful": 0,
        "failed": 0,
        "files": []
    }
    
    # Import file_uploader module
    from file_uploader import FileUploader
    
    # Create database manager with org's connection string
    try:
        db_manager = DatabaseManager(connection_string=target_conn)
    except Exception as e:
        logger.error(f"Failed to initialize database manager for import: {e}")
        raise HTTPException(status_code=500, detail="Failed to connect to the database for import. Please check your organization's database configuration.")
    uploader = FileUploader(db_manager)
    
    import tempfile
    
    try:
        for file in files:
            file_result = {
                "filename": file.filename,
                "status": "pending"
            }
            
            try:
                content = await file.read()
                filename = file.filename
                
                # Validate file type
                if not filename.lower().endswith(('.csv', '.xls', '.xlsx', '.pdf', '.docx', '.doc')):
                    file_result["status"] = "failed"
                    file_result["error"] = f"Unsupported file format. Use CSV, Excel, PDF, or Word."
                    results["failed"] += 1
                    results["files"].append(file_result)
                    continue
                
                # Generate table name
                table_name = sanitize_table_name(filename, prefix=table_prefix)
                
                # Read info to DataFrame for cleaning in threadpool
                df = await run_in_threadpool(_read_df_from_content, content, filename)
                    
                if df is None or df.empty:
                    file_result["status"] = "failed"
                    file_result["error"] = "File is empty or contains no data, or unsupported format."
                    results["failed"] += 1
                    results["files"].append(file_result)
                    continue
                    
                cleaning_report = []
                if global_cleaning_config:
                    df, cleaning_report = await run_in_threadpool(apply_cleaning_config, df, global_cleaning_config)

                # Save file temporarily
                with tempfile.NamedTemporaryFile(mode='wb', suffix='.csv' if global_cleaning_config else Path(filename).suffix, delete=False) as tmp_file:
                    tmp_path = tmp_file.name
                
                if global_cleaning_config:
                    await run_in_threadpool(df.to_csv, tmp_path, index=False)
                else:
                    def _write_bytes(p, data):
                        with open(p, 'wb') as f:
                            f.write(data)
                    await run_in_threadpool(_write_bytes, tmp_path, content)
                
                try:
                    # Upload file to database in threadpool
                    result = await run_in_threadpool(
                        _import_file_to_db_sync,
                        uploader,
                        tmp_path,
                        table_name,
                        if_exists
                    )
                    
                    if result['success']:
                        invalidate_schema_cache(target_conn)
                        _enqueue_column_descriptions(background_tasks, org.id, result['table_name'], target_conn)
                        if is_platform:
                            import file_backup
                            background_tasks.add_task(file_backup.backup_org_file, org.api_key)
                        file_result["status"] = "success"
                        file_result["table_name"] = result['table_name']
                        file_result["rows_imported"] = result['rows_imported']
                        file_result["columns"] = result['columns']
                        file_result["column_names"] = result['column_names']
                        if cleaning_report:
                            file_result["cleaning_summary"] = {"actions": cleaning_report}
                        results["successful"] += 1
                    else:
                        file_result["status"] = "failed"
                        file_result["error"] = result.get('error', 'Import failed')
                        results["failed"] += 1
                
                finally:
                    # Clean up temp file
                    if os.path.exists(tmp_path):
                        os.unlink(tmp_path)
                
            except Exception as e:
                file_result["status"] = "failed"
                file_result["error"] = str(e)
                results["failed"] += 1
            
            results["files"].append(file_result)
        
        # Update overall status
        if results["failed"] > 0 and results["successful"] == 0:
            results["status"] = "failed"
            # Add top-level error for frontend
            if len(files) == 1:
                results["error"] = results["files"][0].get("error", "Import failed")
            else:
                results["error"] = "All file imports failed"
        elif results["failed"] > 0:
            results["status"] = "partial"
        
        return results
        
    finally:
        db_manager.close()


@router.post("/upload")
async def upload_file(file: UploadFile = File(...), org=Depends(get_current_org),
                      user=Depends(require_permission("WRITE_DATA"))):
    content = await file.read()
    filename = file.filename
    
    try:
        # Read file into DataFrame in threadpool
        df = await run_in_threadpool(_read_df_from_content, content, filename)
        
        if df is None:
             raise HTTPException(status_code=400, detail="Unsupported file format. Use CSV, Excel, PDF, or Word.")
        
        # Store original row count for reporting
        original_rows = len(df)
        
        # Apply cleaning in threadpool
        df, cleaning_report = await run_in_threadpool(clean_dataframe, df)
        cleaned_rows = len(df)
        
        # Clean col names for SQL
        df.columns = [c.replace(' ', '_').replace('(', '').replace(')', '').lower() for c in df.columns]
        
        # Create a unique in-memory database for this org's file
        temp_db_path = f"file_db_{org.api_key}.sqlite"
        db_manager = DatabaseManager(connection_string=f"sqlite:///{temp_db_path}")
        
        # Load into table named 'uploaded_data' in threadpool
        success = await run_in_threadpool(db_manager.load_dataframe, df, "uploaded_data", if_exists='replace')
        db_manager.close()
        
        if success:
            with FILE_DB_CACHE_LOCK:
                FILE_DB_CACHE[org.api_key] = f"sqlite:///{temp_db_path}"
            invalidate_schema_cache(f"sqlite:///{temp_db_path}")
            return {
                "status": "success", 
                "message": f"File '{filename}' uploaded and processed.", 
                "table_name": "uploaded_data",
                "cleaning_summary": {
                    "original_rows": original_rows,
                    "cleaned_rows": cleaned_rows,
                    "rows_removed": original_rows - cleaned_rows,
                    "actions": cleaning_report
                }
            }
        else:
            raise Exception("Failed to load dataframe into SQL")
            
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error processing file: {str(e)}")


@router.get("/health")
async def health_check():
    return {"status": "healthy"}


@router.get("/tables")
async def get_tables(org=Depends(get_current_org)):
    # Check if there's an active file first
    conn_str = get_org_connection_string(org)
    if not conn_str:
        raise HTTPException(status_code=400, detail="No database or file configured for this organization.")
    
    def _get_tables_sync(conn_str):
        from main import AnalyticsAgent
        agent = AnalyticsAgent(connection_string=conn_str, observability_tags=[f"org:{org.id}"])
        try:
            tables = agent.db.list_tables()
            schemas = {}
            for table in tables:
                schemas[table] = agent.db.describe_table(table)
            return tables, schemas
        finally:
            agent.close()

    try:
        tables, schemas = await run_in_threadpool(_get_tables_sync, conn_str)
        with FILE_DB_CACHE_LOCK:
            is_file = org.api_key in FILE_DB_CACHE
        return {"tables": tables, "schemas": schemas, "is_file": is_file}
    except Exception as e:
        logger.error(f"Error fetching tables: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch tables")


@router.get("/tables/{table_name}/profile")
async def get_table_profile(table_name: str, force: bool = False, org=Depends(get_current_org)):
    """Fetch column-level statistics for a table."""
    from validators import TableNameValidator
    TableNameValidator.validate(table_name)
    
    conn_str = get_org_connection_string(org)
    if not conn_str:
        raise HTTPException(status_code=400, detail="No database configured.")
    
    try:
        raw_profile = await run_in_threadpool(profile_table, conn_str, table_name, force=force)
        
        # Transform for frontend compatibility (matches DataProfiler.tsx expectations)
        row_count = raw_profile.get("total_rows", 0)
        formatted_columns = {}
        
        for col_name, stats in raw_profile.get("columns", {}).items():
            # Basic mapping
            formatted_stats = {
                "dtype": stats.get("data_type", "unknown"),
                "total_count": row_count,
                "null_count": stats.get("null_count", 0),
                "null_pct": stats.get("null_pct", 0),
                "distinct_count": stats.get("distinct_count", 0),
                "sample_values": stats.get("sample", []),
                "std": stats.get("std_dev")
            }
            
            # Numeric stats
            for field in ["min", "max", "mean", "median", "p25", "p75"]:
                if field in stats:
                    formatted_stats[field] = stats[field]
            
            # Top values: frontend expects [string, number][]
            if "top_values" in stats:
                formatted_stats["top_values"] = [
                    (str(item["value"]), item["count"]) 
                    for item in stats["top_values"]
                ]
            
            formatted_columns[col_name] = formatted_stats

        profile = {
            "table": raw_profile.get("table", table_name),
            "row_count": row_count,
            "column_count": raw_profile.get("column_count", 0),
            "profiled_at": raw_profile.get("profiled_at"),
            "columns": formatted_columns
        }
        
        return {"status": "success", "profile": profile}
    except Exception as e:
        logger.error(f"Profiling failed for {table_name}: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to generate a profile for table '{table_name}'. Please ensure the table contains valid data.")


@router.post("/feedback")
async def submit_feedback(request: FeedbackRequest, org=Depends(get_current_org)):
    try:
        feedback = create_feedback(
            org_id=org.id,
            query=request.query,
            response=request.response,
            vote=request.vote,
            feedback_text=request.feedback_text
        )

        # Record correction for implicit organizational learning if feedback exists
        if request.feedback_text:
            try:
                from org_context_manager import OrgContextManager
                ctx_manager = OrgContextManager(org.id)
                ctx_manager.record_correction(
                    original_query=request.query,
                    original_response=request.response,
                    user_correction=request.feedback_text
                )
                logger.info(f"Recorded correction for org {org.id}")
            except Exception as e:
                logger.error(f"Failed to record correction: {e}")

        return {"status": "success", "message": "Feedback submitted successfully", "id": feedback.id}
    except Exception as e:
        logger.error(f"Feedback error: {e}")
        raise HTTPException(status_code=500, detail="Failed to submit feedback")

# --- New Data Feature Endpoints ---


@router.get("/data/sources", response_model=List[DataSourceResponse])
async def list_data_sources(org=Depends(get_current_org)):
    """List all data sources for the organization."""
    try:
        with get_db() as db:
            sources = db.query(DataSource).filter(DataSource.org_id == org.id).all()
            for source in sources:
                db.expunge(source)
            return sources
    except Exception as e:
        logger.error(f"Failed to list sources: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/import/api")
async def import_from_api(background_tasks: BackgroundTasks, request: ApiImportRequest, org=Depends(get_current_org),
                          user=Depends(require_permission("WRITE_DATA"))):
    """Import data from an external API."""
    import httpx
    try:
        # SSRF protection: validate URL before fetching
        URLValidator.validate_url(request.url)

        # Fetch data
        async with httpx.AsyncClient() as client:
            response = await client.request(
                method=request.method,
                url=request.url,
                headers=request.headers,
                params=request.params,
                timeout=30.0
            )
            response.raise_for_status()
            
        data = response.json()
        
        # Convert to DataFrame
        import pandas as pd
        # Handle list of dicts or dict with list
        if isinstance(data, list):
            df = pd.DataFrame(data)
        elif isinstance(data, dict):
            # heuristics to find the list
            found_list = False
            for key, val in data.items():
                if isinstance(val, list) and len(val) > 0 and isinstance(val[0], dict):
                    df = pd.DataFrame(val)
                    found_list = True
                    break
            if not found_list:
                 df = pd.DataFrame([data])
        else:
             raise HTTPException(status_code=400, detail="Could not parse API response as tabular data")
             
        # Save to the platform unless the user explicitly chose their connected database
        target_conn, is_platform = _resolve_import_target(org, request.destination, request.confirm_connected)
        db_manager = DatabaseManager(connection_string=target_conn)
        success = db_manager.load_dataframe(df, request.table_name, if_exists=request.if_exists)
        db_manager.close()
        
        if success:
            invalidate_schema_cache(target_conn)
            _enqueue_column_descriptions(background_tasks, org.id, request.table_name, target_conn)
            # Register DataSource using CRUD function
            source = create_data_source(
                org_id=org.id,
                name=f"API: {request.url}",
                source_type="api",
                connection_details={
                    "url": request.url, 
                    "method": request.method,
                    "headers": request.headers,
                    "params": request.params,
                    "destination": "platform" if is_platform else "connected"
                },
                table_name=request.table_name,
                refresh_interval=request.refresh_interval
            )
                
            return {
                "status": "success", 
                "message": f"Imported {len(df)} rows to table '{request.table_name}'",
                "destination": "platform" if is_platform else "connected",
                "source_id": source.id if source else None
            }
        else:
            raise HTTPException(status_code=500, detail="Failed to save data to database")

    except Exception as e:
        logger.error(f"API import failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/import/api/preview")
async def preview_api_import(request: ApiPreviewRequest, org=Depends(get_current_org),
                             user=Depends(require_permission("WRITE_DATA"))):
    """Fetch data from an external API and return a preview without saving to the database."""
    import httpx
    try:
        # SSRF protection: validate URL before fetching
        URLValidator.validate_url(request.url)

        async with httpx.AsyncClient() as client:
            response = await client.request(
                method=request.method,
                url=request.url,
                headers=request.headers,
                params=request.params,
                timeout=30.0
            )
            response.raise_for_status()

        data = response.json()

        # Convert to DataFrame (same heuristics as import endpoint)
        if isinstance(data, list):
            df = pd.json_normalize(data)
        elif isinstance(data, dict):
            found_list = False
            for key, val in data.items():
                if isinstance(val, list) and len(val) > 0 and isinstance(val[0], dict):
                    df = pd.json_normalize(val)
                    found_list = True
                    break
            if not found_list:
                df = pd.json_normalize(data)
        else:
            raise HTTPException(status_code=400, detail="Could not parse API response as tabular data")

        if df.empty:
            return {
                "row_count": 0,
                "columns": [],
                "preview_rows": [],
                "missing_values": {}
            }

        # Build column info
        columns = [{"name": col, "type": str(df[col].dtype)} for col in df.columns]

        # Missing values (only columns with nulls)
        missing_values = {}
        for col in df.columns:
            null_count = int(df[col].isnull().sum())
            if null_count > 0:
                missing_values[col] = null_count

        # Preview rows — first 5, NaN replaced with None for JSON
        df_preview = df.head(5).copy()
        
        # Replace inf and -inf with NaN first
        import numpy as np
        df_preview.replace([np.inf, -np.inf], np.nan, inplace=True)
        # Convert to object to allow None, then replace NaN with None
        df_preview = df_preview.astype(object).where(pd.notnull(df_preview), None)
        
        preview_rows = df_preview.to_dict(orient='records')

        return {
            "row_count": len(df),
            "columns": columns,
            "preview_rows": preview_rows,
            "missing_values": missing_values
        }

    except httpx.HTTPStatusError as e:
        raise HTTPException(status_code=502, detail=f"API returned error {e.response.status_code}: {e.response.text[:300]}")
    except httpx.RequestError as e:
        raise HTTPException(status_code=502, detail=f"Failed to reach the API: {str(e)}")
    except Exception as e:
        logger.error(f"API preview failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


def apply_cleaning_config(df: pd.DataFrame, config: CleaningConfig) -> tuple:
    """Apply cleaning rules to a DataFrame. Returns (cleaned_df, report_lines)."""
    report: list[str] = []
    original_rows = len(df)
    original_cols = len(df.columns)

    # ── Auto cleaning ──
    if config.drop_null_columns:
        null_cols = df.columns[df.isnull().all()].tolist()
        if null_cols:
            df = df.drop(columns=null_cols)
            report.append(f"Removed {len(null_cols)} entirely-empty column(s): {', '.join(null_cols)}")

    if config.drop_null_rows:
        before = len(df)
        df = df.dropna()
        dropped = before - len(df)
        if dropped:
            report.append(f"Removed {dropped} row(s) with missing values")

    if config.drop_duplicates:
        before = len(df)
        df = df.drop_duplicates()
        dropped = before - len(df)
        if dropped:
            report.append(f"Removed {dropped} duplicate row(s)")

    # ── Manual: Exclude columns ──
    if config.exclude_columns:
        existing = [c for c in config.exclude_columns if c in df.columns]
        if existing:
            df = df.drop(columns=existing)
            report.append(f"Excluded {len(existing)} column(s): {', '.join(existing)}")

    # ── Manual: Type conversions ──
    if config.type_conversions:
        for col, target_type in config.type_conversions.items():
            if col not in df.columns:
                continue
            try:
                if target_type == "int":
                    df[col] = pd.to_numeric(df[col], errors='coerce').astype('Int64')
                elif target_type == "float":
                    df[col] = pd.to_numeric(df[col], errors='coerce')
                elif target_type == "str":
                    df[col] = df[col].astype(str)
                elif target_type == "datetime":
                    df[col] = pd.to_datetime(df[col], errors='coerce')
                elif target_type == "bool":
                    df[col] = df[col].astype(bool)
                report.append(f"Converted '{col}' to {target_type}")
            except Exception as e:
                report.append(f"Failed to convert '{col}' to {target_type}: {e}")

    # ── Manual: Formatting ──
    if config.formatting:
        for rule in config.formatting:
            col = rule.get("column")
            action = rule.get("action")
            if col not in df.columns:
                continue
            try:
                df[col] = df[col].astype(str)
                if action == "lowercase":
                    df[col] = df[col].str.lower()
                elif action == "uppercase":
                    df[col] = df[col].str.upper()
                elif action == "trim":
                    df[col] = df[col].str.strip()
                elif action == "title":
                    df[col] = df[col].str.title()
                report.append(f"Applied '{action}' formatting to '{col}'")
            except Exception as e:
                report.append(f"Formatting failed for '{col}': {e}")

    # ── Manual: Validation rules ──
    if config.validation_rules:
        for rule in config.validation_rules:
            col = rule.get("column")
            rule_type = rule.get("rule")
            value = rule.get("value")
            if col not in df.columns:
                continue
            before = len(df)
            try:
                if rule_type == "min_value":
                    numeric_col = pd.to_numeric(df[col], errors='coerce')
                    df = df[numeric_col.isna() | (numeric_col >= float(value))]
                elif rule_type == "max_value":
                    numeric_col = pd.to_numeric(df[col], errors='coerce')
                    df = df[numeric_col.isna() | (numeric_col <= float(value))]
                elif rule_type == "after_column":
                    # value is the name of the other date column
                    if value in df.columns:
                        d1 = pd.to_datetime(df[col], errors='coerce')
                        d2 = pd.to_datetime(df[value], errors='coerce')
                        df = df[d1.isna() | d2.isna() | (d1 >= d2)]
                dropped = before - len(df)
                if dropped:
                    report.append(f"Validation '{rule_type}' on '{col}': removed {dropped} invalid row(s)")
            except Exception as e:
                report.append(f"Validation failed for '{col}': {e}")

    # ── Manual: Row filters ──
    if config.row_filters:
        for flt in config.row_filters:
            col = flt.get("column")
            op = flt.get("op", "==")
            value = flt.get("value")
            if col not in df.columns:
                continue
            before = len(df)
            try:
                series = df[col]
                # Try numeric comparison
                try:
                    num_val = float(value)
                    series = pd.to_numeric(series, errors='coerce')
                    if op == "==": df = df[series == num_val]
                    elif op == "!=": df = df[series != num_val]
                    elif op == ">": df = df[series > num_val]
                    elif op == "<": df = df[series < num_val]
                    elif op == ">=": df = df[series >= num_val]
                    elif op == "<=": df = df[series <= num_val]
                except (ValueError, TypeError):
                    # String comparison
                    if op == "==": df = df[series.astype(str) == str(value)]
                    elif op == "!=": df = df[series.astype(str) != str(value)]
                    elif op == "contains": df = df[series.astype(str).str.contains(str(value), case=False, na=False)]
                dropped = before - len(df)
                if dropped:
                    report.append(f"Row filter '{col} {op} {value}': removed {dropped} row(s)")
            except Exception as e:
                report.append(f"Row filter failed for '{col}': {e}")

    report.append(f"Final: {len(df)} rows, {len(df.columns)} columns (from {original_rows} rows, {original_cols} columns)")
    return df, report


@router.post("/import/api/clean-and-import")
async def clean_and_import_api(request: ApiCleanImportRequest, org=Depends(get_current_org),
                               user=Depends(require_permission("WRITE_DATA"))):
    """Fetch data from an API, apply cleaning rules, then save to the database."""
    import httpx
    try:
        # SSRF protection: validate URL before fetching
        URLValidator.validate_url(request.url)

        # Fetch data
        async with httpx.AsyncClient() as client:
            response = await client.request(
                method=request.method,
                url=request.url,
                headers=request.headers,
                params=request.params,
                timeout=30.0
            )
            response.raise_for_status()

        data = response.json()

        # Parse to DataFrame
        if isinstance(data, list):
            df = pd.json_normalize(data)
        elif isinstance(data, dict):
            found_list = False
            for key, val in data.items():
                if isinstance(val, list) and len(val) > 0 and isinstance(val[0], dict):
                    df = pd.json_normalize(val)
                    found_list = True
                    break
            if not found_list:
                df = pd.json_normalize(data)
        else:
            raise HTTPException(status_code=400, detail="Could not parse API response as tabular data")

        if df.empty:
            return {"status": "success", "message": "API returned 0 rows", "rows": 0, "cleaning_report": []}

        # Apply cleaning
        cleaning_report = []
        if request.cleaning_config:
            df, cleaning_report = apply_cleaning_config(df, request.cleaning_config)

        if df.empty:
            return {
                "status": "success",
                "message": "All rows were removed during cleaning",
                "rows": 0,
                "cleaning_report": cleaning_report
            }

        # Save to the platform unless the user explicitly chose their connected database
        target_conn, is_platform = _resolve_import_target(org, request.destination, request.confirm_connected)

        db_manager = DatabaseManager(connection_string=target_conn)
        success = db_manager.load_dataframe(df, request.table_name, if_exists=request.if_exists)
        db_manager.close()

        if success:
            invalidate_schema_cache(target_conn)
            source = create_data_source(
                org_id=org.id,
                name=f"API: {request.url}",
                source_type="api",
                connection_details={
                    "url": request.url,
                    "method": request.method,
                    "cleaned": True,
                    "destination": "platform" if is_platform else "connected"
                },
                table_name=request.table_name,
                refresh_interval=request.refresh_interval
            )
            return {
                "status": "success",
                "message": f"Imported {len(df)} rows to table '{request.table_name}'",
                "destination": "platform" if is_platform else "connected",
                "rows": len(df),
                "source_id": source.id if source else None,
                "cleaning_report": cleaning_report
            }
        else:
            raise HTTPException(status_code=500, detail="Failed to save data to database")

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"API clean-and-import failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/tables/{table_name}/preview")
async def preview_table(table_name: str, org=Depends(get_current_org)):
    conn_str = get_org_connection_string(org)
    if not conn_str:
        raise HTTPException(status_code=400, detail="No database configured.")
    
    def _preview_table_sync(conn_str, table_name):
        from main import AnalyticsAgent
        agent = AnalyticsAgent(connection_string=conn_str, observability_tags=[f"org:{org.id}"])
        try:
            # Sanitize table name to prevent SQL injection (consistent with rest of codebase)
            from validators import TableNameValidator
            try:
                TableNameValidator.validate(table_name)
            except Exception as e:
                raise ValueError(str(e))

            # Get columns
            schema = agent.db.describe_table(table_name)
            columns = [{"name": col[0], "type": col[1]} for col in schema]
            
            # Get data (limit 50)
            import sqlalchemy
            from sqlalchemy import text
            
            # Double-quote identifier to handle names with spaces/hyphens and
            # prevent any residual injection risk (consistent with DatabaseManager._safe_ident).
            quoted_table = f'"{table_name.replace(chr(34), chr(34)*2)}"'
            with agent.db.engine.connect() as conn:
                try:
                    # SQLite
                    result = conn.execute(text(f"SELECT rowid as _id, * FROM {quoted_table} LIMIT 50"))
                except Exception:
                    conn.rollback()
                    try:
                        # Postgres - cast ctid to text
                        result = conn.execute(text(f"SELECT ctid::text as _id, * FROM {quoted_table} LIMIT 50"))
                    except Exception:
                        conn.rollback()
                        # Fallback
                        result = conn.execute(text(f"SELECT * FROM {quoted_table} LIMIT 50"))
                
                rows = [dict(row._mapping) for row in result]
                
            return {
                "table": table_name,
                "columns": columns,
                "rows": rows,
                "total_rows": len(rows)
            }
        finally:
            agent.close()

    try:
        return await run_in_threadpool(_preview_table_sync, conn_str, table_name)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        logger.error(f"Preview error for {table_name}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/analyze-file")
async def analyze_file(file: UploadFile = File(...), org=Depends(get_current_org)):
    """
    Analyze a file without saving it to the database.
    Returns preview data (columns and rows) for user verification.
    """
    content = await file.read()
    filename = file.filename
    
    try:
        import io
        import pandas as pd
        
        # Determine file type and read
        # Determine file type and read
        # Run blocking pandas read in a threadpool
        df = await run_in_threadpool(_read_df_from_content, content, filename)

        if df is None:
            raise HTTPException(status_code=400, detail="Unsupported file format")
            
        if df.empty:
            raise HTTPException(status_code=400, detail="File is empty")
            
        def _analyze_df_sync(df):
            import pandas as pd
            preview_rows = df.head(5).fillna("").to_dict(orient='records')
            columns = []
            missing_values = {}
            # Vectorized null counting is much faster than looping df[col].isnull().sum()
            null_counts = df.isnull().sum()
            
            for col in df.columns:
                dtype = str(df[col].dtype)
                null_count = int(null_counts[col])
                columns.append({"name": col, "type": dtype})
                if null_count > 0:
                    missing_values[col] = null_count
            return preview_rows, columns, missing_values

        preview_rows, columns, missing_values = await run_in_threadpool(_analyze_df_sync, df)
        
        return {
            "filename": filename,
            "row_count": len(df),
            "columns": columns,
            "preview_rows": preview_rows,
            "missing_values": missing_values
        }
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error analyzing file: {str(e)}")

# --- Organization Context Endpoints ---


@router.post("/tables/{table_name}/duplicate")
async def duplicate_table_endpoint(table_name: str, org=Depends(get_current_org),
                                   user=Depends(require_permission("MUTATE_TABLES"))):
    # Use get_org_connection_string which checks FILE_DB_CACHE first (same as /tables)
    conn_str = get_org_connection_string(org)
    if not conn_str:
        raise HTTPException(status_code=400, detail="No database configured.")
    
    # We need to access DatabaseManager directly, not via Agent (Agent wraps it but is for AI)
    # But DatabaseManager handles connection strings.
    db_manager = None
    try:
        db_manager = DatabaseManager(connection_string=conn_str)
        new_name = f"{table_name}_copy_{int(time.time())}"
        db_manager.duplicate_table(table_name, new_name)
        invalidate_schema_cache(conn_str)
        return {"status": "success", "new_table": new_name}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error duplicating table '{table_name}': {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to duplicate table.")
    finally:
        if db_manager:
            db_manager.close()


@router.patch("/tables/{table_name}/cell")
async def update_cell_endpoint(table_name: str, request: UpdateCellRequest, org=Depends(get_current_org),
                               user=Depends(require_permission("MUTATE_TABLES"))):
    # Determine which DB to use
    conn_str = get_org_connection_string(org)
    if not conn_str:
        raise HTTPException(status_code=400, detail="No database configured.")
        
    db_manager = None
    try:
        db_manager = DatabaseManager(connection_string=conn_str)
        success = db_manager.update_cell_value(
            table_name, 
            request.row_id, 
            request.column, 
            request.value
        )
        if not success:
            raise HTTPException(status_code=404, detail="Row not found or no change made")

        return {"status": "success"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating cell in '{table_name}': {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to update cell.")
    finally:
        if db_manager:
            db_manager.close()


@router.post("/tables/{table_name}/columns/{column_name}/fill")
async def fill_missing_values_endpoint(
    table_name: str, 
    column_name: str, 
    request: FillMissingRequest, 
    org=Depends(get_current_org),
    user=Depends(require_permission("MUTATE_TABLES"))
):
    with FILE_DB_CACHE_LOCK:
        conn_str = get_org_connection_string(org)
    if not conn_str:
        raise HTTPException(status_code=400, detail="No database configured.")
    db_manager = None
    try:
        db_manager = DatabaseManager(connection_string=conn_str)
        rows_affected = db_manager.fill_missing_values(
            table_name, 
            column_name, 
            request.strategy, 
            request.value,
            request.weight_column
        )
        return {"status": "success", "rows_affected": rows_affected}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error filling missing values in '{table_name}'.'{column_name}': {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to fill missing values.")
    finally:
        if db_manager:
            db_manager.close()


@router.delete("/tables/{table_name}")
async def delete_table_endpoint(table_name: str, org=Depends(get_current_org),
                                user=Depends(require_permission("MUTATE_TABLES"))):
    """Delete a table (only copies allowed)"""
    with FILE_DB_CACHE_LOCK:
        conn_str = get_org_connection_string(org)
    if not conn_str:
        raise HTTPException(status_code=400, detail="No database configured.")
    
    # Restrict deletion to copies
    if "_copy_" not in table_name:
        raise HTTPException(status_code=403, detail="Only table copies can be deleted. Original data is protected.")
        
    db_manager = None
    try:
        db_manager = DatabaseManager(connection_string=conn_str)
        db_manager.drop_table(table_name)
        invalidate_schema_cache(conn_str)
        return {"status": "success"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting table '{table_name}': {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to delete table.")
    finally:
        if db_manager:
            db_manager.close()




@router.post("/tables/{table_name}/columns/rename")
async def rename_column_endpoint(table_name: str, request: RenameColumnRequest, org=Depends(get_current_org),
                                 user=Depends(require_permission("MUTATE_TABLES"))):
    with FILE_DB_CACHE_LOCK:
        conn_str = get_org_connection_string(org)
    if not conn_str:
        raise HTTPException(status_code=400, detail="No database configured.")
    db_manager = None
    try:
        db_manager = DatabaseManager(connection_string=conn_str)
        db_manager.rename_column(table_name, request.old_column, request.new_column)
        invalidate_schema_cache(conn_str)
        return {"status": "success"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error renaming column in '{table_name}': {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to rename column.")
    finally:
        if db_manager:
            db_manager.close()


@router.delete("/tables/{table_name}/columns/{column_name}")
async def drop_column_endpoint(table_name: str, column_name: str, org=Depends(get_current_org),
                               user=Depends(require_permission("MUTATE_TABLES"))):
    with FILE_DB_CACHE_LOCK:
        conn_str = get_org_connection_string(org)
    if not conn_str:
        raise HTTPException(status_code=400, detail="No database configured.")
    db_manager = None
    try:
        db_manager = DatabaseManager(connection_string=conn_str)
        db_manager.drop_column(table_name, column_name)
        invalidate_schema_cache(conn_str)
        return {"status": "success"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error dropping column '{column_name}' from '{table_name}': {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to drop column.")
    finally:
        if db_manager:
            db_manager.close()


@router.delete("/tables/{table_name}/rows/{row_id}")
async def delete_row_endpoint(table_name: str, row_id: str, org=Depends(get_current_org),
                              user=Depends(require_permission("MUTATE_TABLES"))):
    with FILE_DB_CACHE_LOCK:
        conn_str = get_org_connection_string(org)
    if not conn_str:
        raise HTTPException(status_code=400, detail="No database configured.")
    db_manager = None
    try:
        db_manager = DatabaseManager(connection_string=conn_str)
        # row_id comes as string but might be integer in DB (rowid). Try converting.
        try:
            rid = int(row_id)
        except:
            rid = row_id
            
        success = db_manager.delete_row(table_name, rid)
        if not success:
             raise HTTPException(status_code=404, detail="Row not found")
        return {"status": "success"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting row '{row_id}' from '{table_name}': {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to delete row.")
    finally:
        if db_manager:
            db_manager.close()


@router.get("/stats")
async def get_stats(org=Depends(get_current_org)):
    """Get statistics for all tables"""
    with FILE_DB_CACHE_LOCK:
        conn_str = get_org_connection_string(org)
    if not conn_str:
        # If DB not configured, return empty list instead of error for overview
        return {"tables": []}
        
    def _get_stats_sync(conn_str):
        db_manager = DatabaseManager(connection_string=conn_str)
        try:
            tables = db_manager.list_tables()
            stats_list = []
            for table in tables:
                stats = db_manager.get_table_stats(table)
                stats_list.append(stats)
            return stats_list
        finally:
            db_manager.close()

    try:
        stats_list = await run_in_threadpool(_get_stats_sync, conn_str)
        return {"tables": stats_list, "org_name": org.name}
    except Exception as e:
        logger.error(f"Error fetching stats: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to fetch statistics")