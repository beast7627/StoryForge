from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import or_, select
from sqlalchemy.orm import Session
from app.database.connection import get_db
from app.database.models import MemoryFact, Project
from app.schemas.memory import MemoryFactCreate, MemoryFactRead, MemoryFactUpdate
from app.production.backups import retain_before_delete
router=APIRouter(tags=["memory"])

@router.get("/projects/{project_id}/memory",response_model=list[MemoryFactRead])
def search_memory(project_id:str,q:str="",db:Session=Depends(get_db)):
    if not db.get(Project,project_id): raise HTTPException(404,"Project not found")
    query=select(MemoryFact).where(MemoryFact.project_id==project_id)
    if q: query=query.where(or_(MemoryFact.subject.contains(q),MemoryFact.fact.contains(q)))
    return list(db.scalars(query.order_by(MemoryFact.locked.desc(),MemoryFact.updated_at.desc())))

@router.post("/projects/{project_id}/memory",response_model=MemoryFactRead,status_code=201)
def add_memory(project_id:str,payload:MemoryFactCreate,db:Session=Depends(get_db)):
    if not db.get(Project,project_id): raise HTTPException(404,"Project not found")
    item=MemoryFact(project_id=project_id,**payload.model_dump());db.add(item);db.commit();db.refresh(item);return item

@router.patch("/memory/{fact_id}",response_model=MemoryFactRead)
def update_memory(fact_id:str,payload:MemoryFactUpdate,db:Session=Depends(get_db)):
    item=db.get(MemoryFact,fact_id)
    if not item: raise HTTPException(404,"Memory fact not found")
    for key,value in payload.model_dump(exclude_unset=True).items(): setattr(item,key,value)
    db.commit();db.refresh(item);return item

@router.delete("/memory/{fact_id}",status_code=204)
def delete_memory(fact_id:str,db:Session=Depends(get_db)):
    item=db.get(MemoryFact,fact_id)
    if not item: raise HTTPException(404,"Memory fact not found")
    if item.locked: raise HTTPException(409,"Unlock this canon fact before deleting it")
    with retain_before_delete(db, item.project, "memory fact deleted", item.subject):
        db.delete(item)
    return Response(status_code=204)
