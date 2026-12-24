import json,uuid
from pathlib import Path
from fastapi import APIRouter,Depends,HTTPException
from pydantic import BaseModel,Field
from sqlalchemy.orm import Session
from app.core.config import settings
from app.database.connection import SessionLocal,get_db
from app.database.models import Asset,Job,JobStatus,Scene,Shot
from app.image_generation.providers.comfyui import ComfyUIProvider
from app.production.metadata import parse_provenance
from app.api.assets import approve_current_asset
from app.production.revisions import shot_media_revision

router=APIRouter(prefix="/images",tags=["image generation"])
class ImageRequest(BaseModel):
    shot_id:str;workflow:dict;prompt:str=Field(default="",max_length=50000);negative_prompt:str=Field(default="",max_length=50000)

async def run_image_job(job_id:str,shot_id:str,workflow:dict,prompt:str,negative:str, revision=None):
    db=SessionLocal()
    try:
        job=db.get(Job,job_id)
        if not job or job.status==JobStatus.CANCELLED:return
        job.status=JobStatus.RUNNING;job.progress=5;job.message="Submitted to ComfyUI";db.commit()
        shot=db.get(Shot,shot_id);scene=db.get(Scene,shot.scene_id) if shot else None
        if not shot or not scene:raise RuntimeError("Shot no longer exists")
        relative=f"images/{shot.id}-{uuid.uuid4().hex[:8]}.png";output=(settings.projects_root.resolve()/scene.project_id/relative).resolve();root=(settings.projects_root.resolve()/scene.project_id).resolve()
        if root not in output.parents:raise RuntimeError("Unsafe output path")
        revision = revision if revision is not None else shot_media_revision(db, shot_id)
        async def cancelled():
            db.refresh(job);return bool(job.cancel_requested)
        result=await ComfyUIProvider(settings.comfyui_url).generate(workflow,output,cancelled)
        asset=Asset(project_id=scene.project_id,shot_id=shot.id,asset_type="image",relative_path=relative,provider="comfyui",provenance=json.dumps({"prompt":prompt,"negative_prompt":negative,"comfyui":result}),approved=False,stale=shot_media_revision(db, shot_id) != revision);db.add(asset);db.flush();job.status=JobStatus.COMPLETED;job.progress=100;job.message=(f"Image was generated from an older shot revision: {asset.id}" if asset.stale else f"Image generated: {asset.id}");db.commit()
    except BaseException as exc:
        db.rollback();job=db.get(Job,job_id)
        if job:
            job.status=JobStatus.CANCELLED if job.cancel_requested else JobStatus.FAILED;job.message=("Cancelled by user" if job.cancel_requested else str(exc))[:2000];db.commit()
    finally:db.close()

@router.get("/provider")
async def provider():return {"provider":"comfyui","available":await ComfyUIProvider(settings.comfyui_url).available(),"url":settings.comfyui_url}
@router.post("/generate",status_code=202)
async def generate(payload:ImageRequest,db:Session=Depends(get_db)):
    shot=db.get(Shot,payload.shot_id)
    if not shot:raise HTTPException(404,"Shot not found")
    if not await ComfyUIProvider(settings.comfyui_url).available():raise HTTPException(503,"ComfyUI is unavailable. Start it and verify STORYFORGE_COMFYUI_URL.")
    scene=db.get(Scene,shot.scene_id);job=Job(project_id=scene.project_id,job_type="image.generate",message="Queued for worker",payload=json.dumps({**payload.model_dump(), "revision": shot_media_revision(db, shot.id)}));db.add(job);db.commit();db.refresh(job);return {"job_id":job.id,"status":job.status}
@router.get("/shots/{shot_id}/assets")
def assets(shot_id:str,db:Session=Depends(get_db)):
    if not db.get(Shot,shot_id):raise HTTPException(404,"Shot not found")
    return [{"id":a.id,"relative_path":a.relative_path,"provider":a.provider,"approved":a.approved,"stale":a.stale,"provenance":parse_provenance(a.provenance)} for a in db.query(Asset).filter(Asset.shot_id==shot_id,Asset.asset_type=="image").order_by(Asset.created_at.desc())]
@router.post("/assets/{asset_id}/approve")
def approve(asset_id:str,db:Session=Depends(get_db)):
    asset = approve_current_asset(db, asset_id, "image")
    return {"id": asset.id, "approved": asset.approved}
