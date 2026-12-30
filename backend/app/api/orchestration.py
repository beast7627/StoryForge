import json
from collections import Counter
from pathlib import PurePosixPath
from fastapi import APIRouter,Depends,HTTPException
from pydantic import BaseModel,Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.config import settings
from app.database.connection import get_db
from app.database.models import Asset,Job,JobStatus,ProductionRun,Project,Scene,Story,Timeline
from app.production.metadata import parse_provenance
from app.production.revisions import project_revision, timeline_revision
router=APIRouter(prefix="/production",tags=["production orchestration"])
STAGES=["story","planning","images","video","audio","subtitles","scenes","chapters","movie","export","improvement"]
class Start(BaseModel):project_id:str;mode:str=Field(default="manual",pattern="^(manual|semi-automatic|autonomous)$")
def run_or_404(db:Session,id:str):
    item=db.get(ProductionRun,id)
    if not item:raise HTTPException(404,"Production run not found")
    return item
def view(item:ProductionRun):return {"id":item.id,"project_id":item.project_id,"mode":item.mode,"stage":item.stage,"state":item.state,"progress":item.progress,"report":json.loads(item.report)}


def check_stage(db, run):
    stage = run.stage
    project = run.project
    root = (settings.projects_root.resolve() / project.id).resolve()
    assets = list(db.scalars(select(Asset).where(Asset.project_id == project.id, Asset.stale.is_(False))))

    def exists(asset):
        path = (root / asset.relative_path).resolve()
        return root in path.parents and path.is_file()

    def metadata(asset):
        return parse_provenance(asset.provenance)

    if stage in {"movie", "export", "improvement"}:
        report = json.loads(run.report)
        story = db.get(Story, report["story_id"]) if report.get("story_id") else db.scalar(
            select(Story).where(Story.project_id == project.id).order_by(Story.updated_at.desc(), Story.id).limit(1)
        )
        if not story or story.project_id != project.id or not story.approved:
            raise HTTPException(409, "Approve the current script before advancing.")
        revision = project_revision(db, project.id)

        def is_movie(asset):
            info = metadata(asset)
            if info.get("draft") or info.get("project_revision") != revision:
                return False
            if info.get("timeline_id"):
                timeline = db.get(Timeline, info["timeline_id"])
                return (timeline is not None and timeline.project_id == project.id and timeline.kind == "movie"
                        and info.get("timeline_revision") == timeline_revision(db, timeline.id))
            return info.get("timeline_kind", "movie") == "movie"

        final = next((asset for asset in assets if asset.asset_type == "render"
                      and asset.relative_path.lower().endswith(".mp4") and exists(asset)
                      and asset.provider == "ffmpeg" and is_movie(asset)), None)
        if not final:
            raise HTTPException(409, "Render a final MP4 from the current approved script and timeline before advancing.")
        run.report = json.dumps({**report, "story_id": story.id, "final_asset_id": final.id})
        return

    scenes = project.scenes
    if not scenes or any(not scene.shots for scene in scenes):
        raise HTTPException(409, "Every scene needs a shot before production can advance.")
    if stage in {"images", "video", "scenes", "chapters"}:
        ready_shots = {asset.shot_id for asset in assets if asset.asset_type in {"image", "video"}
                       and asset.approved and exists(asset)}
        if any(shot.id not in ready_shots for scene in scenes for shot in scene.shots):
            raise HTTPException(409, "Each shot needs a current approved image or clip.")
    if stage in {"scenes", "chapters"} and any(not scene.approved for scene in scenes):
        raise HTTPException(409, "Approve each scene before advancing.")
    if stage in {"audio", "subtitles"}:
        available = {(metadata(asset).get("scene_id") or (
            PurePosixPath(asset.relative_path).stem if stage == "subtitles" else None
        ), metadata(asset).get("track_type")) for asset in assets
                     if asset.asset_type == ("audio" if stage == "audio" else "subtitle")
                     and asset.approved and exists(asset)}
        for scene in scenes:
            narration = project.narration_enabled and scene.narration.strip()
            dialogue = project.dialogue_enabled and scene.dialogue.strip()
            required = []
            if stage == "audio":
                required = [track for track, enabled in (("narration", narration), ("dialogue", dialogue)) if enabled]
            elif project.subtitles_enabled and (narration or dialogue):
                required = [None]
            if any((scene.id, track) not in available for track in required):
                raise HTTPException(409, f"Scene {scene.position} needs approved {stage} before advancing.")
@router.post("/start",status_code=201)
def start(payload:Start,db:Session=Depends(get_db)):
    project=db.get(Project,payload.project_id)
    if not project:raise HTTPException(404,"Project not found")
    story = db.scalar(select(Story).where(Story.project_id == project.id).order_by(Story.updated_at.desc(), Story.id).limit(1))
    if not story or not story.approved:raise HTTPException(409,"Approve the current story before starting production")
    item=ProductionRun(project_id=project.id,mode=payload.mode,report=json.dumps({"story_id": story.id}));db.add(item);db.commit();db.refresh(item);return view(item)
