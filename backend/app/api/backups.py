import json,zipfile
from datetime import datetime,timezone
from typing import Literal
from fastapi import APIRouter,Depends,HTTPException,Response
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import func,select
from sqlalchemy.orm import Session
from app.database.connection import get_db
from app.database.models import Asset,AuditEvent,Project,ProjectBackup,Scene,utcnow
from app.production.backups import MANIFEST,archive_path,build_backup
from app.production.metadata import parse_provenance
from app.production.restore import restore_backup
router=APIRouter(prefix="/backups",tags=["backup and provenance"])


class PurgeBackup(BaseModel):
    confirm: bool


class RestoreBackup(BaseModel):
    scope: Literal["project", "scene"]


def utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def backup_view(item):
    due = utc(item.review_at) <= utcnow()
    return {"id": item.id, "project_id": item.project_id, "project_name": item.project_name,
            "backup": item.filename, "size_bytes": item.size_bytes, "reason": item.reason,
            "item_label": item.item_label, "created_at": utc(item.created_at), "review_at": utc(item.review_at),
            "kept": item.kept_at is not None, "review_due": due and item.kept_at is None, "can_delete": due}


def backup_or_404(db, key):
    item = db.get(ProjectBackup, key)
    if not item:
        raise HTTPException(404, "Backup not found.")
    return item


def existing_archive(item):
    path = archive_path(item.filename)
    if not path.is_file():
        raise HTTPException(404, "The backup file is missing from storage.")
    return path


@router.get("")
def list_backups(project_id: str | None = None, db: Session = Depends(get_db)):
    query = select(ProjectBackup).order_by(ProjectBackup.created_at.desc(), ProjectBackup.id.desc())
    if project_id:
        query = query.where(ProjectBackup.project_id == project_id)
    items = list(db.scalars(query))
    live_projects = set(db.scalars(select(Project.id).where(Project.id.in_({item.project_id for item in items}))))
    restored_scenes = set(db.scalars(select(AuditEvent.detail).join(
        Scene, Scene.id == AuditEvent.entity_id,
    ).where(AuditEvent.action == "scene.restored", AuditEvent.detail.in_({item.id for item in items}))))
    return [{**backup_view(item), "restore_scope": (
        "project" if item.project_id not in live_projects and item.reason != "orphan storage removed" else
        "scene" if item.reason == "scene deleted" and item.id not in restored_scenes else None
    )} for item in items]


@router.get("/review-due")
def review_due(db: Session = Depends(get_db)):
    return {"count": db.scalar(select(func.count(ProjectBackup.id)).where(
        ProjectBackup.review_at <= utcnow(), ProjectBackup.kept_at.is_(None),
    ))}


@router.get("/{key}/download")
def download_backup(key: str, db: Session = Depends(get_db)):
    item = backup_or_404(db, key)
    return FileResponse(existing_archive(item), media_type="application/zip", filename=item.filename)


@router.get("/{key}/manifest")
def read_manifest(key: str, db: Session = Depends(get_db)):
    item = backup_or_404(db, key)
    try:
        with zipfile.ZipFile(existing_archive(item)) as archive:
            return json.loads(archive.read(MANIFEST))
    except (ValueError, KeyError, zipfile.BadZipFile) as exc:
        raise HTTPException(409, "The backup manifest could not be read.") from exc


@router.post("/{key}/restore")
def restore(key: str, payload: RestoreBackup, db: Session = Depends(get_db)):
    item = backup_or_404(db, key)
    return restore_backup(db, item, existing_archive(item), payload.scope)


@router.post("/{key}/keep")
def keep_backup(key: str, db: Session = Depends(get_db)):
    item = backup_or_404(db, key)
    if not backup_view(item)["can_delete"]:
        raise HTTPException(409, "This backup is still in its minimum retention period.")
    item.kept_at = utcnow()
    db.commit()
    return backup_view(item)


@router.delete("/{key}", status_code=204)
def delete_backup(key: str, payload: PurgeBackup, db: Session = Depends(get_db)):
    item = backup_or_404(db, key)
    if not backup_view(item)["can_delete"] or not payload.confirm:
        raise HTTPException(409, "Wait until the review date and confirm permanent deletion.")
    path = archive_path(item.filename)
    try:
        db.delete(item)
        db.flush()
        path.unlink(missing_ok=True)
        db.commit()
    except OSError as exc:
        db.rollback()
        raise HTTPException(409, "Could not delete the backup file. Close any programs using it and try again.") from exc
    return Response(status_code=204)


@router.post("/projects/{project_id}",status_code=201)
def create_backup(project_id:str,db:Session=Depends(get_db)):
    project=db.get(Project,project_id)
    if not project:raise HTTPException(404,"Project not found")
    item = build_backup(db, project)
    try:
        db.commit()
    except Exception:
        db.rollback()
        archive_path(item.filename).unlink(missing_ok=True)
        raise
    return backup_view(item)
@router.get("/projects/{project_id}/provenance")
def provenance(project_id:str,db:Session=Depends(get_db)):
    project=db.get(Project,project_id)
    if not project:raise HTTPException(404,"Project not found")
    assets=list(db.scalars(select(Asset).where(Asset.project_id==project_id).order_by(Asset.created_at)))
    return {"project":{"id":project.id,"name":project.name},"generated_at":datetime.now(timezone.utc),"youtube_reminder":"Review applicable synthetic-content disclosure requirements before publishing realistic synthetic media.","assets":[{"id":a.id,"type":a.asset_type,"relative_path":a.relative_path,"provider":a.provider,"approved":a.approved,"stale":a.stale,"provenance":parse_provenance(a.provenance)} for a in assets]}
