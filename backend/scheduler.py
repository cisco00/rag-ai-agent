
import logging
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger
from datetime import datetime, timedelta
import asyncio
import os

from models import get_db, ScheduledReport, Organization, DataSource, update_data_source_sync, PipelineSchedule, SavedPipeline
from email_service import send_scheduled_report_email
from org_context_manager import OrgContextManager
from database import DatabaseManager
import httpx
import pandas as pd
import json

logger = logging.getLogger(__name__)

scheduler = BackgroundScheduler()

def check_all_org_goals():
    """Daily: re-measure every org's goals and notify when one slips (at risk / off track)."""
    try:
        from models import SessionLocal, Organization
        import knowledge
        db = SessionLocal()
        try:
            orgs = db.query(Organization).all()
        finally:
            db.close()
        for org in orgs:
            try:
                knowledge.check_org_goals(org, notify=True)
            except Exception as exc:
                logger.warning("goal check failed for org %s: %s", getattr(org, "id", "?"), exc)
    except Exception as exc:
        logger.error("check_all_org_goals failed: %s", exc, exc_info=True)


def start_scheduler():
    """Start the background scheduler."""
    if not scheduler.running:
        scheduler.start()
        try:
            scheduler.add_job(check_all_org_goals, 'cron', hour=6, minute=0,
                              id="goal_checks_daily", replace_existing=True, misfire_grace_time=3600)
        except Exception as exc:
            logger.warning("Could not schedule daily goal checks: %s", exc)
        try:
            import file_backup
            scheduler.add_job(file_backup.backup_all, 'cron', hour=3, minute=30,
                              id="file_backup_daily", replace_existing=True, misfire_grace_time=3600)
        except Exception as exc:
            logger.warning("Could not schedule daily file backup: %s", exc)
        try:
            from investigation_orchestrator import run_due_schedules
            scheduler.add_job(run_due_schedules, 'interval', minutes=15,
                              id="investigation_schedules", replace_existing=True, misfire_grace_time=600)
        except Exception as exc:
            logger.warning("Could not schedule recurring investigations: %s", exc)
        logger.info("Scheduler started")

def shutdown_scheduler():
    """Shutdown the scheduler."""
    if scheduler.running:
        scheduler.shutdown()
        logger.info("Scheduler shutdown")

def execute_data_source_sync(source_id: int):
    """
    Background job to synchronize a data source (e.g., API refresh).
    """
    logger.info(f"Starting background sync for DataSource {source_id}")
    
    try:
        with get_db() as db:
            source = db.query(DataSource).filter(DataSource.id == source_id).first()
            if not source or not source.is_active:
                logger.warning(f"DataSource {source_id} not found or inactive")
                return
            
            org = db.query(Organization).filter(Organization.id == source.org_id).first()
            if not org:
                logger.error(f"Organization missing for DataSource {source_id}")
                return
            
            details = json.loads(source.connection_details)
            # Refreshes go where the user originally agreed to put the data. Anything not
            # explicitly saved to the connected DB stays on the platform store.
            if details.get('destination') == 'platform':
                from platform_store import platform_store_conn
                target_conn = platform_store_conn(org.api_key)
            else:
                target_conn = org.db_connection_string
            if not target_conn:
                logger.error(f"No database to refresh DataSource {source_id} into")
                return
            
            if source.source_type == 'api':
                url = details.get('url')
                method = details.get('method', 'GET')
                headers = details.get('headers')
                params = details.get('params')
                
                # Fetch fresh data
                with httpx.Client() as client:
                    resp = client.request(method, url, headers=headers, params=params, timeout=60.0)
                    resp.raise_for_status()
                    data = resp.json()
                
                # Convert to DataFrame
                if isinstance(data, list):
                    df = pd.DataFrame(data)
                elif isinstance(data, dict):
                    found_list = False
                    for key, val in data.items():
                        if isinstance(val, list) and len(val) > 0 and isinstance(val[0], dict):
                            df = pd.DataFrame(val)
                            found_list = True
                            break
                    if not found_list:
                         df = pd.DataFrame([data])
                else:
                     logger.error(f"Could not parse API data for Source {source_id}")
                     return

                # Update database
                db_manager = DatabaseManager(connection_string=target_conn)
                success = db_manager.load_dataframe(df, source.table_name, if_exists='replace')
                db_manager.close()
                
                if success:
                    update_data_source_sync(source.id, datetime.utcnow())
                    logger.info(f"Successfully synced DataSource {source_id} to table '{source.table_name}'")
            
            elif source.source_type.startswith('crm_'):
                from crm_sync import run_crm_sync
                # For background sync, we sync default objects
                async def _sync():
                    return await run_crm_sync(source, org)
                
                # Run async in current thread but use run_in_executor if needed
                # Actually, APScheduler is running this in a thread, so we can use asyncio.run
                sync_results = asyncio.run(_sync())
                
                if any(res["status"] == "success" for res in sync_results.values()):
                    update_data_source_sync(source.id, datetime.utcnow())
                    logger.info(f"Successfully synced CRM DataSource {source_id}")
                else:
                    logger.error(f"Failed to sync CRM DataSource {source_id}")

            # Schedule next run
            if source.refresh_interval:
                next_run = datetime.utcnow() + timedelta(minutes=source.refresh_interval)
                schedule_job_for_source(source.id, next_run)

    except Exception as e:
        logger.error(f"Error syncing DataSource {source_id}: {e}", exc_info=True)

