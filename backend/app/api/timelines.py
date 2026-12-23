import json
from fastapi import APIRouter,Depends,HTTPException
from pydantic import BaseModel,Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.database.connection import get_db
from app.database.models import Asset,Project,Scene,Timeline,TimelineItem
router=APIRouter(prefix="/timelines",tags=["editing timelines"])
class TimelineCreate(BaseModel):project_id:str;name:str=Field(min_length=1,max_length=200);kind:str=Field(default="movie",pattern="^(scene|chapter|movie)$")
class ItemCreate(BaseModel):asset_id:str;position:int=Field(ge=1);track:str=Field(pattern="^(video|audio|subtitle)$");start_seconds:float=Field(default=0,ge=0);duration_seconds:float=Field(default=0,ge=0);transition:str=Field(default="cut",max_length=50)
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
    item=TimelineItem(timeline_id=timeline.id,**payload.model_dump());db.add(item);db.commit();db.refresh(timeline);return output(timeline)
@router.post("/{timeline_id}/auto-build")
def auto_build(timeline_id:str,db:Session=Depends(get_db)):
    timeline=db.get(Timeline,timeline_id)
    if not timeline:raise HTTPException(404,"Timeline not found")
    if timeline.items:raise HTTPException(409,"Timeline already contains items")
    scenes=list(db.scalars(select(Scene).where(Scene.project_id==timeline.project_id).order_by(Scene.position)));position=1;cursor=0.0;scene_starts={}
    for scene in scenes:
        scene_starts[scene.id]=cursor
        for shot in scene.shots:
            asset=next((a for a in shot.assets if a.approved and not a.stale and a.asset_type in {"video","image"}),None)
            if asset:db.add(TimelineItem(timeline_id=timeline.id,asset_id=asset.id,position=position,track="video",start_seconds=cursor,duration_seconds=shot.duration_seconds,transition="cut"));cursor+=shot.duration_seconds;position+=1
    audio_assets=list(db.scalars(select(Asset).where(Asset.project_id==timeline.project_id,Asset.asset_type=="audio",Asset.approved.is_(True),Asset.stale.is_(False)).order_by(Asset.created_at)))
    for asset in audio_assets:
        try:provenance=json.loads(asset.provenance or "{}")
        except json.JSONDecodeError:provenance={}
        scene_id=provenance.get("scene_id");scene=next((x for x in scenes if x.id==scene_id),None)
        db.add(TimelineItem(timeline_id=timeline.id,asset_id=asset.id,position=position,track="audio",start_seconds=scene_starts.get(scene_id,0),duration_seconds=scene.estimated_duration_seconds if scene else 0,transition="cut"));position+=1
    db.commit();db.refresh(timeline);return output(timeline)
