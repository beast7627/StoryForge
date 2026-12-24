from pathlib import PurePosixPath
from fastapi import APIRouter,Depends,HTTPException
from pydantic import BaseModel,Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.config import settings
from app.database.connection import get_db
from app.database.models import Asset,Project,Scene,Timeline,TimelineItem
from app.production.metadata import parse_provenance
router=APIRouter(prefix="/timelines",tags=["editing timelines"])
class TimelineCreate(BaseModel):project_id:str;name:str=Field(min_length=1,max_length=200);kind:str=Field(default="movie",pattern="^(scene|chapter|movie)$")
class AutoBuildRequest(BaseModel):
    replace_existing: bool = False

class ItemCreate(BaseModel):asset_id:str;position:int=Field(ge=1);track:str=Field(pattern="^(video|audio|subtitle)$");start_seconds:float=Field(default=0,ge=0,allow_inf_nan=False);duration_seconds:float=Field(default=0,ge=0,allow_inf_nan=False);transition:str=Field(default="cut",pattern="^(cut|fade)$")
def output(t:Timeline):return {"id":t.id,"project_id":t.project_id,"name":t.name,"kind":t.kind,"resolution":t.resolution,"frame_rate":t.frame_rate,"items":[{"id":x.id,"asset_id":x.asset_id,"position":x.position,"track":x.track,"start_seconds":x.start_seconds,"duration_seconds":x.duration_seconds,"transition":x.transition} for x in t.items]}
@router.post("",status_code=201)
def create(payload:TimelineCreate,db:Session=Depends(get_db)):
    project=db.get(Project,payload.project_id)
    if not project:raise HTTPException(404,"Project not found")
    item=Timeline(**payload.model_dump(),resolution=project.resolution,frame_rate=project.frame_rate);db.add(item);db.commit();db.refresh(item);return output(item)
@router.get("/projects/{project_id}")
def list_timelines(project_id:str,db:Session=Depends(get_db)):return [output(x) for x in db.scalars(select(Timeline).where(Timeline.project_id==project_id).order_by(Timeline.updated_at.desc()))]
@router.post("/{timeline_id}/items",status_code=201)
def add_item(timeline_id:str,payload:ItemCreate,db:Session=Depends(get_db)):
    timeline=db.get(Timeline,timeline_id);asset=db.get(Asset,payload.asset_id)
    if not timeline or not asset or asset.project_id!=timeline.project_id:raise HTTPException(404,"Timeline or project asset not found")
    types = {"video": {"video", "image"}, "audio": {"audio"}, "subtitle": {"subtitle"}}
    if asset.asset_type not in types[payload.track]:
        raise HTTPException(422, "Asset type does not match the track")
    if asset.stale:
        raise HTTPException(409, "Choose a current asset for this timeline")
    fields = payload.model_dump()
    if payload.track == "video" and "start_seconds" not in payload.model_fields_set:
        fields["start_seconds"] = max(
            (item.start_seconds + (item.duration_seconds or 5) for item in timeline.items if item.track == "video"),
            default=0,
        )
    item=TimelineItem(timeline_id=timeline.id,**fields);db.add(item);db.commit();db.refresh(timeline);return output(timeline)
@router.post("/{timeline_id}/auto-build")
def auto_build(timeline_id:str,payload:AutoBuildRequest | None = None,db:Session=Depends(get_db)):
    timeline=db.get(Timeline,timeline_id)
    if not timeline:raise HTTPException(404,"Timeline not found")
    if timeline.items and not (payload and payload.replace_existing):
        raise HTTPException(409, "This timeline already contains items. Confirm replacement to rebuild it.")
    root = (settings.projects_root.resolve() / timeline.project_id).resolve()

    def available(asset):
        path = (root / asset.relative_path).resolve()
        return asset.approved and not asset.stale and root in path.parents and path.is_file()

    scenes=list(db.scalars(select(Scene).where(Scene.project_id==timeline.project_id).order_by(Scene.position, Scene.id)));position=1;cursor=0.0;scene_starts={}
    planned = []
    missing = []
    for scene in scenes:
        scene_starts[scene.id]=cursor
        if not scene.shots:
            missing.append(f"scene {scene.position} has no shots")
        for shot in sorted(scene.shots, key=lambda item: (item.position, item.id)):
            candidates = sorted(shot.assets, key=lambda asset: (asset.created_at, asset.id), reverse=True)
            asset = next((asset for asset in candidates if asset.asset_type in {"video", "image"}
                          and available(asset)), None)
            if asset:
                planned.append(TimelineItem(timeline_id=timeline.id,asset_id=asset.id,position=position,track="video",start_seconds=cursor,duration_seconds=shot.duration_seconds,transition="cut"))
            else:
                missing.append(f"scene {scene.position}, shot {shot.position}")
            cursor += shot.duration_seconds
            position += 1
    if missing:
        raise HTTPException(409, "Auto-build needs a current approved visual file for every shot. Missing: "
                            + "; ".join(missing[:10]) + (f"; and {len(missing)-10} more" if len(missing) > 10 else ""))
    if not planned:
        if timeline.items:
            raise HTTPException(409, "Add scenes and shots before replacing the timeline.")
        return output(timeline)
    media_assets=db.scalars(select(Asset).where(Asset.project_id==timeline.project_id,Asset.asset_type.in_(["audio","subtitle"]),Asset.approved.is_(True),Asset.stale.is_(False)).order_by(Asset.created_at.desc(), Asset.id.desc()))
    seen = set()
    for asset in media_assets:
        if not available(asset):
            continue
        provenance = parse_provenance(asset.provenance)
        scene_id=provenance.get("scene_id")
        if asset.asset_type == "subtitle":
            scene_id = scene_id or PurePosixPath(asset.relative_path).stem
            if scene_id not in scene_starts or not timeline.project.subtitles_enabled:
                continue
        scene=next((x for x in scenes if x.id==scene_id),None)
        key = (scene_id, asset.asset_type, provenance.get("track_type"), provenance.get("speaker"))
        if scene_id and key in seen:
            continue
        seen.add(key)
        if scene_id and not scene:
            continue
        planned.append(TimelineItem(timeline_id=timeline.id,asset_id=asset.id,position=position,track=asset.asset_type,start_seconds=scene_starts.get(scene_id,0),duration_seconds=scene.estimated_duration_seconds if scene else 0,transition="cut"));position+=1
    for item in timeline.items:
        db.delete(item)
    db.add_all(planned)
    db.commit();db.refresh(timeline);return output(timeline)