def schedule_job_for_source(source_id: int, run_date: datetime):
    """Schedule a data source sync job."""
    scheduler.add_job(
        execute_data_source_sync,
        'date',
        run_date=run_date,
        args=[source_id],
        id=f"source_sync_{source_id}",
        replace_existing=True,
        misfire_grace_time=None
    )
    logger.info(f"Scheduled sync for DataSource {source_id} at {run_date}")

def execute_scheduled_report(report_id: int):
    """
    Execute a single scheduled report.
    This function is called by the scheduler.
    """
    logger.info(f"Executing scheduled report {report_id}")
    
    try:
        # Create a new DB session
        with get_db() as db:
            report = db.query(ScheduledReport).filter(ScheduledReport.id == report_id).first()
            if not report or not report.is_active:
                logger.warning(f"Report {report_id} not found or inactive")
                return

            org = db.query(Organization).filter(Organization.id == report.org_id).first()
            if not org:
                logger.error(f"Organization {report.org_id} not found for report {report_id}")
                return
            
            # Setup Analytics Agent with Org's DB
            # Note: We need to handle the case where db_connection_string is None
            if not org.db_connection_string:
                logger.warning(f"No DB configured for org {org.name}, skipping report")
                return

            from main import AnalyticsAgent
            with AnalyticsAgent(connection_string=org.db_connection_string, observability_tags=[f"org:{org.id}"]) as agent:
                # Run the query
                # AnalyticsAgent.run_query is synchronous
                result = agent.run_query(report.query)
                
                # Send styled HTML report emails
                recipients = report.recipients.split(',')
                for email in recipients:
                    email = email.strip()
                    if email:
                        send_scheduled_report_email(
                            to_email=email,
                            query=report.query,
                            analysis=result['text'],
                            frequency=report.frequency,
                        )
                
                # Update next_run_at
                if report.frequency == 'daily':
                    report.next_run_at += timedelta(days=1)
                elif report.frequency == 'weekly':
                    report.next_run_at += timedelta(weeks=1)
                elif report.frequency == 'biweekly':
                    report.next_run_at += timedelta(weeks=2)
                elif report.frequency == 'monthly':
                    report.next_run_at += timedelta(days=30) # Approx
                
                db.commit()
                logger.info(f"Report {report_id} executed successfully. Next run: {report.next_run_at}")

                # In-app notification
                try:
                    from routers.notifications import create_notification
                    freq_label = report.frequency.title()
                    create_notification(
                        org_id=org.id,
                        title=f"📊 {freq_label} report ready",
                        type="report",
                        message=f"Query: {report.query[:120]}{'…' if len(report.query) > 120 else ''}",
                        link="/reports",
                    )
                except Exception:
                    pass

                # Schedule the next run
                schedule_job_for_report(report.id, report.next_run_at)

    except Exception as e:
        logger.error(f"Error executing report {report_id}: {e}", exc_info=True)

