import json,uuid
from pathlib import Path
from fastapi import APIRouter,Depends,HTTPException
from pydantic import BaseModel,Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.config import settings
from app.database.connection import SessionLocal,get_db
from app.database.models import Asset,Job,JobStatus,Scene
from app.voice_generation.providers.piper import PiperProvider
from app.production.metadata import parse_provenance
router=APIRouter(prefix="/voices",tags=["voice generation"])
class VoiceRequest(BaseModel):scene_id:str;track_type:str=Field(pattern="^(narration|dialogue)$");text:str=Field(min_length=1,max_length=200000);speaker:str=Field(default="narrator",max_length=160)
async def run_voice_job(job_id:str,scene_id:str,track_type:str,text:str,speaker:str, revision:int | None = None):
    db=SessionLocal()
    try:
        job=db.get(Job,job_id);scene=db.get(Scene,scene_id)
        if not job or not scene:raise RuntimeError("Job or scene no longer exists")
        revision = revision if revision is not None else scene.version
        job.status=JobStatus.RUNNING;job.progress=10;job.message="Synthesizing speech with Piper";db.commit();root=(settings.projects_root.resolve()/scene.project_id).resolve();relative=f"audio/{scene.id}-{track_type}-{uuid.uuid4().hex[:8]}.wav";output=(root/relative).resolve()
        async def cancelled():db.refresh(job);return bool(job.cancel_requested)
        await PiperProvider(settings.piper_model).synthesize(text,output,cancelled)
        current = db.scalar(select(Scene.version).where(Scene.id == scene_id))
        asset=Asset(project_id=scene.project_id,asset_type="audio",relative_path=relative,provider="piper",provenance=json.dumps({"scene_id":scene.id,"track_type":track_type,"speaker":speaker,"model":settings.piper_model,"text":text}),approved=False,stale=current!=revision);db.add(asset);db.flush();job.status=JobStatus.COMPLETED;job.progress=100;job.message=(f"Speech was generated from an older scene revision: {asset.id}" if asset.stale else f"Speech generated: {asset.id}");db.commit()
    except BaseException as exc:
        db.rollback();job=db.get(Job,job_id)
        if job:job.status=JobStatus.CANCELLED if job.cancel_requested else JobStatus.FAILED;job.message=("Cancelled by user" if job.cancel_requested else str(exc))[:2000];db.commit()
    finally:db.close()
@router.get("/provider")
def provider():return PiperProvider(settings.piper_model).status()
@router.post("/generate",status_code=202)
def generate(payload:VoiceRequest,db:Session=Depends(get_db)):
    scene=db.get(Scene,payload.scene_id)
    if not scene:raise HTTPException(404,"Scene not found")
    if not PiperProvider(settings.piper_model).status()["available"]:raise HTTPException(503,"Piper or its configured voice model is unavailable")
    job=Job(project_id=scene.project_id,job_type="voice.generate",message="Queued for worker",payload=json.dumps({**payload.model_dump(), "revision": scene.version}));db.add(job);db.commit();db.refresh(job);return {"job_id":job.id,"status":job.status}
@router.get("/projects/{project_id}/tracks")
def tracks(project_id:str,db:Session=Depends(get_db)):
    return [{"id":a.id,"relative_path":a.relative_path,"approved":a.approved,"provider":a.provider,"provenance":parse_provenance(a.provenance)} for a in db.scalars(select(Asset).where(Asset.project_id==project_id,Asset.asset_type=="audio").order_by(Asset.created_at.desc()))]
