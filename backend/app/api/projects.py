import json
import shutil
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.database.connection import get_db
from app.database.models import Asset, AuditEvent, Chapter, Character, MemoryFact, Project, ProjectStatus, Scene, Shot, Story, Timeline, TimelineItem
from app.schemas.project import ProjectCreate, ProjectRead, ProjectUpdate
from app.production.metadata import parse_provenance
from app.production.backups import project_root, purge_project_storage, require_idle, retain_before_delete
from app.database.models import ProjectCreativeBrief
from app.api.trainer import Brief, build_prompt, version_or_404

router = APIRouter(prefix="/projects", tags=["projects"])


def _project_dir(project_id: str) -> Path:
    root = settings.projects_root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    path = (root / project_id).resolve()
    if root not in path.parents:
        raise HTTPException(status_code=400, detail="Invalid project path")
    return path


def _record(db: Session, action: str, project: Project) -> None:
    db.add(AuditEvent(action=action, entity_type="project", entity_id=project.id, detail=project.name))


@router.get("", response_model=list[ProjectRead])
def list_projects(db: Session = Depends(get_db)) -> list[Project]:
    return list(db.scalars(select(Project).order_by(Project.updated_at.desc())))


@router.post("", response_model=ProjectRead, status_code=status.HTTP_201_CREATED)
def create_project(payload: ProjectCreate, db: Session = Depends(get_db)) -> Project:
    values=payload.model_dump()
    version_id = values.pop("profile_version_id")
    prompt = values.pop("production_prompt")
    if prompt and not version_id:
        raise HTTPException(422, "Choose a video profile for the production prompt")
    version = version_or_404(db, version_id) if version_id else None
    presets={"landscape":("16:9","1920x1080"),"portrait":("9:16","1080x1920"),"square":("1:1","1080x1080")}
    values["aspect_ratio"],values["resolution"]=presets[values["orientation"]]
    values["target_duration_minutes"]=max(1,(values["target_duration_seconds"]+59)//60)
    project = Project(**values)
    db.add(project)
    db.flush()
    if version:
        brief = Brief(topic=project.description.strip() or project.story_title, audience=project.target_audience,
                      format=project.video_format, orientation=project.orientation,
                      duration_seconds=project.target_duration_seconds)
        db.add(ProjectCreativeBrief(project_id=project.id, version_id=version.id,
                                    prompt=prompt.strip() if prompt and prompt.strip() else build_prompt(version, brief)))
        db.add(Story(project_id=project.id, title=project.story_title, premise=project.description))
    directory = _project_dir(project.id)
    for child in ("story", "characters", "locations", "chapters", "scenes", "shots", "images", "videos", "audio", "subtitles", "renders", "manifests", "exports"):
        (directory / child).mkdir(parents=True, exist_ok=True)
    _record(db, "project.created", project)
    db.commit()
    db.refresh(project)
    return project


@router.get("/{project_id}", response_model=ProjectRead)
def get_project(project_id: str, db: Session = Depends(get_db)) -> Project:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@router.patch("/{project_id}", response_model=ProjectRead)
def update_project(project_id: str, payload: ProjectUpdate, db: Session = Depends(get_db)) -> Project:
    project = get_project(project_id, db)
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(project, key, value)
    _record(db, "project.updated", project)
    db.commit()
    db.refresh(project)
    return project


@router.post("/{project_id}/duplicate", response_model=ProjectRead, status_code=201)
def duplicate_project(project_id: str, db: Session = Depends(get_db)) -> Project:
    original = get_project(project_id, db)
    fields = {column.name: getattr(original, column.name) for column in Project.__table__.columns if column.name not in {"id", "name", "created_at", "updated_at", "status"}}
    suffix = " Copy"
    copy = Project(**fields, name=original.name[:160 - len(suffix)].rstrip() + suffix, status=ProjectStatus.DRAFT)
    db.add(copy)
    db.flush()
    brief = db.get(ProjectCreativeBrief, original.id)
    if brief:
        db.add(ProjectCreativeBrief(project_id=copy.id, version_id=brief.version_id, prompt=brief.prompt))
    source, target = _project_dir(original.id), _project_dir(copy.id)
    if source.exists():
        shutil.copytree(source, target)
    story_map={};chapter_map={};scene_map={};shot_map={};asset_map={};timeline_map={};cloned_assets=[]
    for original_story in db.scalars(select(Story).where(Story.project_id==original.id).order_by(Story.created_at)):
        cloned=Story(project_id=copy.id,title=original_story.title,premise=original_story.premise,outline=original_story.outline,content=original_story.content,approved=False);db.add(cloned);db.flush();story_map[original_story.id]=cloned.id
        for chapter in original_story.chapters:
            item=Chapter(story_id=cloned.id,position=chapter.position,title=chapter.title,summary=chapter.summary,content=chapter.content,approved=False);db.add(item);db.flush();chapter_map[chapter.id]=item.id
    for character in db.scalars(select(Character).where(Character.project_id==original.id)):
        fields={column.name:getattr(character,column.name) for column in Character.__table__.columns if column.name not in {"id","project_id","created_at","updated_at"}};db.add(Character(project_id=copy.id,**fields))
    for fact in db.scalars(select(MemoryFact).where(MemoryFact.project_id==original.id)):
        db.add(MemoryFact(project_id=copy.id,category=fact.category,subject=fact.subject,fact=fact.fact,source=fact.source,locked=fact.locked))
    for scene in db.scalars(select(Scene).where(Scene.project_id==original.id).order_by(Scene.position)):
        fields={column.name:getattr(scene,column.name) for column in Scene.__table__.columns if column.name not in {"id","project_id","chapter_id","created_at","updated_at"}};fields["approved"]=False
        cloned=Scene(project_id=copy.id,chapter_id=chapter_map.get(scene.chapter_id),**fields);db.add(cloned);db.flush();scene_map[scene.id]=cloned.id
        for shot in scene.shots:
            shot_fields={column.name:getattr(shot,column.name) for column in Shot.__table__.columns if column.name not in {"id","scene_id","created_at","updated_at"}};shot_fields["approved"]=False
            cloned_shot=Shot(scene_id=cloned.id,**shot_fields);db.add(cloned_shot);db.flush();shot_map[shot.id]=cloned_shot.id
    for asset in db.scalars(select(Asset).where(Asset.project_id==original.id).order_by(Asset.created_at)):
        cloned=Asset(project_id=copy.id,shot_id=shot_map.get(asset.shot_id),asset_type=asset.asset_type,relative_path=asset.relative_path,provider=asset.provider,provenance=asset.provenance,stale=asset.stale,approved=False);db.add(cloned);db.flush();asset_map[asset.id]=cloned.id;cloned_assets.append(cloned)
    for timeline in db.scalars(select(Timeline).where(Timeline.project_id==original.id).order_by(Timeline.created_at)):
        cloned=Timeline(project_id=copy.id,name=timeline.name,kind=timeline.kind,resolution=timeline.resolution,frame_rate=timeline.frame_rate);db.add(cloned);db.flush();timeline_map[timeline.id]=cloned.id
        for item in timeline.items:
            if item.asset_id in asset_map:db.add(TimelineItem(timeline_id=cloned.id,asset_id=asset_map[item.asset_id],position=item.position,track=item.track,start_seconds=item.start_seconds,duration_seconds=item.duration_seconds,transition=item.transition))
    for asset in cloned_assets:
        metadata = parse_provenance(asset.provenance)
        for field, mapping in (("scene_id", scene_map), ("story_id", story_map), ("timeline_id", timeline_map)):
            value = metadata.get(field)
            if isinstance(value, str) and value in mapping:
                metadata[field] = mapping[value]
        asset.provenance = json.dumps(metadata)
    _record(db, "project.duplicated", copy)
    db.commit()
    db.refresh(copy)
    return copy


@router.delete("/{project_id}", status_code=204)
def delete_project(project_id: str, db: Session = Depends(get_db)) -> Response:
    project = get_project(project_id, db)
    require_idle(db, project_id)
    with retain_before_delete(db, project, "project deleted", project.name, move_project=True):
        _record(db, "project.deleted", project)
        db.delete(project)
    return Response(status_code=204)


@router.post("/{project_id}/purge")
def purge_project(project_id: str, confirm: bool = False, db: Session = Depends(get_db)):
    if not confirm:
        raise HTTPException(409, "Confirm permanent deletion of the project and its backups.")
    return purge_project_storage(db, project_id, project_root(project_id), live=True)

