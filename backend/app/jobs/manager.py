from datetime import datetime,timedelta,timezone
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.database.models import Job,JobStatus

def recover_interrupted_jobs(db:Session,stale_after_seconds:int=120)->int:
    cutoff=datetime.now(timezone.utc)-timedelta(seconds=stale_after_seconds);jobs=list(db.scalars(select(Job).where(Job.status==JobStatus.RUNNING)))
    recovered=0
    for job in jobs:
        heartbeat=job.heartbeat_at
        if heartbeat is None or heartbeat.replace(tzinfo=heartbeat.tzinfo or timezone.utc)<cutoff:
            job.worker_id=None;job.heartbeat_at=None
            if job.attempts<job.max_attempts and not job.cancel_requested:job.status=JobStatus.QUEUED;job.message="Recovered after interrupted worker"
            else:job.status=JobStatus.FAILED;job.message="Worker interrupted; retry limit reached"
            recovered+=1
    db.commit();return recovered
