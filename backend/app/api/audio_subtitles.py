import json,shutil
from uuid import uuid4
from pathlib import Path
from fastapi import APIRouter,Depends,HTTPException
from pydantic import BaseModel,Field
from sqlalchemy.orm import Session
from app.core.config import settings
from app.database.connection import get_db
from app.database.models import Asset,Scene

router=APIRouter(tags=["audio and subtitles"])
class SubtitleRequest(BaseModel):
    scene_id:str;format:str=Field(default="srt",pattern="^(srt|vtt)$")

def timestamp(seconds:float,srt:bool=True)->str:
    millis=int(seconds*1000);hours,millis=divmod(millis,3600000);minutes,millis=divmod(millis,60000);secs,millis=divmod(millis,1000);return f"{hours:02}:{minutes:02}:{secs:02}{',' if srt else '.'}{millis:03}"

@router.get("/voice/provider")
def voice_provider():
    path=shutil.which("piper");return {"provider":"piper","available":bool(path),"path":path,"detail":"Detected" if path else "Piper is not installed or not on PATH"}
@router.post("/subtitles/generate",status_code=201)
def generate_subtitles(payload:SubtitleRequest,db:Session=Depends(get_db)):
    scene=db.get(Scene,payload.scene_id)
    if not scene:raise HTTPException(404,"Scene not found")
    lines=[x.strip() for x in (scene.narration+"\n"+scene.dialogue).splitlines() if x.strip()]
    if not lines:raise HTTPException(409,"Scene has no narration or dialogue")
    duration=scene.estimated_duration_seconds/len(lines);srt=payload.format=="srt";blocks=[]
    if not srt:blocks.append("WEBVTT\n")
    for i,line in enumerate(lines):
        timing=f"{timestamp(i*duration,srt)} --> {timestamp((i+1)*duration,srt)}"
        blocks.append(f"{i+1}\n{timing}\n{line}" if srt else f"{timing}\n{line}")
    relative=f"subtitles/{scene.id}-{uuid4().hex}.{payload.format}";root=(settings.projects_root.resolve()/scene.project_id).resolve();output=(root/relative).resolve()
    if root not in output.parents:raise HTTPException(400,"Unsafe output path")
    output.parent.mkdir(parents=True,exist_ok=True);output.write_text("\n\n".join(blocks)+"\n",encoding="utf-8")
    asset=Asset(project_id=scene.project_id,asset_type="subtitle",relative_path=relative,provider="storyforge",provenance=json.dumps({"scene_id":scene.id,"timing":"estimated-from-scene-duration"}),approved=False);db.add(asset);db.commit();db.refresh(asset);return {"asset_id":asset.id,"relative_path":relative,"cue_count":len(lines),"timing":"estimated"}
