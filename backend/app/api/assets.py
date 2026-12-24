import mimetypes
from pathlib import Path
from fastapi import APIRouter,Depends,HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from app.core.config import settings
from app.database.connection import get_db
from app.database.models import Asset,Project
from app.production.metadata import parse_provenance
router=APIRouter(prefix="/assets",tags=["project assets"])
def asset_view(asset:Asset)->dict:
    return {"id":asset.id,"project_id":asset.project_id,"shot_id":asset.shot_id,"asset_type":asset.asset_type,"relative_path":asset.relative_path,"provider":asset.provider,"approved":asset.approved,"stale":asset.stale,"created_at":asset.created_at,"provenance":parse_provenance(asset.provenance),"content_url":f"/api/v1/assets/{asset.id}/content"}
@router.get("/projects/{project_id}")
def project_assets(project_id:str,asset_type:str|None=None,db:Session=Depends(get_db)):
    if not db.get(Project,project_id):raise HTTPException(404,"Project not found")
    query=select(Asset).where(Asset.project_id==project_id)
    if asset_type:
        requested=asset_type.split(",");query=query.where(Asset.asset_type.in_(requested))
    return [asset_view(a) for a in db.scalars(query.order_by(Asset.created_at.desc()))]
@router.get("/{asset_id}/content")
def content(asset_id:str,db:Session=Depends(get_db)):
    asset=db.get(Asset,asset_id)
    if not asset:raise HTTPException(404,"Asset not found")
    root=(settings.projects_root.resolve()/asset.project_id).resolve();path=(root/asset.relative_path).resolve()
    if root not in path.parents or not path.is_file():raise HTTPException(404,"Asset file is missing")
    media_type=mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return FileResponse(path,media_type=media_type,filename=None)
@router.post("/{asset_id}/approve")
def approve(asset_id:str,db:Session=Depends(get_db)):
    return asset_view(approve_current_asset(db, asset_id))


def approve_current_asset(db: Session, asset_id: str, asset_type: str | None = None):
    asset=db.get(Asset,asset_id)
    if not asset or (asset_type is not None and asset.asset_type != asset_type):
        raise HTTPException(404, "Asset not found")
    approved = db.execute(update(Asset).where(Asset.id == asset_id, Asset.stale.is_(False))
                          .values(approved=True)).rowcount
    if not approved:
        raise HTTPException(409, "This asset is stale. Generate or register a current asset before approving it.")
    db.commit()
    db.refresh(asset)
    return asset
