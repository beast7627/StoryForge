import json
from fastapi import APIRouter,Depends,HTTPException
from pydantic import BaseModel,Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.database.connection import get_db
from app.database.models import Asset,Job,JobStatus,ProductionRun,Project,Scene,Story
router=APIRouter(prefix="/production",tags=["production orchestration"])
STAGES=["story","planning","images","video","audio","subtitles","scenes","chapters","movie","export","improvement"]
class Start(BaseModel):project_id:str;mode:str=Field(default="manual",pattern="^(manual|semi-automatic|autonomous)$")
def run_or_404(db:Session,id:str):
    item=db.get(ProductionRun,id)
    if not item:raise HTTPException(404,"Production run not found")
    return item
def view(item:ProductionRun):return {"id":item.id,"project_id":item.project_id,"mode":item.mode,"stage":item.stage,"state":item.state,"progress":item.progress,"report":json.loads(item.report)}
@router.post("/start",status_code=201)
def start(payload:Start,db:Session=Depends(get_db)):
    project=db.get(Project,payload.project_id)
    if not project:raise HTTPException(404,"Project not found")
    if not db.scalar(select(Story).where(Story.project_id==project.id,Story.approved.is_(True))):raise HTTPException(409,"Approve a story before starting production")
    item=ProductionRun(project_id=project.id,mode=payload.mode);db.add(item);db.commit();db.refresh(item);return view(item)
@router.get("/{run_id}")
def get(run_id:str,db:Session=Depends(get_db)):return view(run_or_404(db,run_id))
@router.post("/{run_id}/pause")
def pause(run_id:str,db:Session=Depends(get_db)):
    item=run_or_404(db,run_id);item.state="paused";db.commit();return view(item)
@router.post("/{run_id}/resume")
def resume(run_id:str,db:Session=Depends(get_db)):
    item=run_or_404(db,run_id);item.state="running";db.commit();return view(item)
@router.post("/{run_id}/advance")
def advance(run_id:str,db:Session=Depends(get_db)):
    item=run_or_404(db,run_id)
    if item.state!="running":raise HTTPException(409,"Resume production before advancing")
    index=STAGES.index(item.stage)
    if item.stage=="story":
        story=db.scalar(select(Story).where(Story.project_id==item.project_id,Story.approved.is_(True)).order_by(Story.updated_at.desc()))
        if not story:raise HTTPException(409,"Approve a story before planning")
        existing=db.scalar(select(Job).where(Job.project_id==item.project_id,Job.job_type=="planning.breakdown",Job.status.in_([JobStatus.QUEUED,JobStatus.RUNNING])))
        if not existing:db.add(Job(project_id=item.project_id,job_type="planning.breakdown",message="Production plan queued",payload=json.dumps({"project_id":item.project_id,"story_id":story.id})))
    elif item.stage=="planning" and not db.scalar(select(Scene.id).where(Scene.project_id==item.project_id).limit(1)):
        raise HTTPException(409,"The production plan has not created scenes yet. Check Job Center for planning status.")
    if index==len(STAGES)-1:item.state="completed";item.progress=100
    else:item.stage=STAGES[index+1];item.progress=round((index+1)/(len(STAGES)-1)*100,1)
    db.commit();return view(item)
@router.get("/projects/{project_id}/quality-report")
def quality(project_id:str,db:Session=Depends(get_db)):
    if not db.get(Project,project_id):raise HTTPException(404,"Project not found")
    scenes=list(db.scalars(select(Scene).where(Scene.project_id==project_id)));issues=[]
    if not scenes:issues.append({"severity":"error","message":"Project has no scenes"})
    for scene in scenes:
        if not scene.shots:issues.append({"severity":"error","scene_id":scene.id,"message":"Scene has no shots"})
        if not scene.approved:issues.append({"severity":"warning","scene_id":scene.id,"message":"Scene is not approved"})
        for shot in scene.shots:
            if not any(a.approved and not a.stale for a in shot.assets):issues.append({"severity":"warning","shot_id":shot.id,"message":"Shot has no current approved asset"})
    return {"project_id":project_id,"passed":not any(x["severity"]=="error" for x in issues),"scene_count":len(scenes),"issues":issues}
