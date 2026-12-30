from fastapi import APIRouter,Depends,HTTPException,Response
from sqlalchemy import delete,select,update
from sqlalchemy.orm import Session
from app.database.connection import get_db
from app.database.models import Asset,Chapter,Project,Scene,Shot,Story,TimelineItem
from app.production.metadata import parse_provenance, validate_provenance
from app.production.backups import is_scene_media, project_root, require_idle, retain_before_delete
from app.schemas.production import SceneCreate,SceneRead,SceneUpdate,ShotCreate,ShotRead,ShotUpdate
from pydantic import BaseModel,Field,field_validator
router=APIRouter(tags=["production planning"])
class AssetInput(BaseModel):
    asset_type:str=Field(pattern="^(image|video|audio|subtitle|render|reference)$");relative_path:str=Field(min_length=1,max_length=500);provider:str=Field(default="user",max_length=100);provenance:str="{}"

    @field_validator("provenance")
    @classmethod
    def check_provenance(cls, value):
        validate_provenance(value)
        return value

def scene_or_404(db:Session,id:str):
    item=db.get(Scene,id)
    if not item:raise HTTPException(404,"Scene not found")
    return item
def shot_or_404(db:Session,id:str):
    item=db.get(Shot,id)
    if not item:raise HTTPException(404,"Shot not found")
    return item
def stale_shot_assets(db:Session,shot_ids:list[str]):
    if shot_ids:db.execute(update(Asset).where(Asset.shot_id.in_(shot_ids)).values(stale=True,approved=False))

@router.get("/projects/{project_id}/scenes",response_model=list[SceneRead])
def scenes(project_id:str,db:Session=Depends(get_db)):
    if not db.get(Project,project_id):raise HTTPException(404,"Project not found")
    return list(db.scalars(select(Scene).where(Scene.project_id==project_id).order_by(Scene.position)))
@router.post("/projects/{project_id}/scenes",response_model=SceneRead,status_code=201)
def create_scene(project_id:str,payload:SceneCreate,db:Session=Depends(get_db)):
    if not db.get(Project,project_id):raise HTTPException(404,"Project not found")
    if payload.chapter_id is not None and not db.scalar(select(Chapter.id).join(Story).where(
        Chapter.id == payload.chapter_id, Story.project_id == project_id,
    )):
        raise HTTPException(404, "Chapter not found in this project")
    item=Scene(project_id=project_id,**payload.model_dump());db.add(item);db.commit();db.refresh(item);return item
@router.patch("/scenes/{scene_id}",response_model=SceneRead)
def update_scene(scene_id:str,payload:SceneUpdate,db:Session=Depends(get_db)):
    item=scene_or_404(db,scene_id);changed={key for key,value in payload.model_dump(exclude_unset=True).items() if getattr(item,key)!=value}
    for k,v in payload.model_dump(exclude_unset=True).items():setattr(item,k,v)
    if changed-{"approved","status","position"}:
        item.version+=1;item.approved=False;stale_shot_assets(db,[x.id for x in item.shots])
    if changed & {"narration", "dialogue", "estimated_duration_seconds"}:
        media = db.scalars(select(Asset).where(Asset.project_id == item.project_id,
                                             Asset.asset_type.in_(["audio", "subtitle"])))
        for asset in media:
            scene_ref = parse_provenance(asset.provenance).get("scene_id")
            if scene_ref == item.id or (asset.asset_type == "subtitle" and not scene_ref
                                        and asset.relative_path.rsplit("/", 1)[-1].rsplit(".", 1)[0] == item.id):
                asset.stale = True
                asset.approved = False
    db.commit();db.refresh(item);return item
@router.delete("/scenes/{scene_id}",status_code=204)
def delete_scene(scene_id:str,db:Session=Depends(get_db)):
    item = scene_or_404(db, scene_id)
    require_idle(db, item.project_id)
    assets = list(db.scalars(select(Asset).where(Asset.project_id == item.project_id)))
    shots = {shot.id for shot in item.shots}
    removed = [asset for asset in assets if asset.shot_id in shots or
               is_scene_media(asset.asset_type, asset.relative_path, asset.provenance, item.id)]
    removed_ids = {asset.id for asset in removed}
    root = project_root(item.project_id)
    shared = {(root / asset.relative_path).resolve() for asset in assets if asset.id not in removed_ids}
    paths = {(root / asset.relative_path).resolve() for asset in removed} - shared
    with retain_before_delete(db, item.project, "scene deleted", item.title, move_files=sorted(paths), item_id=item.id):
        if removed_ids:
            db.execute(delete(TimelineItem).where(TimelineItem.asset_id.in_(removed_ids)))
        for asset in removed:
            if asset.shot_id not in shots:
                db.delete(asset)
        db.delete(item)
    return Response(status_code=204)
@router.post("/scenes/{scene_id}/shots",response_model=ShotRead,status_code=201)
def create_shot(scene_id:str,payload:ShotCreate,db:Session=Depends(get_db)):
    scene_or_404(db,scene_id);item=Shot(scene_id=scene_id,**payload.model_dump());db.add(item);db.commit();db.refresh(item);return item
@router.get("/scenes/{scene_id}/shots",response_model=list[ShotRead])
def shots(scene_id:str,db:Session=Depends(get_db)):
    scene_or_404(db,scene_id);return list(db.scalars(select(Shot).where(Shot.scene_id==scene_id).order_by(Shot.position)))
@router.patch("/shots/{shot_id}",response_model=ShotRead)
def update_shot(shot_id:str,payload:ShotUpdate,db:Session=Depends(get_db)):
    item=shot_or_404(db,shot_id);changed={key for key,value in payload.model_dump(exclude_unset=True).items() if getattr(item,key)!=value}
    for k,v in payload.model_dump(exclude_unset=True).items():setattr(item,k,v)
    if changed-{"approved","position"}:item.version+=1;item.approved=False;stale_shot_assets(db,[item.id])
    db.commit();db.refresh(item);return item
@router.post("/shots/{shot_id}/assets",status_code=201)
def register_asset(shot_id:str,payload:AssetInput,db:Session=Depends(get_db)):
    shot=shot_or_404(db,shot_id)
    if payload.relative_path.startswith(("/","\\")) or ".." in payload.relative_path.replace("\\","/").split("/"):raise HTTPException(400,"Asset path must be project-relative")
    scene=scene_or_404(db,shot.scene_id);item=Asset(project_id=scene.project_id,shot_id=shot.id,**payload.model_dump());db.add(item);db.commit();db.refresh(item);return {"id":item.id,"stale":item.stale,"approved":item.approved}
@router.get("/projects/{project_id}/manifest")
def manifest(project_id:str,db:Session=Depends(get_db)):
    if not db.get(Project,project_id):raise HTTPException(404,"Project not found")
    scenes=list(db.scalars(select(Scene).where(Scene.project_id==project_id).order_by(Scene.position)))
    return {"project_id":project_id,"scene_count":len(scenes),"shot_count":sum(len(s.shots) for s in scenes),"estimated_duration_seconds":sum(s.estimated_duration_seconds for s in scenes),"scenes":[{"id":s.id,"position":s.position,"title":s.title,"version":s.version,"approved":s.approved,"shots":[{"id":x.id,"position":x.position,"version":x.version,"approved":x.approved,"stale_assets":sum(1 for a in x.assets if a.stale)} for x in s.shots]} for s in scenes]}
