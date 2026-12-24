import json
from datetime import datetime,timedelta,timezone
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.database.models import Job,JobStatus,ResearchSession


def research_session_for_job(db, job):
    if job.job_type == "research.generate":
        try:
            session_id = json.loads(job.payload)["session_id"]
        except (ValueError, TypeError, KeyError):
            return None
        return db.get(ResearchSession, session_id)


def settle_research_session(session, *, cancelled, message=""):
    session.status = "complete" if json.loads(session.report or "{}") else ("draft" if cancelled else "failed")
    session.error = "" if cancelled else message

def recover_interrupted_jobs(db:Session,stale_after_seconds:int=120)->int:
    cutoff=datetime.now(timezone.utc)-timedelta(seconds=stale_after_seconds);jobs=list(db.scalars(select(Job).where(Job.status==JobStatus.RUNNING)))
    recovered=0
    for job in jobs:
        heartbeat=job.heartbeat_at
        if heartbeat is None or heartbeat.replace(tzinfo=heartbeat.tzinfo or timezone.utc)<cutoff:
            job.worker_id=None;job.heartbeat_at=None
            session = research_session_for_job(db, job)
            if job.attempts < job.max_attempts and not job.cancel_requested:
                job.status = JobStatus.QUEUED
                job.message = "Recovered after interrupted worker"
                if session:
                    session.status = "queued"
            else:
                job.status = JobStatus.CANCELLED if job.cancel_requested else JobStatus.FAILED
                job.message = "Cancelled by user" if job.cancel_requested else "Worker interrupted; retry limit reached"
                if session:
                    settle_research_session(session, cancelled=job.cancel_requested, message=job.message)
            recovered+=1
    db.commit();return recovered
