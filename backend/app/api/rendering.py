import asyncio,json,shutil,tempfile,uuid,re
from pathlib import Path
from typing import Literal
from fastapi import APIRouter,Depends,HTTPException
from pydantic import BaseModel,Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.config import settings
from app.database.connection import SessionLocal,get_db
from app.database.models import Asset,Job,JobStatus,Project,Timeline
from app.production.process import run_media_process, versioned_name
from app.production.revisions import project_revision, timeline_revision
from app.production.timeline import visual_filters, write_subtitles
from app.production.automatic_audio import audio_filters, moss_configured, prepare_audio
from app.api.timelines import auto_build

router=APIRouter(prefix="/rendering",tags=["rendering"])


def timeline_name(timeline, job_id: str) -> str:
    name = re.sub(r"[^A-Za-z0-9_.-]+", "-", timeline.name).strip("-.") or "movie"
    return versioned_name(f"{name}.mp4", job_id)


def concat_entry(path: Path) -> str:
    return "file '" + path.as_posix().replace("'", "'\\''") + "'"
class RenderRequest(BaseModel):
    project_id:str;inputs:list[str]=Field(min_length=1,max_length=500);output_name:str=Field(default="movie.mp4",pattern=r"^[A-Za-z0-9_.-]+\.mp4$")


class TimelineRenderOptions(BaseModel):
    audio_preset: Literal["manual", "battle", "calm", "narration"] = "manual"

def safe_paths(project_id:str,items:list[str]):
    root=(settings.projects_root.resolve()/project_id).resolve();paths=[]
    for item in items:
        path=(root/item).resolve()
        if root not in path.parents:raise ValueError("Input paths must remain inside the project")
        if not path.is_file():raise FileNotFoundError(item)
        paths.append(path)
    return root,paths
def run_render(job_id:str,project_id:str,inputs:list[str],output_name:str):
    db=SessionLocal();temp=None;partial=None
    try:
        job=db.get(Job,job_id);project=db.get(Project,project_id)
        if not job or not project:raise RuntimeError("Render job or project no longer exists")
        revision = project_revision(db, project_id)
        job.status=JobStatus.RUNNING;job.progress=5;db.commit();root,paths=safe_paths(project_id,inputs);render_dir=root/"renders";render_dir.mkdir(parents=True,exist_ok=True);output=render_dir/versioned_name(output_name, job_id);partial=render_dir/f".{uuid.uuid4().hex}.partial.mp4";temp=render_dir/f"concat-{uuid.uuid4().hex}.txt";temp.write_text("\n".join(concat_entry(path) for path in paths),encoding="utf-8")
        width,height=(int(x) for x in project.resolution.split("x"));video_filter=f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,fps={project.frame_rate},format=yuv420p"
        args=[shutil.which("ffmpeg") or "ffmpeg","-y","-f","concat","-safe","0","-i",str(temp),"-vf",video_filter,"-c:v","libx264","-preset","medium","-crf","20","-c:a","aac","-b:a","192k","-movflags","+faststart",str(partial)]
        if not run_media_process(args, db, job, 7200):
            return
        partial.replace(output);partial=None
        asset=Asset(project_id=project_id,asset_type="render",relative_path=f"renders/{output.name}",provider="ffmpeg",provenance=json.dumps({"inputs":inputs,"project_revision":revision}),approved=False);db.add(asset);db.flush();job.status=JobStatus.COMPLETED;job.progress=100;job.message=f"Render completed: {asset.id}";db.commit()
    except Exception as exc:
        db.rollback();job=db.get(Job,job_id)
        if job:job.status=JobStatus.FAILED;job.message=str(exc)[:2000];db.commit()
    finally:
        if temp and temp.exists():temp.unlink(missing_ok=True)
        if partial and partial.exists():partial.unlink(missing_ok=True)
        db.close()

