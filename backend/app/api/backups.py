import json,tempfile,uuid,zipfile
from datetime import datetime,timezone
from pathlib import Path
from fastapi import APIRouter,Depends,HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.config import settings
from app.database.connection import get_db
from app.database.models import Asset,Project
from app.production.metadata import parse_provenance
router=APIRouter(prefix="/backups",tags=["backup and provenance"])
def root(project_id:str)->Path:return (settings.projects_root.resolve()/project_id).resolve()
@router.post("/projects/{project_id}",status_code=201)
def create_backup(project_id:str,db:Session=Depends(get_db)):
    project=db.get(Project,project_id)
    if not project:raise HTTPException(404,"Project not found")
    source = root(project_id)
    source.mkdir(parents=True, exist_ok=True)
    backup_dir = settings.projects_root.resolve() / "_backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    target = backup_dir / f"{project_id}-{stamp}-{uuid.uuid4().hex}.zip"
    assets = db.scalars(select(Asset).where(Asset.project_id == project_id))
    manifest = {"project_id": project.id, "name": project.name, "created_at": stamp, "assets": [
        {"id": asset.id, "type": asset.asset_type, "path": asset.relative_path,
         "provider": asset.provider, "provenance": parse_provenance(asset.provenance)}
        for asset in assets
    ]}
    with tempfile.TemporaryDirectory(dir=backup_dir) as folder:
        partial = Path(folder) / "backup.zip"
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in source.rglob("*"):
                relative = path.relative_to(source)
                if path.is_file() and source in path.resolve().parents and relative.as_posix() != "storyforge-backup.json":
                    archive.write(path, relative)
            archive.writestr("storyforge-backup.json", json.dumps(manifest, indent=2))
        partial.replace(target)
    return {"backup":target.name,"size_bytes":target.stat().st_size}
@router.get("/projects/{project_id}/provenance")
def provenance(project_id:str,db:Session=Depends(get_db)):
    project=db.get(Project,project_id)
    if not project:raise HTTPException(404,"Project not found")
    assets=list(db.scalars(select(Asset).where(Asset.project_id==project_id).order_by(Asset.created_at)))
    return {"project":{"id":project.id,"name":project.name},"generated_at":datetime.now(timezone.utc),"youtube_reminder":"Review applicable synthetic-content disclosure requirements before publishing realistic synthetic media.","assets":[{"id":a.id,"type":a.asset_type,"relative_path":a.relative_path,"provider":a.provider,"approved":a.approved,"stale":a.stale,"provenance":parse_provenance(a.provenance)} for a in assets]}