def schedule_job_for_report(report_id: int, run_date: datetime):
    """
    Add a job to the scheduler.
    """
    scheduler.add_job(
        execute_scheduled_report, 
        'date', 
        run_date=run_date, 
        args=[report_id],
        id=f"report_{report_id}",
        replace_existing=True,
        misfire_grace_time=None
    )
    logger.info(f"Scheduled job for report {report_id} at {run_date}")

def refresh_jobs():
    """
    Load all active jobs from DB and schedule them.
    Should be called on startup.
    """
    logger.info("Refreshing scheduled jobs from database")
    try:
        with get_db() as db:
            reports = db.query(ScheduledReport).filter(
                ScheduledReport.is_active == 1
            ).all()
            
            for report in reports:
                schedule_job_for_report(report.id, report.next_run_at)
            
            # Load and schedule data source syncs
            sources = db.query(DataSource).filter(
                DataSource.is_active == 1,
                DataSource.refresh_interval != None
            ).all()

            for source in sources:
                # If never synced, sync now. Otherwise schedule based on interval.
                if not source.last_synced_at:
                    run_at = datetime.utcnow() + timedelta(seconds=10)
                else:
                    run_at = source.last_synced_at + timedelta(minutes=source.refresh_interval)
                    if run_at < datetime.utcnow():
                        run_at = datetime.utcnow() + timedelta(seconds=10)
                
                schedule_job_for_source(source.id, run_at)
                
            # Load active pipeline schedules
            pipeline_scheds = db.query(PipelineSchedule).filter(
                PipelineSchedule.is_active == 1
            ).all()
            for ps in pipeline_scheds:
                run_at = ps.next_run_at
                if run_at < datetime.utcnow():
                    run_at = datetime.utcnow() + timedelta(seconds=10)
                schedule_pipeline_job(ps.id, run_at)

            logger.info(
                f"Loaded {len(reports)} reports, {len(sources)} data source syncs, "
                f"{len(pipeline_scheds)} pipeline schedules"
            )
    except Exception as e:
        logger.error(f"Failed to refresh jobs: {e}", exc_info=True)

# ── Pipeline schedule helpers ────────────────────────────────────────────────

def _next_run_for_frequency(freq: str, from_dt: datetime) -> datetime:
    """Return the next scheduled datetime given a frequency string."""
    freq = freq.lower()
    if freq == 'hourly':
        return from_dt + timedelta(hours=1)
    elif freq == 'daily':
        return from_dt + timedelta(days=1)
    elif freq == 'weekly':
        return from_dt + timedelta(weeks=1)
    elif freq == 'monthly':
        return from_dt + timedelta(days=30)
    else:
        return from_dt + timedelta(days=1)


def execute_pipeline_schedule(schedule_id: int):
    """
    Background job: re-run a saved pipeline and write the transformed result.
    Called by APScheduler. Runs in its own thread — no async.
    """
    logger.info(f"Executing pipeline schedule {schedule_id}")
    try:
        with get_db() as db:
            sched = db.query(PipelineSchedule).filter(PipelineSchedule.id == schedule_id).first()
            if not sched or not sched.is_active:
                logger.warning(f"PipelineSchedule {schedule_id} not found or inactive — skipping")
                return

            pipeline = db.query(SavedPipeline).filter(SavedPipeline.id == sched.pipeline_id).first()
            if not pipeline:
                sched.last_run_status = 'error'
                sched.last_run_message = f"SavedPipeline {sched.pipeline_id} not found"
                db.commit()
                return

            org = db.query(Organization).filter(Organization.id == sched.org_id).first()
            if not org or not org.db_connection_string:
                sched.last_run_status = 'error'
                sched.last_run_message = "No DB configured for organisation"
                db.commit()
                return

            # Run the pipeline
            from transformations import DataTransformer
            from database import DatabaseManager
            import pandas as pd

            db_manager = DatabaseManager(connection_string=org.db_connection_string)
            try:
                df = db_manager.execute_query(f'SELECT * FROM "{pipeline.table_name}"')
                if df is None or df.empty:
                    raise ValueError(f"Source table '{pipeline.table_name}' is empty or unreachable")

                ops = json.loads(pipeline.operations)
                df_out = DataTransformer.apply_transformations(df, ops)

                target = f"transformed_{pipeline.table_name}"
                ok = db_manager.load_dataframe(df_out, target, if_exists='replace')
                if not ok:
                    raise RuntimeError(f"Failed to write to '{target}'")

                sched.last_run_status  = 'success'
                sched.last_run_message = (
                    f"Wrote {len(df_out):,} rows → {target} "
                    f"({datetime.utcnow().strftime('%Y-%m-%d %H:%M UTC')})"
                )
            finally:
                db_manager.close()

            # Advance next_run_at
            sched.last_run_at  = datetime.utcnow()
            sched.next_run_at  = _next_run_for_frequency(sched.frequency, datetime.utcnow())
            db.commit()

            # Schedule the next run
            schedule_pipeline_job(sched.id, sched.next_run_at)
            logger.info(
                f"Pipeline schedule {schedule_id} OK — "
                f"next run: {sched.next_run_at}"
            )

    except Exception as e:
        logger.error(f"Error executing pipeline schedule {schedule_id}: {e}", exc_info=True)
        try:
            with get_db() as db:
                sched = db.query(PipelineSchedule).filter(PipelineSchedule.id == schedule_id).first()
                if sched:
                    sched.last_run_status  = 'error'
                    sched.last_run_message = str(e)
                    sched.last_run_at      = datetime.utcnow()
                    db.commit()
        except Exception:
            pass


