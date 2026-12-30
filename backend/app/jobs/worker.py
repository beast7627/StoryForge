import asyncio,json,logging,os,socket,time,uuid,threading
from datetime import datetime,timezone
from sqlalchemy import select,update
from app.api.images import run_image_job
from app.api.rendering import run_render,run_timeline_render
from app.database.connection import SessionLocal
from app.database.migrations import upgrade_database
from app.database.models import Job,JobStatus
from app.jobs.manager import recover_interrupted_jobs
from app.production.planner import execute_breakdown_job
from app.api.videos import run_video_job
from app.api.voices import run_voice_job
from app.api.audio_mixing import run_mix_job
from app.api.research import execute_research_job
from app.production.drafts import execute_draft
from app.production.lora import COMPARE_JOB, TRAIN_JOB, execute_lora

log=logging.getLogger("storyforge.worker")
WORKER_ID=f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
def claim_job():
    with SessionLocal() as db:
        candidate=select(Job.id).where(Job.status==JobStatus.QUEUED,Job.cancel_requested.is_(False)).order_by(Job.created_at).limit(1).scalar_subquery()
        claimed=db.execute(update(Job).where(Job.id==candidate,Job.status==JobStatus.QUEUED,Job.cancel_requested.is_(False)).values(status=JobStatus.RUNNING,worker_id=WORKER_ID,attempts=Job.attempts+1,heartbeat_at=datetime.now(timezone.utc),message=f"Claimed by {WORKER_ID}").returning(Job.id)).scalar_one_or_none()
        db.commit()
        if not claimed:return None
        job=db.get(Job,claimed);return job.id,job.job_type,json.loads(job.payload or "{}")

def heartbeat(job_id:str,stop:threading.Event):
    while not stop.wait(30):
        with SessionLocal() as db:
            updated=db.execute(update(Job).where(Job.id==job_id,Job.status==JobStatus.RUNNING,Job.worker_id==WORKER_ID).values(heartbeat_at=datetime.now(timezone.utc))).rowcount
            db.commit()
            if not updated:return
def fail(job_id:str,message:str):
    with SessionLocal() as db:
        job=db.get(Job,job_id)
        if job:job.status=JobStatus.FAILED;job.message=message[:2000];db.commit()
def dispatch(job_id:str,kind:str,payload:dict):
    if kind=="image.generate":asyncio.run(run_image_job(job_id,payload["shot_id"],payload["workflow"],payload.get("prompt",""),payload.get("negative_prompt",""),payload.get("revision")))
    elif kind=="render.concat":run_render(job_id,payload["project_id"],payload["inputs"],payload["output_name"])
    elif kind=="render.timeline":run_timeline_render(job_id,payload["timeline_id"],payload.get("audio_preset","manual"))
    elif kind=="planning.breakdown":asyncio.run(execute_breakdown_job(job_id,payload["project_id"],payload["story_id"]))
    elif kind=="video.generate":asyncio.run(run_video_job(job_id,payload["shot_id"],payload["workflow"],payload["mode"],payload.get("prompt",""),payload.get("revision")))
    elif kind=="voice.generate":asyncio.run(run_voice_job(job_id,payload["scene_id"],payload["track_type"],payload["text"],payload.get("speaker","narrator"),payload.get("revision")))
    elif kind=="audio.mix":run_mix_job(job_id,payload["project_id"],payload["inputs"],payload["output_name"])
    elif kind=="research.generate":asyncio.run(execute_research_job(job_id,payload["session_id"]))
    elif kind in {"draft.build","draft.scene"}:asyncio.run(execute_draft(job_id,payload))
    elif kind in {TRAIN_JOB, COMPARE_JOB}:execute_lora(job_id,kind,payload)
    else:fail(job_id,f"No registered worker handler for {kind}")
def main():
    logging.basicConfig(level=logging.INFO);upgrade_database()
    with SessionLocal() as db:recover_interrupted_jobs(db)
    log.info("Worker %s started",WORKER_ID)
    try:
        while True:
            claimed=claim_job()
            if claimed:
                stop=threading.Event();pulse=threading.Thread(target=heartbeat,args=(claimed[0],stop),daemon=True);pulse.start()
                try:dispatch(*claimed)
                except Exception as exc:fail(claimed[0],str(exc))
                finally:stop.set();pulse.join(timeout=2)
            else:time.sleep(1)
    except KeyboardInterrupt:log.info("Worker stopped")
if __name__=="__main__":main()
