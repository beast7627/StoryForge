import json
from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from app.database.connection import get_db
from app.database.models import Feedback, ModelVersion, Project, TrainingDataset

router=APIRouter(prefix="/improvement",tags=["improvement"])

class FeedbackInput(BaseModel):
    project_id:str
    source_text:str=Field(min_length=1,max_length=200000)
    corrected_text:str=Field(min_length=1,max_length=200000)
    notes:str=Field(default="",max_length=20000)
    approved_for_training:bool=False

class DatasetInput(BaseModel): name:str=Field(min_length=1,max_length=160)
class VersionInput(BaseModel):
    name:str=Field(min_length=1,max_length=160);provider:str=Field(min_length=1,max_length=80);base_model:str=Field(min_length=1,max_length=300);artifact_path:str="";evaluation_score:float|None=None

@router.post("/feedback",status_code=201)
def add_feedback(payload:FeedbackInput,db:Session=Depends(get_db)):
    if not db.get(Project,payload.project_id):raise HTTPException(404,"Project not found")
    item=Feedback(**payload.model_dump());db.add(item);db.commit();db.refresh(item);return {"id":item.id,"approved_for_training":item.approved_for_training}

@router.post("/datasets",status_code=201)
def build_dataset(payload:DatasetInput,db:Session=Depends(get_db)):
    approved=list(db.scalars(select(Feedback).where(Feedback.approved_for_training.is_(True))))
    if not approved:raise HTTPException(409,"No human-approved feedback examples are available")
    examples=[{"feedback_id":x.id,"input":x.source_text,"output":x.corrected_text,"provenance":"human-approved-feedback"} for x in approved]
    item=TrainingDataset(name=payload.name,example_count=len(examples),manifest=json.dumps(examples),validated=all(x["input"]!=x["output"] for x in examples));db.add(item);db.commit();db.refresh(item)
    return {"id":item.id,"name":item.name,"example_count":item.example_count,"validated":item.validated}

@router.get("/versions")
def versions(db:Session=Depends(get_db)):
    return [{"id":v.id,"name":v.name,"provider":v.provider,"base_model":v.base_model,"evaluation_score":v.evaluation_score,"promoted":v.promoted} for v in db.scalars(select(ModelVersion).order_by(ModelVersion.created_at.desc()))]

@router.post("/versions",status_code=201)
def create_version(payload:VersionInput,db:Session=Depends(get_db)):
    item=ModelVersion(**payload.model_dump());db.add(item);db.commit();db.refresh(item);return {"id":item.id,"promoted":item.promoted}

@router.post("/versions/{version_id}/promote")
def promote(version_id:str,db:Session=Depends(get_db)):
    item=db.get(ModelVersion,version_id)
    if not item:raise HTTPException(404,"Model version not found")
    current=db.scalar(select(ModelVersion).where(ModelVersion.promoted.is_(True)))
    threshold=current.evaluation_score if current and current.evaluation_score is not None else 0.0
    if item.evaluation_score is None or item.evaluation_score<=threshold:raise HTTPException(409,"Candidate must have an evaluation score higher than the active version")
    db.execute(update(ModelVersion).values(promoted=False));item.promoted=True;db.commit();return {"id":item.id,"promoted":True}

@router.post("/versions/{version_id}/rollback")
def rollback(version_id:str,db:Session=Depends(get_db)):
    item=db.get(ModelVersion,version_id)
    if not item:raise HTTPException(404,"Model version not found")
    db.execute(update(ModelVersion).values(promoted=False));item.promoted=True;db.commit();return {"id":item.id,"promoted":True,"action":"rollback"}

@router.post("/training/start")
def start_training():
    raise HTTPException(501,"LoRA training requires PEFT/TRL, a validated dataset, and compatible hardware; no training runtime is configured")
