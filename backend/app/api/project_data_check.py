from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.database.connection import get_db
from app.database.models import AuditEvent, Project
from app.production.backups import project_root, purge_project_storage, remove_backed_up_paths, write_backup

router = APIRouter(prefix="/projects/data-check", tags=["project data check"])


class DisplayedProject(BaseModel):
    id: str = Field(min_length=1, max_length=80)
    name: str = Field(max_length=500)
    status: str = Field(max_length=80)


class CheckRequest(BaseModel):
    displayed_projects: list[DisplayedProject]


class RemoveOrphan(BaseModel):
    confirm: bool


def project_directory_id(value):
    try:
        return str(UUID(value)) == value
    except ValueError:
        return False


def prior_name(db, project_id):
    return db.scalar(select(AuditEvent.detail).where(
        AuditEvent.entity_type == "project", AuditEvent.entity_id == project_id,
        AuditEvent.action == "project.deleted",
    ).order_by(AuditEvent.id.desc()).limit(1))


@router.post("")
def compare_projects(payload: CheckRequest, db: Session = Depends(get_db)):
    backend = {row.id: {"id": row.id, "name": row.name, "status": row.status.value}
               for row in db.scalars(select(Project).order_by(Project.name, Project.id))}
    frontend = {}
    duplicates = []
    for row in payload.displayed_projects:
        if row.id in frontend and row.id not in duplicates:
            duplicates.append(row.id)
        frontend[row.id] = row.model_dump()
    both = [row for key, row in backend.items() if key in frontend]
    backend_only = [row for key, row in backend.items() if key not in frontend]
    frontend_only = [row for key, row in frontend.items() if key not in backend]
    differences = [{"frontend": frontend[row["id"]], "backend": row} for row in both if row != frontend[row["id"]]]
    storage = settings.projects_root.resolve()
    folders = {}
    unsafe = []
    if storage.is_dir():
        for path in sorted(storage.iterdir()):
            if not project_directory_id(path.name):
                continue
            if path.is_symlink() or path.resolve() != path:
                unsafe.append(path.name)
            elif path.is_dir():
                folders[path.name] = path
    orphan_folders = [{"id": key, "name": prior_name(db, key) or f"Unregistered folder {key}"}
                      for key in folders if key not in backend]
    missing_folders = [row for key, row in backend.items() if key not in folders]
    count = sum(map(len, (backend_only, frontend_only, differences, duplicates, orphan_folders, missing_folders, unsafe)))
    return {"backend_count": len(backend), "frontend_count": len(frontend), "storage_folder_count": len(folders),
            "both": both, "backend_only": backend_only, "frontend_only": frontend_only,
            "metadata_differences": differences, "duplicate_frontend_ids": duplicates,
            "orphan_folders": orphan_folders, "missing_folders": missing_folders, "unsafe_folders": unsafe,
            "issue_count": count}


@router.post("/orphan-folders/{project_id}/remove")
def remove_orphan(project_id: str, payload: RemoveOrphan, db: Session = Depends(get_db)):
    source = checked_orphan(db, project_id, payload.confirm)
    name = prior_name(db, project_id) or project_id
    try:
        item = write_backup(db, project_id, name[:160], {}, "orphan storage removed", name[:200])
        with remove_backed_up_paths(db, item, [source]):
            if db.get(Project, project_id):
                raise HTTPException(409, "A live project now owns this folder.")
            db.add(AuditEvent(action="project.orphan_storage_removed", entity_type="project",
                              entity_id=project_id, detail=item.id))
    except OSError as exc:
        raise HTTPException(507, "Could not archive and remove the folder. Check disk space and file access.") from exc
    return {"backup_id": item.id, "backup": item.filename}


def checked_orphan(db, project_id, confirmed):
    if not project_directory_id(project_id):
        raise HTTPException(404, "Project folder not found.")
    if not confirmed:
        raise HTTPException(422, "Confirm removing the orphaned folder.")
    if db.get(Project, project_id):
        raise HTTPException(409, "This folder belongs to a live project. Use the project delete action instead.")
    source = project_root(project_id)
    if not source.is_dir():
        raise HTTPException(404, "Project folder not found.")
    return source


@router.post("/orphan-folders/{project_id}/purge")
def purge_orphan(project_id: str, payload: RemoveOrphan, db: Session = Depends(get_db)):
    source = checked_orphan(db, project_id, payload.confirm)
    return purge_project_storage(db, project_id, source)
