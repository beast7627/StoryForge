import json,uuid
from pathlib import Path
from fastapi import APIRouter,Depends,HTTPException
from pydantic import BaseModel,Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.config import settings
from app.database.connection import SessionLocal,get_db
from app.database.models import Asset,Job,JobStatus,Scene,Shot
from app.video_generation.providers.comfyui import ComfyUIVideoProvider
from app.api.assets import approve_current_asset
from app.production.revisions import shot_media_revision
router=APIRouter(prefix="/videos",tags=["video generation"])
class VideoRequest(BaseModel):
    shot_id:str;workflow:dict;mode:str=Field(default="image-to-video",pattern="^(text-to-video|image-to-video|animate-still)$");prompt:str=Field(default="",max_length=50000)
async def run_video_job(job_id:str,shot_id:str,workflow:dict,mode:str,prompt:str, revision=None):
    db=SessionLocal()
    try:
        job=db.get(Job,job_id);shot=db.get(Shot,shot_id);scene=db.get(Scene,shot.scene_id) if shot else None
        if not job or not shot or not scene:raise RuntimeError("Job or shot no longer exists")
        job.status=JobStatus.RUNNING;job.progress=5;job.message="Submitted video workflow to ComfyUI";db.commit();root=(settings.projects_root.resolve()/scene.project_id).resolve();stem=root/f"videos/{shot.id}-{uuid.uuid4().hex[:8]}"
        revision = revision if revision is not None else shot_media_revision(db, shot_id)
        async def cancelled():db.refresh(job);return bool(job.cancel_requested)
        result=await ComfyUIVideoProvider(settings.comfyui_url).generate(workflow,stem,cancelled);path=Path(result["output"]);relative=path.relative_to(root).as_posix();asset=Asset(project_id=scene.project_id,shot_id=shot.id,asset_type="video",relative_path=relative,provider="comfyui",provenance=json.dumps({"mode":mode,"prompt":prompt,"comfyui":result}),approved=False,stale=shot_media_revision(db, shot_id) != revision);db.add(asset);db.flush();job.status=JobStatus.COMPLETED;job.progress=100;job.message=(f"Video was generated from an older shot revision: {asset.id}" if asset.stale else f"Video generated: {asset.id}");db.commit()
    except BaseException as exc:
        db.rollback();job=db.get(Job,job_id)
        if job:job.status=JobStatus.CANCELLED if job.cancel_requested else JobStatus.FAILED;job.message=("Cancelled by user" if job.cancel_requested else str(exc))[:2000];db.commit()
    finally:db.close()
@router.get("/provider")
async def provider():return {"provider":"comfyui-video","available":await ComfyUIVideoProvider(settings.comfyui_url).available(),"capabilities":["text-to-video","image-to-video","animate-still"]}
@router.post("/generate",status_code=202)
async def generate(payload:VideoRequest,db:Session=Depends(get_db)):
    shot=db.get(Shot,payload.shot_id)
    if not shot:raise HTTPException(404,"Shot not found")
    if not await ComfyUIVideoProvider(settings.comfyui_url).available():raise HTTPException(503,"ComfyUI video provider is unavailable")
    scene=db.get(Scene,shot.scene_id);job=Job(project_id=scene.project_id,job_type="video.generate",message="Queued for worker",payload=json.dumps({**payload.model_dump(), "revision": shot_media_revision(db, shot.id)}),max_attempts=2);db.add(job);db.commit();db.refresh(job);return {"job_id":job.id,"status":job.status}
@router.get("/shots/{shot_id}/assets")
def assets(shot_id:str,db:Session=Depends(get_db)):
    if not db.get(Shot,shot_id):raise HTTPException(404,"Shot not found")
    return [{"id":a.id,"relative_path":a.relative_path,"approved":a.approved,"stale":a.stale,"provider":a.provider} for a in db.scalars(select(Asset).where(Asset.shot_id==shot_id,Asset.asset_type=="video").order_by(Asset.created_at.desc()))]
@router.post("/assets/{asset_id}/approve")
def approve(asset_id:str,db:Session=Depends(get_db)):
    asset = approve_current_asset(db, asset_id, "video")
    return {"id": asset.id, "approved": asset.approved}
