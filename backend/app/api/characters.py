from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.database.connection import get_db
from app.database.models import Character, Project
from app.schemas.character import CharacterCreate, CharacterRead
from app.production.backups import retain_before_delete
router=APIRouter(tags=["characters"])

@router.get("/projects/{project_id}/characters",response_model=list[CharacterRead])
def list_characters(project_id:str,db:Session=Depends(get_db)):
    if not db.get(Project,project_id): raise HTTPException(404,"Project not found")
    return list(db.scalars(select(Character).where(Character.project_id==project_id).order_by(Character.name)))

@router.post("/projects/{project_id}/characters",response_model=CharacterRead,status_code=201)
def create_character(project_id:str,payload:CharacterCreate,db:Session=Depends(get_db)):
    if not db.get(Project,project_id): raise HTTPException(404,"Project not found")
    item=Character(project_id=project_id,**payload.model_dump());db.add(item);db.commit();db.refresh(item);return item

@router.delete("/characters/{character_id}",status_code=204)
def delete_character(character_id:str,db:Session=Depends(get_db)):
    item=db.get(Character,character_id)
    if not item: raise HTTPException(404,"Character not found")
    with retain_before_delete(db, item.project, "character deleted", item.name):
        db.delete(item)
    return Response(status_code=204)
