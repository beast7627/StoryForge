import json,shutil,uuid
from pathlib import Path
from fastapi import APIRouter,Depends,HTTPException
from pydantic import BaseModel,Field
from sqlalchemy.orm import Session
from app.core.config import settings
from app.database.connection import SessionLocal,get_db
from app.database.models import Asset,Job,JobStatus,Project
from app.production.process import run_media_process, versioned_name
router=APIRouter(prefix="/audio",tags=["audio mixing"])
class MixRequest(BaseModel):project_id:str;inputs:list[str]=Field(min_length=1,max_length=32);output_name:str=Field(default="mix.wav",pattern=r"^[A-Za-z0-9_.-]+\.wav$")
def project_paths(project_id:str,items:list[str]):
    root=(settings.projects_root.resolve()/project_id).resolve();paths=[]
    for item in items:
        path=(root/item).resolve()
        if root not in path.parents or not path.is_file():raise ValueError(f"Invalid project audio path: {item}")
        paths.append(path)
    return root,paths
def run_mix_job(job_id:str,project_id:str,inputs:list[str],output_name:str):
    db=SessionLocal();partial=None
    try:
        job=db.get(Job,job_id);job.status=JobStatus.RUNNING;job.progress=5;db.commit();root,paths=project_paths(project_id,inputs);output=root/"audio"/versioned_name(output_name, job_id);output.parent.mkdir(parents=True,exist_ok=True);partial=output.with_name(f".{uuid.uuid4().hex}.partial.wav");args=[shutil.which("ffmpeg") or "ffmpeg","-y"]
        for p in paths:args.extend(["-i",str(p)])
        args.extend(["-filter_complex",f"amix=inputs={len(paths)}:duration=longest:normalize=1","-c:a","pcm_s16le",str(partial)])
        if not run_media_process(args, db, job, 3600):
            return
        partial.replace(output)
        asset=Asset(project_id=project_id,asset_type="audio",relative_path=f"audio/{output.name}",provider="ffmpeg",provenance=json.dumps({"operation":"amix-normalize","inputs":inputs}),approved=False);db.add(asset);db.flush();job.status=JobStatus.COMPLETED;job.progress=100;job.message=f"Audio mix completed: {asset.id}";db.commit()
    except Exception as exc:
        db.rollback();job=db.get(Job,job_id)
        if job:job.status=JobStatus.FAILED;job.message=str(exc)[:2000];db.commit()
    finally:
        if partial:
            partial.unlink(missing_ok=True)
        db.close()
@router.post("/mix",status_code=202)
def mix(payload:MixRequest,db:Session=Depends(get_db)):
    if not db.get(Project,payload.project_id):raise HTTPException(404,"Project not found")
    if not shutil.which("ffmpeg"):raise HTTPException(503,"FFmpeg is unavailable")
    try:project_paths(payload.project_id,payload.inputs)
    except ValueError as exc:raise HTTPException(400,str(exc)) from exc
    job=Job(project_id=payload.project_id,job_type="audio.mix",message="Queued for worker",payload=json.dumps(payload.model_dump()));db.add(job);db.commit();db.refresh(job);return {"job_id":job.id,"status":job.status,"output_name":versioned_name(payload.output_name, job.id)}
