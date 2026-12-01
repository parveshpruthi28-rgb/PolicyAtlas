"""Durable import saves, independent of the browser request.

Each API process runs one bounded worker. PostgreSQL session locks claim jobs
across processes and survive transaction rollbacks; unfinished jobs are picked
up after a restart. Policy changes and the successful job receipt commit together.
"""

import logging
from datetime import datetime
from threading import Event, Thread

from fastapi import HTTPException
from sqlalchemy import select, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.file_locks import lock_file_operations
from app.models import Import, ImportSaveJob, now
from app.schemas import CommitRequest
from app.services import commit_import
from app.workspace_session import WorkspaceSession

logger = logging.getLogger(__name__)
ACTIVE = ("queued", "running")


def job_response(job: ImportSaveJob) -> dict:
    current = now()
    elapsed = max(0, int(((job.finished_at or current) - job.created_at).total_seconds()))
    progress = job.progress or {}
    eta = None
    if job.status == "running" and progress.get("phase") == "saving" and progress.get("processed_rows", 0) > 0:
        phase_started = datetime.fromisoformat(progress["phase_started_at"])
        seconds = max(0, (current - phase_started).total_seconds())
        if seconds >= 1 and progress["processed_rows"] < progress["total_rows"]:
            eta = max(1, round(seconds / progress["processed_rows"] * (progress["total_rows"] - progress["processed_rows"])))
    return {
        "id": job.id, "import_id": job.import_id, "status": job.status,
        "phase": progress.get("phase", "queued"), "percent": progress.get("percent", 0),
        "processed_rows": progress.get("processed_rows", 0), "total_rows": progress.get("total_rows", 0),
        "elapsed_seconds": elapsed, "eta_seconds": eta,
        "result": job.result, "error": job.error,
    }


def find_job(session, import_id):
    return session.scalar(select(ImportSaveJob).where(ImportSaveJob.import_id == import_id))


def get_save_job(session, import_id):
    if session.get(Import, import_id) is None:
        raise HTTPException(404, "Import not found")
    job = find_job(session, import_id)
    return job_response(job) if job else None


def start_save_job(session, import_id, request: CommitRequest, actor):
    lock_file_operations(session)
    # Serialize submissions without waiting for the worker's long import lock.
    session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
                    {"key": f"import-submit:{session.workspace_id}:{import_id}"})
    job = find_job(session, import_id)
    if job and job.status in (*ACTIVE, "succeeded"):
        return job_response(job)
    draft = session.scalar(select(Import).where(Import.id == import_id).with_for_update())
    if draft is None:
        raise HTTPException(404, "Import not found")
    if draft.status == "discarded":
        raise HTTPException(409, "Discarded imports cannot be saved")
    if job is None:
        job = ImportSaveJob(import_id=import_id, actor=actor)
        session.add(job)
    job.decisions = request.model_dump()
    job.actor = actor
    job.created_at = now()
    job.started_at = job.finished_at = None
    job.result = job.error = None
    job.status = "queued"
    job.progress = {"phase": "queued", "percent": 0, "processed_rows": 0, "total_rows": draft.row_count}
    if draft.status == "committed":
        job.status = "succeeded"
        job.progress = {**job.progress, "phase": "complete", "percent": 100, "processed_rows": draft.row_count}
        job.result = {"id": draft.id, "status": "committed", **draft.summary["commit_result"]}
        job.finished_at = now()
    session.commit()
    return job_response(job)