@router.get("/{run_id}")
def get(run_id:str,db:Session=Depends(get_db)):return view(run_or_404(db,run_id))
@router.post("/{run_id}/pause")
def pause(run_id:str,db:Session=Depends(get_db)):
    item=run_or_404(db,run_id)
    if item.state != "running":raise HTTPException(409,"Only running production can be paused")
    item.state="paused";db.commit();return view(item)
@router.post("/{run_id}/resume")
def resume(run_id:str,db:Session=Depends(get_db)):
    item=run_or_404(db,run_id)
    if item.state != "paused":raise HTTPException(409,"Only paused production can be resumed")
    item.state="running";db.commit();return view(item)
@router.post("/{run_id}/advance")
def advance(run_id:str,db:Session=Depends(get_db)):
    item=run_or_404(db,run_id)
    if item.state!="running":raise HTTPException(409,"Resume production before advancing")
    index=STAGES.index(item.stage)
    if item.stage=="story":
        report = json.loads(item.report)
        story = db.get(Story, report["story_id"]) if report.get("story_id") else db.scalar(
            select(Story).where(Story.project_id == item.project_id).order_by(Story.updated_at.desc(), Story.id).limit(1)
        )
        if not story or story.project_id != item.project_id or not story.approved:raise HTTPException(409,"Approve the current story before planning")
        item.report = json.dumps({**report, "story_id": story.id})
        existing=db.scalar(select(Job).where(Job.project_id==item.project_id,Job.job_type=="planning.breakdown",Job.status.in_([JobStatus.QUEUED,JobStatus.RUNNING])))
        if not existing and not item.project.scenes:db.add(Job(project_id=item.project_id,job_type="planning.breakdown",message="Production plan queued",payload=json.dumps({"project_id":item.project_id,"story_id":story.id})))
    else:
        check_stage(db, item)
    if index==len(STAGES)-1:item.state="completed";item.progress=100
    else:item.stage=STAGES[index+1];item.progress=round((index+1)/(len(STAGES)-1)*100,1)
    db.commit();return view(item)
@router.get("/projects/{project_id}/quality-report")
def quality(project_id:str,db:Session=Depends(get_db)):
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "Project not found")
    scenes = project.scenes
    shots = [shot for scene in scenes for shot in scene.shots]
    duration = sum(shot.duration_seconds for shot in shots)
    prompts = Counter(shot.visual_prompt.strip().casefold() for shot in shots if shot.visual_prompt.strip())
    missing_visuals = 0
    root = (settings.projects_root.resolve() / project_id).resolve()
    issues = []

    def issue(message, scene=None, shot=None, severity="warning"):
        issues.append({"severity": severity, "message": message,
                       "scene_id": scene.id if scene else None, "shot_id": shot.id if shot else None})

    def visual_ready(shot):
        for asset in shot.assets:
            if asset.asset_type in {"image", "video"} and asset.approved and not asset.stale:
                path = (root / asset.relative_path).resolve()
                if root in path.parents and path.is_file():
                    return True
        return False

    if not scenes:
        issue("Project has no scenes", severity="error")
    if shots and abs(duration - project.target_duration_seconds) > max(5, project.target_duration_seconds * .15):
        issue("Planned shot duration differs from the project target.")
    for scene in scenes:
        if not scene.shots:
            issue("Scene has no shots", scene, severity="error")
        if not scene.approved:
            issue("Scene is not approved", scene)
        if project.narration_enabled and not scene.narration.strip():
            issue("Scene has no narration text", scene)
        if not (scene.description.strip() or scene.action.strip()):
            issue("Add a description of how this scene advances the story", scene)
        for shot in scene.shots:
            if shot.duration_seconds > (12 if project.video_format == "short-form" else 30):
                issue("Review this long shot for pacing", scene, shot)
            if prompts[shot.visual_prompt.strip().casefold()] > 1:
                issue("Visual prompt is repeated in another shot", scene, shot)
            if not visual_ready(shot):
                missing_visuals += 1
                issue("Shot has no current approved visual file", scene, shot)
    return {
        "project_id": project_id, "scene_count": len(scenes), "shot_count": len(shots),
        "passed": not any(item["severity"] == "error" for item in issues),
        "issues": issues, "planned_seconds": duration, "target_seconds": project.target_duration_seconds,
        "missing_visuals": missing_visuals, "draft_image_workflow_configured": bool(settings.draft_image_workflow),
        "draft_image_requests_estimate": missing_visuals if settings.draft_image_workflow else 0,
        "draft_visual_mode": "generated images" if settings.draft_image_workflow else "placeholder cards",
        "draft_providers": ["FFmpeg"] + (["ComfyUI"] if settings.draft_image_workflow and missing_visuals else []),
        "needs_scene_planning": not scenes,
    }