def timeline_tracks(db, timeline, root):
    tracks = {"video": [], "audio": [], "subtitle": []}
    asset_types = {"video": {"video", "image"}, "audio": {"audio"}, "subtitle": {"subtitle"}}
    for item in sorted(timeline.items, key=lambda item: (item.start_seconds, item.position, item.id)):
        asset = db.get(Asset, item.asset_id)
        if not asset or asset.stale or not asset.approved or asset.project_id != timeline.project_id or asset.asset_type not in asset_types.get(item.track, set()):
            raise RuntimeError(f"Timeline {item.track} item {item.position} needs an approved, current asset")
        path = (root / asset.relative_path).resolve()
        if root not in path.parents or not path.is_file():
            raise RuntimeError(f"Timeline asset is missing: {asset.relative_path}")
        tracks[item.track].append((item, asset, path))
    if not tracks["video"]:
        raise RuntimeError("Timeline has no visual assets")
    return tracks


def run_timeline_render(job_id:str,timeline_id:str,audio_preset="manual"):
    db=SessionLocal();partial=None;subtitle_file=None;audio_work=None
    try:
        job=db.get(Job,job_id);timeline=db.get(Timeline,timeline_id)
        if not job or not timeline:raise RuntimeError("Timeline render job no longer exists")
        revision = project_revision(db, timeline.project_id)
        edit_revision = timeline_revision(db, timeline.id)
        root=(settings.projects_root.resolve()/timeline.project_id).resolve();render_dir=root/"renders";render_dir.mkdir(parents=True,exist_ok=True)
        tracks = timeline_tracks(db, timeline, root)
        visual_items, audio_items, subtitle_items = (tracks[key] for key in ("video", "audio", "subtitle"))
        output=render_dir/timeline_name(timeline, job_id);partial=render_dir/f".{uuid.uuid4().hex}.partial.mp4"
        width,height=(int(x) for x in timeline.resolution.split("x"));args=[shutil.which("ffmpeg") or "ffmpeg","-y"]
        for item,asset,path in visual_items:
            duration=item.duration_seconds if item.duration_seconds>0 else 5
            if asset.asset_type=="image":args.extend(["-loop","1","-t",str(duration),"-i",str(path)])
            else:args.extend(["-t",str(duration),"-i",str(path)])
        filters, duration = visual_filters(visual_items, width, height, timeline.frame_rate)
        if audio_preset != "manual":
            job.progress = 5
            job.message = "Preparing automatic audio"
            db.commit()
            audio_work = tempfile.TemporaryDirectory(dir=render_dir, prefix=".audio-")
        cues, warnings = prepare_audio(
            db, job, timeline.project, visual_items, audio_items, duration, audio_preset,
            Path(audio_work.name) if audio_work else render_dir,
        )
        for cue in cues:
            if cue.loop:
                args.extend(["-stream_loop", "-1"])
            args.extend(["-i", str(cue.path)])
        has_subtitles = False
        if subtitle_items:
            subtitle_file = render_dir / f".{uuid.uuid4().hex}.srt"
            has_subtitles = write_subtitles(subtitle_items, duration, subtitle_file)
            if not has_subtitles:
                raise ValueError("The subtitle cues fall outside the video duration")
            args.extend(["-i", str(subtitle_file)])
        filters.extend(audio_filters(cues, len(visual_items), duration, audio_preset != "manual"))
        args.extend(["-filter_complex",";".join(filters),"-map","[outv]"])
        if cues:args.extend(["-map","[outa]","-c:a","aac","-b:a","192k"])
        if has_subtitles:
            args.extend(["-map", f"{len(visual_items) + len(cues)}:s:0", "-c:s", "mov_text"])
        args.extend(["-t", str(duration), "-c:v","libx264","-preset","medium","-crf","20","-movflags","+faststart",str(partial)])
        job.progress=10;job.message="Rendering normalized timeline";db.commit()
        if not run_media_process(args, db, job, 7200):
            return
        partial.replace(output);partial=None;asset=Asset(project_id=timeline.project_id,asset_type="render",relative_path=f"renders/{output.name}",provider="ffmpeg",provenance=json.dumps({
            "timeline_id":timeline.id,"timeline_kind":timeline.kind,"project_revision":revision,
            "timeline_revision":edit_revision,"visual_items":len(visual_items),"audio_items":len(cues),
            "subtitle_items":len(subtitle_items), "audio_preset": audio_preset, "audio_warnings": warnings,
            "audio_cues": [{"source": cue.source, "start_seconds": cue.start, "kind": cue.kind} for cue in cues],
        }),approved=False);db.add(asset);db.flush();job.status=JobStatus.COMPLETED;job.progress=100
        job.message = f"Timeline rendered: {asset.id}" + (" — " + "; ".join(warnings)[:900] if warnings else "")
        db.commit()
    except asyncio.CancelledError:
        db.rollback()
        job = db.get(Job, job_id)
        if job:
            job.status = JobStatus.CANCELLED
            job.message = "Cancelled by user"
            db.commit()
    except Exception as exc:
        db.rollback();job=db.get(Job,job_id)
        if job:job.status=JobStatus.FAILED;job.message=str(exc)[:2000];db.commit()
    finally:
        if partial and partial.exists():partial.unlink(missing_ok=True)
        if subtitle_file:
            subtitle_file.unlink(missing_ok=True)
        if audio_work:
            audio_work.cleanup()
        db.close()