class ImportSaveWorker:
    def __init__(self, engine):
        self.engine = engine
        self.stopping = Event()
        self.wakeup = Event()
        self.thread = Thread(target=self.run, name="import-save-worker", daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.stopping.set()
        self.wakeup.set()
        self.thread.join(timeout=5)

    def run(self):
        while not self.stopping.is_set():
            try:
                # Global read of job identifiers only; each job executes in its
                # own workspace-scoped session, using the original reviewed input.
                with Session(self.engine) as session:
                    jobs = session.execute(select(ImportSaveJob.workspace_id, ImportSaveJob.id).where(
                        ImportSaveJob.status.in_(ACTIVE),
                    ).order_by(ImportSaveJob.created_at).limit(16)).all()
                for workspace_id, job_id in jobs:
                    if self.stopping.is_set():
                        break
                    self.run_job(workspace_id, job_id)
            except Exception:
                logger.exception("Import save worker could not check its queue")
            self.wakeup.wait(1)
            self.wakeup.clear()

    def run_job(self, workspace_id, job_id):
        key = f"import-job:{workspace_id}:{job_id}"
        with self.engine.connect() as connection:
            claimed = connection.scalar(text("SELECT pg_try_advisory_lock(hashtext(:key))"), {"key": key})
            connection.commit()
            if not claimed:
                return
            monitor_connection = None
            try:
                # Reserve the progress connection before taking policy/file
                # locks, so waiting HTTP writers cannot exhaust its pool slot.
                monitor_connection = self.engine.connect()
                with WorkspaceSession(bind=connection, workspace_id=workspace_id, expire_on_commit=False) as session:
                    job = session.scalar(select(ImportSaveJob).where(ImportSaveJob.id == job_id))
                    if job is None or job.status not in ACTIVE:
                        return
                    progress = {}
                    started_at = job.started_at or now()

                    def report(phase, processed, total):
                        nonlocal progress
                        phase_started = progress.get("phase_started_at") if progress.get("phase") == phase else now().isoformat()
                        percent = min(99, int(processed * 100 / total)) if total else 0
                        progress = {"phase": phase, "processed_rows": processed, "total_rows": total,
                                    "percent": 99 if phase == "committing" else percent,
                                    "phase_started_at": phase_started}
                        # A separate, short transaction makes progress visible
                        # while the policy transaction remains wholly uncommitted.
                        with WorkspaceSession(bind=monitor_connection, workspace_id=workspace_id) as monitor:
                            monitor.execute(update(ImportSaveJob).where(ImportSaveJob.id == job_id).values(
                                status="running", started_at=started_at, progress=progress,
                            ))
                            monitor.commit()

                    def finish(receipt):
                        session.execute(update(ImportSaveJob).where(ImportSaveJob.id == job_id).values(
                            status="succeeded", result=receipt, error=None, finished_at=now(),
                            progress={**progress, "phase": "complete", "percent": 100},
                        ))

                    try:
                        report("validating", 0, job.progress.get("total_rows", 0))
                        commit_import(session, job.import_id, CommitRequest.model_validate(job.decisions), job.actor,
                                      job_id=job_id, progress=report, on_committed=finish)
                    except Exception as exc:
                        session.rollback()
                        if getattr(exc, "connection_invalidated", False):
                            # A lost COMMIT acknowledgement is ambiguous. The
                            # atomic job receipt decides whether to replay; do
                            # not turn a successful save into a failed job.
                            logger.warning("Import save connection was interrupted; persisted status will be recovered")
                            return
                        if isinstance(exc, HTTPException):
                            error = {"status": exc.status_code, "detail": exc.detail}
                        elif isinstance(exc, SQLAlchemyError):
                            error = {"status": 503, "detail": "Database save failed. No partial changes were saved. Refresh the review before retrying."}
                        else:
                            logger.exception("Import save failed")
                            error = {"status": 500, "detail": "Import could not be saved. Refresh the review before retrying."}
                        with WorkspaceSession(bind=monitor_connection, workspace_id=workspace_id) as monitor:
                            monitor.execute(update(ImportSaveJob).where(
                                ImportSaveJob.id == job_id, ImportSaveJob.status.in_(ACTIVE),
                            ).values(
                                status="failed", error=error, finished_at=now(),
                            ))
                            monitor.commit()
            finally:
                # Session-level locks must never return to the connection pool.
                try:
                    connection.rollback()
                    connection.execute(text("SELECT pg_advisory_unlock(hashtext(:key))"), {"key": key})
                    connection.commit()
                except Exception:
                    connection.invalidate()
                    raise
                finally:
                    if monitor_connection is not None:
                        monitor_connection.close()
