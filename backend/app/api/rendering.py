import json,shutil,uuid,re
from pathlib import Path
from fastapi import APIRouter,Depends,HTTPException
from pydantic import BaseModel,Field
from sqlalchemy.orm import Session
from app.core.config import settings
from app.database.connection import SessionLocal,get_db
from app.database.models import Asset,Job,JobStatus,Project,Timeline
from app.production.process import run_media_process, versioned_name
from app.production.revisions import project_revision, timeline_revision
from app.production.timeline import visual_filters, write_subtitles

router=APIRouter(prefix="/rendering",tags=["rendering"])


def timeline_name(timeline, job_id: str) -> str:
    name = re.sub(r"[^A-Za-z0-9_.-]+", "-", timeline.name).strip("-.") or "movie"
    return versioned_name(f"{name}.mp4", job_id)


def concat_entry(path: Path) -> str:
    return "file '" + path.as_posix().replace("'", "'\\''") + "'"
class RenderRequest(BaseModel):
    project_id:str;inputs:list[str]=Field(min_length=1,max_length=500);output_name:str=Field(default="movie.mp4",pattern=r"^[A-Za-z0-9_.-]+\.mp4$")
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


def run_timeline_render(job_id:str,timeline_id:str):
    db=SessionLocal();partial=None;subtitle_file=None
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
        for _,_,path in audio_items:args.extend(["-i",str(path)])
        filters, duration = visual_filters(visual_items, width, height, timeline.frame_rate)
        has_subtitles = False
        if subtitle_items:
            subtitle_file = render_dir / f".{uuid.uuid4().hex}.srt"
            has_subtitles = write_subtitles(subtitle_items, duration, subtitle_file)
            if not has_subtitles:
                raise ValueError("The subtitle cues fall outside the video duration")
            args.extend(["-i", str(subtitle_file)])
        audio_labels=[]
        for offset,(item,_,_) in enumerate(audio_items,start=len(visual_items)):
            audio_duration=item.duration_seconds or duration;delay=max(0,int(item.start_seconds*1000));filters.append(f"[{offset}:a]atrim=duration={audio_duration},asetpts=PTS-STARTPTS,adelay={delay}:all=1[a{offset}]");audio_labels.append(f"[a{offset}]")
        if audio_labels:filters.append("".join(audio_labels)+f"amix=inputs={len(audio_labels)}:duration=longest:normalize=0[outa]")
        args.extend(["-filter_complex",";".join(filters),"-map","[outv]"])
        if audio_labels:args.extend(["-map","[outa]","-c:a","aac","-b:a","192k"])
        if has_subtitles:
            args.extend(["-map", f"{len(visual_items) + len(audio_items)}:s:0", "-c:s", "mov_text"])
        args.extend(["-t", str(duration), "-c:v","libx264","-preset","medium","-crf","20","-movflags","+faststart",str(partial)])
        job.progress=10;job.message="Rendering normalized timeline";db.commit()
        if not run_media_process(args, db, job, 7200):
            return
        partial.replace(output);partial=None;asset=Asset(project_id=timeline.project_id,asset_type="render",relative_path=f"renders/{output.name}",provider="ffmpeg",provenance=json.dumps({"timeline_id":timeline.id,"timeline_kind":timeline.kind,"project_revision":revision,"timeline_revision":edit_revision,"visual_items":len(visual_items),"audio_items":len(audio_items),"subtitle_items":len(subtitle_items)}),approved=False);db.add(asset);db.flush();job.status=JobStatus.COMPLETED;job.progress=100;job.message=f"Timeline rendered: {asset.id}";db.commit()
    except Exception as exc:
        db.rollback();job=db.get(Job,job_id)
        if job:job.status=JobStatus.FAILED;job.message=str(exc)[:2000];db.commit()
    finally:
        if partial and partial.exists():partial.unlink(missing_ok=True)
        if subtitle_file:
            subtitle_file.unlink(missing_ok=True)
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
def render_timeline(timeline_id:str,db:Session=Depends(get_db)):
    timeline=db.get(Timeline,timeline_id)
    if not timeline:raise HTTPException(404,"Timeline not found")
    if not shutil.which("ffmpeg"):raise HTTPException(503,"FFmpeg is unavailable or not on PATH")
    try:
        root = (settings.projects_root.resolve() / timeline.project_id).resolve()
        timeline_tracks(db, timeline, root)
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    job=Job(project_id=timeline.project_id,job_type="render.timeline",message="Timeline queued for normalized FFmpeg render",payload=json.dumps({"timeline_id":timeline.id}));db.add(job);db.commit();db.refresh(job);return {"job_id":job.id,"status":job.status,"output_name":timeline_name(timeline, job.id)}
