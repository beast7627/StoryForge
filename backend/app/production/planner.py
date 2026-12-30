import json,re
from pydantic import BaseModel,Field,ValidationError
from sqlalchemy import select
from app.core.config import settings
from app.database.connection import SessionLocal
from app.database.models import Chapter,Job,JobStatus,Scene,Shot,Story
from app.production.scene_model import generate_scene_plan

class ShotPlan(BaseModel):
    description:str=Field(min_length=1,max_length=5000);visual_prompt:str=Field(min_length=1,max_length=10000);camera:str=Field(default="",max_length=500);duration_seconds:float=Field(gt=0,le=300)
class ScenePlan(BaseModel):
    title:str=Field(min_length=1,max_length=200);description:str=Field(min_length=1,max_length=20000);location:str=Field(default="",max_length=200);time_of_day:str=Field(default="",max_length=80);mood:str=Field(default="",max_length=120);action:str="";dialogue:str="";narration:str="";estimated_duration_seconds:int=Field(gt=0,le=7200);shots:list[ShotPlan]=Field(min_length=1,max_length=200)
class ChapterPlan(BaseModel):
    title:str=Field(min_length=1,max_length=200);summary:str=Field(default="",max_length=20000);scenes:list[ScenePlan]=Field(min_length=1,max_length=200)
class ProductionPlan(BaseModel):chapters:list[ChapterPlan]=Field(min_length=1,max_length=100)

def parse_plan(text:str)->ProductionPlan:
    cleaned=text.strip()
    if cleaned.startswith("```"):cleaned=re.sub(r"^```(?:json)?\s*|\s*```$","",cleaned,flags=re.I|re.S)
    try:return ProductionPlan.model_validate_json(cleaned)
    except (ValidationError,ValueError) as exc:raise ValueError(f"Invalid production plan: {exc}") from exc

def planning_prompt(story:Story,target_minutes:int, *, target_seconds:int | None = None, production_brief:str = "")->str:
    duration = f"{target_seconds} seconds" if target_seconds is not None else f"{target_minutes} minutes"
    return f"""Convert this approved story into a cinematic production plan for approximately {duration}.
Return ONLY valid JSON matching this structure:
{{"chapters":[{{"title":"...","summary":"...","scenes":[{{"title":"...","description":"...","location":"...","time_of_day":"...","mood":"...","action":"...","dialogue":"...","narration":"...","estimated_duration_seconds":30,"shots":[{{"description":"...","visual_prompt":"...","camera":"...","duration_seconds":5}}]}}]}}]}}
Use as many scenes and shots as narratively appropriate. Every scene needs at least one shot. Preserve story continuity.
Title: {story.title}\nPremise: {story.premise}\nOutline: {story.outline}\nStory:\n{story.content}""" + (
        "\n\nProduction brief (follow the JSON schema above):\n" + production_brief if production_brief else ""
    )


def story_planning_prompt(story: Story) -> str:
    project = story.project
    brief = project.creative_brief.prompt if project.creative_brief else ""
    settings_text = (
        f"Video format: {project.video_format}; orientation: {project.orientation}; "
        f"audience: {project.target_audience}; visual style: {project.visual_style}."
    )
    return planning_prompt(
        story, project.target_duration_minutes, target_seconds=project.target_duration_seconds,
        production_brief="\n".join(part for part in (settings_text, brief) if part),
    )

def save_plan(db, story, plan):
    scene_position = 1
    for chapter_position, chapter_data in enumerate(plan.chapters, 1):
        chapter = Chapter(story_id=story.id, position=chapter_position, title=chapter_data.title, summary=chapter_data.summary)
        db.add(chapter)
        db.flush()
        for scene_data in chapter_data.scenes:
            fields = scene_data.model_dump(exclude={"shots"})
            scene = Scene(project_id=story.project_id, chapter_id=chapter.id, position=scene_position, **fields)
            db.add(scene)
            db.flush()
            scene_position += 1
            for position, shot in enumerate(scene_data.shots, 1):
                db.add(Shot(scene_id=scene.id, position=position, **shot.model_dump()))
    return scene_position - 1


async def execute_breakdown_job(job_id:str,project_id:str,story_id:str)->None:
    db=SessionLocal()
    try:
        job=db.get(Job,job_id);story=db.get(Story,story_id)
        if not job or not story:raise RuntimeError("Job or story no longer exists")
        job.status=JobStatus.RUNNING;job.progress=10;job.message="Generating structured production plan";db.commit()
        if job.cancel_requested:job.status=JobStatus.CANCELLED;db.commit();return
        text=await generate_scene_plan(db, story_planning_prompt(story));plan=parse_plan(text)
        if job.cancel_requested:job.status=JobStatus.CANCELLED;db.commit();return
        if db.scalar(select(Scene.id).where(Scene.project_id==project_id).limit(1)):raise RuntimeError("Project already has scenes; remove or version the existing plan first")
        count = save_plan(db, story, plan)
        job.status=JobStatus.COMPLETED;job.progress=100;job.message=f"Created {count} validated scenes";db.commit()
    except BaseException as exc:
        db.rollback();job=db.get(Job,job_id)
        if job:job.status=JobStatus.CANCELLED if job.cancel_requested else JobStatus.FAILED;job.message=("Cancelled by user" if job.cancel_requested else str(exc))[:2000];db.commit()
    finally:db.close()
