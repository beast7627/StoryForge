from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.database.models import Job, JobStatus, Project, ProjectStatus
from app.core.config import settings

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/summary")
def summary(db: Session = Depends(get_db)) -> dict:
    project_counts = dict(db.execute(select(Project.status, func.count()).group_by(Project.status)).all())
    active_jobs = db.scalar(select(func.count()).select_from(Job).where(Job.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]))) or 0
    recent = list(db.scalars(select(Project).order_by(Project.updated_at.desc()).limit(5)))
    return {
        "projects": {
            "total": sum(project_counts.values()),
            "active": project_counts.get(ProjectStatus.ACTIVE, 0),
            "completed": project_counts.get(ProjectStatus.COMPLETED, 0),
            "draft": project_counts.get(ProjectStatus.DRAFT, 0),
        },
        "active_jobs": active_jobs,
        "recent_projects": [{"id": p.id, "name": p.name, "story_title": p.story_title, "status": p.status.value, "updated_at": p.updated_at} for p in recent],
        "generation_providers": {"llm": "configured" if settings.ollama_model else "not_configured", "image": "configured" if settings.comfyui_url else "not_configured", "video": "configured" if settings.comfyui_url else "not_configured", "tts": "configured" if settings.piper_model else "not_configured", "research": "configured" if settings.gemini_api_key else "not_configured"},
    }

