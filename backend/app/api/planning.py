import json
from fastapi import APIRouter,Depends,HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.database.connection import get_db
from app.database.models import Job,Project,Scene,Story
from app.inference.providers.ollama import OllamaProvider
router=APIRouter(prefix="/planning",tags=["production planning"])
class BreakdownRequest(BaseModel):project_id:str;story_id:str
@router.post("/breakdown",status_code=202)
async def breakdown(payload:BreakdownRequest,db:Session=Depends(get_db)):
    project=db.get(Project,payload.project_id);story=db.get(Story,payload.story_id)
    if not project or not story or story.project_id!=project.id:raise HTTPException(404,"Project or story not found")
    if not story.approved:raise HTTPException(409,"Approve the story before creating a production plan")
    if db.scalar(select(Scene.id).where(Scene.project_id==project.id).limit(1)):raise HTTPException(409,"Project already has a production plan")
    status=await OllamaProvider().status()
    if not status.available:raise HTTPException(503,"Ollama is unavailable")
    job=Job(project_id=project.id,job_type="planning.breakdown",message="Queued for worker",payload=json.dumps(payload.model_dump()));db.add(job);db.commit();db.refresh(job);return {"job_id":job.id,"status":job.status}
