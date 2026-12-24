from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.database.connection import get_db
from app.database.models import AuditEvent, Chapter, MemoryFact, Project, Story
from app.inference.prompt_manager import story_prompt
from app.inference.providers.ollama import OllamaProvider
from app.schemas.story import ChapterCreate, ChapterRead, GenerationRequest, StoryCreate, StoryRead, StoryUpdate

router = APIRouter(tags=["stories"])

def require_project(db: Session, project_id: str) -> Project:
    project = db.get(Project, project_id)
    if not project: raise HTTPException(404, "Project not found")
    return project

def require_story(db: Session, story_id: str) -> Story:
    story = db.get(Story, story_id)
    if not story: raise HTTPException(404, "Story not found")
    return story

@router.get("/projects/{project_id}/stories", response_model=list[StoryRead])
def list_stories(project_id: str, db: Session = Depends(get_db)):
    require_project(db, project_id)
    return list(db.scalars(select(Story).where(Story.project_id == project_id).order_by(Story.updated_at.desc())))

@router.post("/projects/{project_id}/stories", response_model=StoryRead, status_code=201)
def create_story(project_id: str, payload: StoryCreate, db: Session = Depends(get_db)):
    require_project(db, project_id); story = Story(project_id=project_id, **payload.model_dump()); db.add(story); db.flush()
    db.add(AuditEvent(action="story.created", entity_type="story", entity_id=story.id, detail=story.title)); db.commit(); db.refresh(story); return story

@router.get("/stories/{story_id}", response_model=StoryRead)
def get_story(story_id: str, db: Session = Depends(get_db)): return require_story(db, story_id)

@router.patch("/stories/{story_id}", response_model=StoryRead)
def update_story(story_id: str, payload: StoryUpdate, db: Session = Depends(get_db)):
    story=require_story(db, story_id)
    changes = payload.model_dump(exclude_unset=True)
    if any(key in changes and changes[key] != getattr(story, key)
           for key in ("title", "premise", "outline", "content")):
        changes["approved"] = False
        db.add(AuditEvent(action="story.script_changed", entity_type="story", entity_id=story.id))
    for key, value in changes.items():
        setattr(story, key, value)
    db.add(AuditEvent(action="story.updated", entity_type="story", entity_id=story.id, detail=story.title)); db.commit(); db.refresh(story); return story

@router.get("/stories/{story_id}/chapters", response_model=list[ChapterRead])
def chapters(story_id: str, db: Session = Depends(get_db)):
    require_story(db,story_id); return list(db.scalars(select(Chapter).where(Chapter.story_id==story_id).order_by(Chapter.position)))

@router.post("/stories/{story_id}/chapters", response_model=ChapterRead, status_code=201)
def create_chapter(story_id: str, payload: ChapterCreate, db: Session = Depends(get_db)):
    require_story(db,story_id); chapter=Chapter(story_id=story_id,**payload.model_dump()); db.add(chapter); db.commit(); db.refresh(chapter); return chapter

@router.post("/stories/{story_id}/generate")
async def generate(story_id: str, payload: GenerationRequest, db: Session = Depends(get_db)):
    story=require_story(db,story_id); project=require_project(db,story.project_id); provider=OllamaProvider(); status=await provider.status()
    if not status.available: raise HTTPException(503, "Ollama is unavailable. Install/start Ollama and configure STORYFORGE_OLLAMA_MODEL.")
    canon=list(db.scalars(select(MemoryFact.fact).where(MemoryFact.project_id==project.id)))
    try: result=await provider.generate(story_prompt(project,story,payload.operation,payload.instruction,canon))
    except (RuntimeError, httpx.HTTPError) as exc: raise HTTPException(503,str(exc)) from exc
    return {"operation":payload.operation,"result":result,"provider":"ollama"}

import httpx