@router.get("/provider")
def provider():return {"provider":"ffmpeg","available":bool(shutil.which("ffmpeg")),"path":shutil.which("ffmpeg")}
@router.post("/concat",status_code=202)
def concat(payload:RenderRequest,db:Session=Depends(get_db)):
    if not db.get(Project,payload.project_id):raise HTTPException(404,"Project not found")
    if not shutil.which("ffmpeg"):raise HTTPException(503,"FFmpeg is unavailable or not on PATH")
    try:safe_paths(payload.project_id,payload.inputs)
    except (ValueError,FileNotFoundError) as exc:raise HTTPException(400,str(exc)) from exc
    job=Job(project_id=payload.project_id,job_type="render.concat",message="Queued for worker",payload=json.dumps(payload.model_dump()));db.add(job);db.commit();db.refresh(job);return {"job_id":job.id,"status":job.status,"output_name":versioned_name(payload.output_name, job.id)}
@router.post("/timelines/{timeline_id}",status_code=202)
def render_timeline(timeline_id:str,options:TimelineRenderOptions | None = None,db:Session=Depends(get_db)):
    timeline=db.get(Timeline,timeline_id)
    if not timeline:raise HTTPException(404,"Timeline not found")
    return queue_timeline_render(db, timeline, options.audio_preset if options else "manual")


def queue_timeline_render(db, timeline, preset):
    if not shutil.which("ffmpeg"):raise HTTPException(503,"FFmpeg is unavailable or not on PATH")
    try:
        root = (settings.projects_root.resolve() / timeline.project_id).resolve()
        timeline_tracks(db, timeline, root)
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    job=Job(project_id=timeline.project_id,job_type="render.timeline",message="Timeline queued for normalized FFmpeg render",payload=json.dumps({"timeline_id":timeline.id,"audio_preset":preset}));db.add(job);db.commit();db.refresh(job);return {"job_id":job.id,"status":job.status,"output_name":timeline_name(timeline, job.id)}


@router.get("/automatic-audio")
def automatic_audio_status():
    return {"library_configured": bool(settings.audio_library and Path(settings.audio_library).expanduser().is_dir()),
            "moss_configured": moss_configured()}


@router.post("/projects/{project_id}/automatic-audio", status_code=202)
def render_project_with_audio(project_id: str, options: TimelineRenderOptions, db: Session = Depends(get_db)):
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "Project not found")
    if options.audio_preset == "manual":
        raise HTTPException(422, "Choose an automatic audio preset.")
    if not shutil.which("ffmpeg"):
        raise HTTPException(503, "FFmpeg is unavailable or not on PATH")
    timelines = db.scalars(select(Timeline).where(
        Timeline.project_id == project_id, Timeline.kind == "movie",
    ).order_by(Timeline.created_at.desc(), Timeline.id.desc()))
    timeline = next((item for item in timelines if any(entry.track == "video" for entry in item.items)), None)
    if timeline is None:
        timeline = Timeline(project_id=project_id, name="Main Movie", kind="movie",
                            resolution=project.resolution, frame_rate=project.frame_rate)
        db.add(timeline)
        db.flush()
        auto_build(timeline.id, db=db)
    return queue_timeline_render(db, timeline, options.audio_preset)