def schedule_pipeline_job(schedule_id: int, run_date: datetime):
    """Add (or replace) an APScheduler job for a pipeline schedule."""
    scheduler.add_job(
        execute_pipeline_schedule,
        'date',
        run_date=run_date,
        args=[schedule_id],
        id=f"pipeline_schedule_{schedule_id}",
        replace_existing=True,
        misfire_grace_time=None,
    )
    logger.info(f"Scheduled pipeline job {schedule_id} at {run_date}")


def run_organizational_learning():
    """
    Background job to process pending user corrections across all organizations.
    This allows the AI to learn from feedback automatically.
    """
    logger.info("Running scheduled organizational learning task")
    try:
        from main import AnalyticsAgent
        from config import get_agent_config
        
        # Get main event loop for async processing
        import asyncio
        import api
        loop = getattr(api, "_main_loop", None)
        if not loop:
             try:
                 loop = asyncio.get_running_loop()
             except RuntimeError:
                 logger.error("Could not get running event loop for organizational learning")
                 return

        with get_db() as db:
            orgs = db.query(Organization).all()
            for org in orgs:
                try:
                    # Initialize OrgContextManager
                    # We need an LLM caller. We'll use a temporary AnalyticsAgent for this.
                    # This ensures we use the correct LLM provider and token.
                    context_manager = OrgContextManager(org.id)
                    
                    # Define an LLM caller that OrgContextManager can use
                    async def llm_caller(prompt: str) -> str:
                        # Use a dedicated AnalyticsAgent to get a configured LLM client
                        # We don't necessarily need a database connection for just LLM calls,
                        # but AnalyticsAgent requires it. We'll use the org's connection if available.
                        with AnalyticsAgent(connection_string=org.db_connection_string, observability_tags=[f"org:{org.id}"]) as agent:
                            response = agent.client.chat_completion(
                                model=agent.config.model_name,
                                messages=[{"role": "user", "content": prompt}]
                            )
                            return response.choices[0].message.content

                    context_manager.llm_caller = llm_caller
                    
                    # Process corrections async
                    # We use run_coroutine_threadsafe because APScheduler runs in threads
                    future = asyncio.run_coroutine_threadsafe(
                        context_manager.process_pending_corrections(), 
                        loop
                    )
                    # We don't strictly need to wait for the result here if we want it completely backgrounded,
                    # but waiting (with timeout) lets us log progress.
                    processed_count = future.result(timeout=60)
                    if processed_count > 0:
                        logger.info(f"Org {org.id}: Processed {processed_count} corrections")
                        
                except Exception as org_exc:
                    logger.error(f"Failed learning for org {org.id}: {org_exc}")
                    
    except Exception as e:
        logger.error(f"Error in organizational learning background job: {e}", exc_info=True)
