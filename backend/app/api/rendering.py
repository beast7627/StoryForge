import json,shutil,subprocess,uuid,time,re
from pathlib import Path
from fastapi import APIRouter,Depends,HTTPException
from pydantic import BaseModel,Field
from sqlalchemy.orm import Session
from app.core.config import settings
from app.database.connection import SessionLocal,get_db
from app.database.models import Asset,Job,JobStatus,Project,Timeline

router=APIRouter(prefix="/rendering",tags=["rendering"])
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
        job.status=JobStatus.RUNNING;job.progress=5;db.commit();root,paths=safe_paths(project_id,inputs);render_dir=root/"renders";render_dir.mkdir(parents=True,exist_ok=True);output=render_dir/output_name;partial=render_dir/f".{Path(output_name).stem}-{uuid.uuid4().hex}.partial.mp4";temp=render_dir/f"concat-{uuid.uuid4().hex}.txt";temp.write_text("\n".join(f"file '{str(p).replace(chr(39),chr(39)*2)}'" for p in paths),encoding="utf-8")
        width,height=(int(x) for x in project.resolution.split("x"));video_filter=f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,fps={project.frame_rate},format=yuv420p"
        args=[shutil.which("ffmpeg") or "ffmpeg","-y","-f","concat","-safe","0","-i",str(temp),"-vf",video_filter,"-c:v","libx264","-preset","medium","-crf","20","-c:a","aac","-b:a","192k","-movflags","+faststart",str(partial)]
        process=subprocess.Popen(args,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        started=time.monotonic()
        while process.poll() is None:
            db.refresh(job)
            if job.cancel_requested:
                process.terminate()
                try:process.wait(timeout=5)
                except subprocess.TimeoutExpired:process.kill()
                job.status=JobStatus.CANCELLED;job.message="Cancelled by user";db.commit();return
            if time.monotonic()-started>7200:process.kill();raise TimeoutError("FFmpeg render timed out")
            time.sleep(.5)
        _,stderr=process.communicate()
        if process.returncode:raise RuntimeError(stderr[-2000:])
        partial.replace(output);partial=None
        asset=Asset(project_id=project_id,asset_type="render",relative_path=f"renders/{output_name}",provider="ffmpeg",provenance=json.dumps({"inputs":inputs}),approved=False);db.add(asset);job.status=JobStatus.COMPLETED;job.progress=100;job.message=f"Render completed: {asset.id}";db.commit()
    except Exception as exc:
        db.rollback();job=db.get(Job,job_id)
        if job:job.status=JobStatus.FAILED;job.message=str(exc)[:2000];db.commit()
    finally:
        if temp and temp.exists():temp.unlink(missing_ok=True)
        if partial and partial.exists():partial.unlink(missing_ok=True)
        db.close()

def run_timeline_render(job_id:str,timeline_id:str):
    db=SessionLocal();partial=None
    try:
        job=db.get(Job,job_id);timeline=db.get(Timeline,timeline_id)
        if not job or not timeline:raise RuntimeError("Timeline render job no longer exists")
        project=db.get(Project,timeline.project_id);root=(settings.projects_root.resolve()/timeline.project_id).resolve();render_dir=root/"renders";render_dir.mkdir(parents=True,exist_ok=True)
        visual_items=[]
        for item in sorted((x for x in timeline.items if x.track=="video"),key=lambda x:x.position):
            asset=db.get(Asset,item.asset_id)
            if not asset or asset.stale or not asset.approved or asset.asset_type not in {"video","image"}:continue
            path=(root/asset.relative_path).resolve()
            if root not in path.parents or not path.is_file():raise RuntimeError(f"Timeline asset is missing: {asset.relative_path}")
            visual_items.append((item,asset,path))
        if not visual_items:raise RuntimeError("Timeline has no approved current visual assets")
        audio_items=[]
        for item in sorted((x for x in timeline.items if x.track=="audio"),key=lambda x:x.position):
            asset=db.get(Asset,item.asset_id)
            if not asset or asset.stale or not asset.approved or asset.asset_type!="audio":continue
            path=(root/asset.relative_path).resolve()
            if root not in path.parents or not path.is_file():raise RuntimeError(f"Timeline audio is missing: {asset.relative_path}")
            audio_items.append((item,asset,path))
        safe_name=re.sub(r"[^A-Za-z0-9_.-]+","-",timeline.name).strip("-.") or "movie";output=render_dir/f"{safe_name}.mp4";partial=render_dir/f".{safe_name}-{uuid.uuid4().hex}.partial.mp4"
        width,height=(int(x) for x in timeline.resolution.split("x"));args=[shutil.which("ffmpeg") or "ffmpeg","-y"]
        for item,asset,path in visual_items:
            duration=item.duration_seconds if item.duration_seconds>0 else 5
            if asset.asset_type=="image":args.extend(["-loop","1","-t",str(duration),"-i",str(path)])
            else:args.extend(["-t",str(duration),"-i",str(path)])
        for _,_,path in audio_items:args.extend(["-i",str(path)])
        filters=[];labels=[]
        for index,_ in enumerate(visual_items):
            filters.append(f"[{index}:v]scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,fps={timeline.frame_rate},format=yuv420p,setpts=PTS-STARTPTS[v{index}]");labels.append(f"[v{index}]")
        filters.append("".join(labels)+f"concat=n={len(labels)}:v=1:a=0[outv]")
        audio_labels=[]
        for offset,(item,_,_) in enumerate(audio_items,start=len(visual_items)):
            duration=item.duration_seconds if item.duration_seconds>0 else 36000;delay=max(0,int(item.start_seconds*1000));filters.append(f"[{offset}:a]atrim=duration={duration},asetpts=PTS-STARTPTS,adelay={delay}|{delay}[a{offset}]");audio_labels.append(f"[a{offset}]")
        if audio_labels:filters.append("".join(audio_labels)+f"amix=inputs={len(audio_labels)}:duration=longest:normalize=0[outa]")
        args.extend(["-filter_complex",";".join(filters),"-map","[outv]"])
        if audio_labels:args.extend(["-map","[outa]","-c:a","aac","-b:a","192k"])
        args.extend(["-c:v","libx264","-preset","medium","-crf","20","-movflags","+faststart",str(partial)])
        job.progress=10;job.message="Rendering normalized timeline";db.commit();process=subprocess.Popen(args,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True);started=time.monotonic()
        while process.poll() is None:
            db.refresh(job)
            if job.cancel_requested:
                process.terminate()
                try:process.wait(timeout=5)
                except subprocess.TimeoutExpired:process.kill()
                job.status=JobStatus.CANCELLED;job.message="Cancelled by user";db.commit();return
            if time.monotonic()-started>7200:process.kill();raise TimeoutError("Timeline render timed out")
            time.sleep(.5)
        _,stderr=process.communicate()
        if process.returncode:raise RuntimeError(stderr[-2000:])
        partial.replace(output);partial=None;asset=Asset(project_id=timeline.project_id,asset_type="render",relative_path=f"renders/{output.name}",provider="ffmpeg",provenance=json.dumps({"timeline_id":timeline.id,"visual_items":len(visual_items),"audio_items":len(audio_items)}),approved=False);db.add(asset);job.status=JobStatus.COMPLETED;job.progress=100;job.message=f"Timeline rendered: {asset.id}";db.commit()
    except Exception as exc:
        db.rollback();job=db.get(Job,job_id)
        if job:job.status=JobStatus.FAILED;job.message=str(exc)[:2000];db.commit()
    finally:
        if partial and partial.exists():partial.unlink(missing_ok=True)
        db.close()
@router.get("/provider")
def provider():return {"provider":"ffmpeg","available":bool(shutil.which("ffmpeg")),"path":shutil.which("ffmpeg")}
@router.post("/concat",status_code=202)
def concat(payload:RenderRequest,db:Session=Depends(get_db)):
    if not db.get(Project,payload.project_id):raise HTTPException(404,"Project not found")
    if not shutil.which("ffmpeg"):raise HTTPException(503,"FFmpeg is unavailable or not on PATH")
    try:safe_paths(payload.project_id,payload.inputs)
    except (ValueError,FileNotFoundError) as exc:raise HTTPException(400,str(exc)) from exc
    job=Job(project_id=payload.project_id,job_type="render.concat",message="Queued for worker",payload=json.dumps(payload.model_dump()));db.add(job);db.commit();db.refresh(job);return {"job_id":job.id,"status":job.status}
@router.post("/timelines/{timeline_id}",status_code=202)
def render_timeline(timeline_id:str,db:Session=Depends(get_db)):
    timeline=db.get(Timeline,timeline_id)
    if not timeline:raise HTTPException(404,"Timeline not found")
    if not shutil.which("ffmpeg"):raise HTTPException(503,"FFmpeg is unavailable or not on PATH")
    visual_items=[x for x in timeline.items if x.track=="video"]
    assets=[db.get(Asset,x.asset_id) for x in visual_items]
    if not any(a and a.asset_type in {"video","image"} and a.approved and not a.stale for a in assets):raise HTTPException(409,"Timeline has no approved current visual assets")
    output_name=f"{re.sub(r'[^A-Za-z0-9_.-]+','-',timeline.name).strip('-.') or 'movie'}.mp4"
    job=Job(project_id=timeline.project_id,job_type="render.timeline",message="Timeline queued for normalized FFmpeg render",payload=json.dumps({"timeline_id":timeline.id}));db.add(job);db.commit();db.refresh(job);return {"job_id":job.id,"status":job.status,"output_name":output_name}
