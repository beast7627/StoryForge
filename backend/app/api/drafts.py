import json
import shutil

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.assets import asset_view
from app.database.connection import get_db
from app.database.models import Asset, Job, JobStatus, Scene, Story

router = APIRouter(tags=["draft previews"])


class DraftOptions(BaseModel):
    placeholders_only: bool = False


def queue(db, project_id, kind, payload):
    if not shutil.which("ffmpeg"):
        raise HTTPException(503, "Install FFmpeg and add it to PATH.")
    encoded = json.dumps(payload)
    active = db.scalar(select(Job).where(
        Job.project_id == project_id, Job.job_type == kind, Job.payload == encoded,
        Job.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]),
    ))
    if active:
        return {"job_id": active.id}
    job = Job(project_id=project_id, job_type=kind, payload=encoded, message="Queued for worker")
    db.add(job)
    db.commit()
    return {"job_id": job.id}


@router.post("/stories/{story_id}/draft", status_code=202)
def create_draft(story_id: str, options: DraftOptions | None = None, db: Session = Depends(get_db)):
    story = db.get(Story, story_id)
    if not story:
        raise HTTPException(404, "Story not found")
    if not story.approved or not story.content.strip():
        raise HTTPException(409, "Save and approve a nonempty script first.")
    payload = {"story_id": story.id}
    if options and options.placeholders_only:
        payload["placeholders_only"] = True
    return queue(db, story.project_id, "draft.build", payload)


@router.post("/scenes/{scene_id}/preview", status_code=202)
def regenerate_scene(scene_id: str, db: Session = Depends(get_db)):
    scene = db.get(Scene, scene_id)
    if not scene:
        raise HTTPException(404, "Scene not found")
    return queue(db, scene.project_id, "draft.scene", {"scene_id": scene.id})


@router.get("/stories/{story_id}/draft")
def latest_story_draft(story_id: str, db: Session = Depends(get_db)):
    return latest_job(db, "draft.build", {"story_id": story_id})


@router.get("/scenes/{scene_id}/preview")
def latest_scene_preview(scene_id: str, db: Session = Depends(get_db)):
    return latest_job(db, "draft.scene", {"scene_id": scene_id})


def latest_job(db, kind, payload):
    variants = [json.dumps(payload)]
    if kind == "draft.build":
        variants.append(json.dumps({**payload, "placeholders_only": True}))
    job = db.scalar(select(Job).where(Job.job_type == kind, Job.payload.in_(variants))
                    .order_by(Job.created_at.desc(), Job.id.desc()).limit(1))
    return {"job_id": job.id if job else None}


@router.get("/draft-jobs/{job_id}/asset")
def draft_asset(job_id: str, db: Session = Depends(get_db)):
    job = db.get(Job, job_id)
    if not job or job.job_type not in {"draft.build", "draft.scene"} or job.status != JobStatus.COMPLETED:
        raise HTTPException(404, "Draft output is unavailable")
    asset = db.get(Asset, job.message.rsplit(" ", 1)[-1])
    if not asset or asset.project_id != job.project_id:
        raise HTTPException(404, "Draft output is unavailable")
    return asset_view(asset)
