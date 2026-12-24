import asyncio,json
from fastapi import APIRouter, Depends, HTTPException,Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.database.connection import SessionLocal,get_db
from app.database.models import Job, JobStatus
from app.jobs.manager import research_session_for_job, settle_research_session
from app.schemas.job import JobRead

router = APIRouter(prefix="/jobs", tags=["jobs"])


def serialize(job:Job)->dict:
    return {"id":job.id,"project_id":job.project_id,"job_type":job.job_type,"status":job.status.value,"progress":job.progress,"message":job.message,"cancellable":job.cancellable,"attempts":job.attempts,"max_attempts":job.max_attempts,"cancel_requested":job.cancel_requested,"worker_id":job.worker_id,"created_at":job.created_at.isoformat(),"updated_at":job.updated_at.isoformat()}


@router.get("", response_model=list[JobRead])
def list_jobs(db: Session = Depends(get_db)) -> list[Job]:
    return list(db.scalars(select(Job).order_by(Job.created_at.desc()).limit(100)))

@router.get("/events")
async def events(request:Request):
    async def stream():
        last=""
        while not await request.is_disconnected():
            with SessionLocal() as db:
                data=[serialize(job) for job in db.scalars(select(Job).order_by(Job.updated_at.desc()).limit(100))]
            encoded=json.dumps(data)
            if encoded!=last:
                yield f"event: jobs\ndata: {encoded}\n\n";last=encoded
            else:yield ": keep-alive\n\n"
            await asyncio.sleep(1)
    return StreamingResponse(stream(),media_type="text/event-stream",headers={"Cache-Control":"no-cache","X-Accel-Buffering":"no"})

@router.get("/{job_id}",response_model=JobRead)
def get_job(job_id:str,db:Session=Depends(get_db)):
    job=db.get(Job,job_id)
    if not job:raise HTTPException(404,"Job not found")
    return job


@router.post("/{job_id}/cancel", response_model=JobRead)
def cancel_job(job_id: str, db: Session = Depends(get_db)) -> Job:
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if not job.cancellable or job.status not in {JobStatus.QUEUED, JobStatus.RUNNING}:
        raise HTTPException(status_code=409, detail="Job cannot be cancelled")
    queued = db.execute(update(Job).where(
        Job.id == job_id, Job.status == JobStatus.QUEUED, Job.cancellable.is_(True),
    ).values(status=JobStatus.CANCELLED, cancel_requested=True, message="Cancelled before execution")).rowcount
    if queued:
        session = research_session_for_job(db, job)
        if session:
            settle_research_session(session, cancelled=True)
    else:
        running = db.execute(update(Job).where(
            Job.id == job_id, Job.status == JobStatus.RUNNING, Job.cancellable.is_(True),
        ).values(cancel_requested=True, message="Cancellation requested")).rowcount
        if not running:
            raise HTTPException(status_code=409, detail="Job cannot be cancelled")
    db.commit()
    db.refresh(job)
    return job

@router.post("/{job_id}/retry", response_model=JobRead)
def retry_job(job_id: str, db: Session = Depends(get_db)) -> Job:
    job=db.get(Job,job_id)
    if not job:raise HTTPException(404,"Job not found")
    if job.status not in {JobStatus.FAILED,JobStatus.CANCELLED}:raise HTTPException(409,"Only failed or cancelled jobs can be retried")
    if job.attempts>=job.max_attempts:raise HTTPException(409,"Maximum retry attempts reached")
    session = research_session_for_job(db, job)
    if session:
        if session.status in {"queued", "researching"}:
            raise HTTPException(409, "This research session already has an active job")
        session.status = "queued"
        session.error = ""
    job.status=JobStatus.QUEUED;job.cancel_requested=False;job.worker_id=None;job.heartbeat_at=None;job.progress=0;job.message="Queued for retry";db.commit();db.refresh(job);return job

