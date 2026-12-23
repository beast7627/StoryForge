import json,shutil,uuid,zipfile
from datetime import datetime,timezone
from pathlib import Path
from fastapi import APIRouter,Depends,HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.config import settings
from app.database.connection import get_db
from app.database.models import Asset,Project
router=APIRouter(prefix="/backups",tags=["backup and provenance"])
def root(project_id:str)->Path:return (settings.projects_root.resolve()/project_id).resolve()
@router.post("/projects/{project_id}",status_code=201)
def create_backup(project_id:str,db:Session=Depends(get_db)):
    project=db.get(Project,project_id)
    if not project:raise HTTPException(404,"Project not found")
    source=root(project_id);source.mkdir(parents=True,exist_ok=True);backup_dir=settings.projects_root.resolve()/"_backups";backup_dir.mkdir(parents=True,exist_ok=True);stamp=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S");target=backup_dir/f"{project_id}-{stamp}.zip"
    with zipfile.ZipFile(target,"w",zipfile.ZIP_DEFLATED) as archive:
        for path in source.rglob("*"):
            if path.is_file():archive.write(path,path.relative_to(source))
        manifest={"project_id":project.id,"name":project.name,"created_at":stamp,"assets":[{"id":a.id,"type":a.asset_type,"path":a.relative_path,"provider":a.provider,"provenance":json.loads(a.provenance)} for a in db.scalars(select(Asset).where(Asset.project_id==project_id))]};archive.writestr("storyforge-backup.json",json.dumps(manifest,indent=2))
    return {"backup":target.name,"size_bytes":target.stat().st_size}
@router.get("/projects/{project_id}/provenance")
def provenance(project_id:str,db:Session=Depends(get_db)):
    project=db.get(Project,project_id)
    if not project:raise HTTPException(404,"Project not found")
    assets=list(db.scalars(select(Asset).where(Asset.project_id==project_id).order_by(Asset.created_at)))
    return {"project":{"id":project.id,"name":project.name},"generated_at":datetime.now(timezone.utc),"youtube_reminder":"Review applicable synthetic-content disclosure requirements before publishing realistic synthetic media.","assets":[{"id":a.id,"type":a.asset_type,"relative_path":a.relative_path,"provider":a.provider,"approved":a.approved,"stale":a.stale,"provenance":json.loads(a.provenance)} for a in assets]}
