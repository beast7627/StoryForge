import asyncio
import hashlib
import json
import re
import secrets
import shutil
import tempfile
import textwrap
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select

from app.core.config import settings
from app.database.connection import SessionLocal
from app.database.models import Asset, AuditEvent, Chapter, Job, JobStatus, Scene, Story
from app.image_generation.providers.comfyui import ComfyUIProvider
from app.production.planner import parse_plan, planning_prompt, save_plan
from app.production.metadata import parse_provenance
from app.inference.providers.ollama import OllamaProvider


def script_revision(story):
    return [story.title, story.premise, story.outline, story.content, story.project.target_duration_seconds]


def revision_key(revision):
    return hashlib.sha256(json.dumps(revision, ensure_ascii=False).encode("utf-8")).hexdigest()


def scene_revision(scene):
    return [
        scene.version, scene.project.resolution, scene.project.frame_rate,
        [[shot.id, shot.version, shot.position,
          sorted(asset.id for asset in shot.assets if asset.approved and not asset.stale)]
         for shot in scene.shots],
    ]


def reusable_preview(db, scene, root):
    candidates = db.scalars(select(Asset).where(
        Asset.project_id == scene.project_id, Asset.asset_type == "scene_preview", Asset.stale.is_(False),
    ).order_by(Asset.created_at.desc(), Asset.id.desc()))
    for asset in candidates:
        info = parse_provenance(asset.provenance)
        if info.get("scene_id") != scene.id or info.get("scene_revision") != scene_revision(scene):
            continue
        path = (root / asset.relative_path).resolve()
        if root in path.parents and path.is_file():
            return path


async def scenes_for_draft(db, job, story, cancelled):
    revision = script_revision(story)
    events = list(db.scalars(select(AuditEvent).where(
        AuditEvent.entity_type == "story", AuditEvent.entity_id == story.id,
        AuditEvent.action.in_(["draft.scene_plan", "story.script_changed"]),
    ).order_by(AuditEvent.id.desc())))
    query = (select(Scene).outerjoin(Chapter, Scene.chapter_id == Chapter.id)
             .where(Scene.project_id == story.project_id,
                    (Scene.chapter_id.is_(None)) | (Chapter.story_id == story.id))
             .order_by(Scene.position, Scene.id))
    scenes = list(db.scalars(query))
    if events and events[0].action == "draft.scene_plan":
        snapshot = json.loads(events[0].detail)
        if snapshot["revision"] == revision_key(revision):
            ids = set(snapshot["scene_ids"])
            current = [scene for scene in scenes if scene.id in ids or (
                scene.chapter_id is None and scene.created_at > events[0].created_at
            )]
            if current:
                return current
    elif events and not any(event.action == "draft.scene_plan" for event in events):
        current = [scene for scene in scenes if scene.created_at > events[0].created_at]
        if current:
            record_plan(db, story, revision, current)
            db.commit()
            return current
    elif not events and scenes and story.updated_at <= max(scene.created_at for scene in scenes):
        record_plan(db, story, revision, scenes)
        db.commit()
        return scenes

    job.message = "Planning scenes from the approved script"
    db.commit()
    brief = story.project.creative_brief
    prompt = planning_prompt(story, story.project.target_duration_minutes, target_seconds=revision[-1],
                             production_brief=brief.prompt if brief else "")
    plan = parse_plan(await OllamaProvider().generate(prompt))
    db.refresh(story)
    if await cancelled() or not story.approved or script_revision(story) != revision:
        raise RuntimeError("The approved script changed during planning. Build the draft again.")
    existing_ids = set(db.scalars(query.with_only_columns(Scene.id)))
    save_plan(db, story, plan)
    db.flush()
    current = [scene for scene in db.scalars(query) if scene.id not in existing_ids]
    record_plan(db, story, revision, current)
    db.commit()
    return current


def record_plan(db, story, revision, scenes):
    db.add(AuditEvent(
        action="draft.scene_plan", entity_type="story", entity_id=story.id,
        detail=json.dumps({"revision": revision_key(revision), "scene_ids": [scene.id for scene in scenes]}),
    ))


async def ffmpeg(args, cwd, cancelled):
    with tempfile.TemporaryFile() as log:
        process = await asyncio.create_subprocess_exec(
            shutil.which("ffmpeg") or "ffmpeg", "-nostdin", "-y", "-loglevel", "error", *map(str, args), cwd=cwd, stderr=log,
        )
        try:
            async with asyncio.timeout(1800):
                while process.returncode is None:
                    if await cancelled():
                        raise RuntimeError("Cancelled")
                    await asyncio.sleep(0.2)
            if process.returncode:
                log.seek(0)
                raise RuntimeError(log.read().decode(errors="replace")[-1500:])
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()


async def join(parts, output, cwd, cancelled):
    manifest = cwd / f"{uuid4().hex}.ffconcat"
    manifest.write_text("".join(f"file '{part.name}'\n" for part in parts), encoding="ascii")
    await ffmpeg(["-f", "concat", "-safe", "1", "-i", manifest, "-c", "copy", "-movflags", "+faststart", output], cwd, cancelled)


def image_workflow(template, shot):
    workflow = json.loads(template)
    for node in workflow.values():
        for key, value in node.get("inputs", {}).items():
            if isinstance(value, str):
                node["inputs"][key] = re.sub(
                    r"\{\{(prompt|negative_prompt)\}\}",
                    lambda match: getattr(shot, "visual_prompt" if match[1] == "prompt" else "negative_prompt")
                    or (shot.description if match[1] == "prompt" else ""),
                    value,
                )
            elif key in {"seed", "noise_seed"} and type(value) is int:
                node["inputs"][key] = secrets.randbits(32)
    return workflow


async def render_scene(scene, root, work, template, regenerate, cancelled):
    project = scene.project
    width, height = map(int, project.resolution.split("x"))
    size = f"{width}x{height}"
    fps = project.frame_rate
    filters = f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps},tpad=stop_mode=clone:stop_duration=300,format=yuv420p"
    parts = []
    for shot in scene.shots or [None]:
        shot_filters = filters
        duration = max(0.1, shot.duration_seconds if shot else scene.estimated_duration_seconds)
        candidates = sorted(shot.assets, key=lambda asset: asset.created_at, reverse=True) if shot else []
        visual = next((asset for asset in candidates if asset.approved and not asset.stale
                       and asset.asset_type in {"video", "image"}
                       and root in (root / asset.relative_path).resolve().parents
                       and (root / asset.relative_path).is_file()), None)
        if template and shot and (regenerate or not visual):
            image = work / f"{uuid4().hex}.png"
            await ComfyUIProvider(settings.comfyui_url).generate(image_workflow(template, shot), image, cancelled)
            source = ["-loop", "1", "-i", image]
        elif visual:
            source = (["-loop", "1"] if visual.asset_type == "image" else []) + ["-i", root / visual.relative_path]
        else:
            color = ("0x263957", "0x4a3055", "0x234542")[(scene.position - 1) % 3]
            source = ["-f", "lavfi", "-i", f"color=c={color}:s={size}:r={fps}"]
            caption = work / f"{uuid4().hex}.txt"
            description = shot.description if shot else scene.description
            caption.write_text(
                textwrap.fill(scene.title, 26) + "\n\n" + textwrap.fill(
                    description, 32, max_lines=6, placeholder="…",
                ),
                encoding="utf-8",
            )
            shot_filters += (
                f",drawtext=textfile={caption.name}:expansion=none:fontcolor=white:"
                f"fontsize={max(12, min(width, height) // 30)}:x=(w-tw)/2:y=(h-th)/2"
            )
        part = work / f"{uuid4().hex}.mp4"
        await ffmpeg([*source, "-t", duration, "-map", "0:v:0", "-vf", shot_filters, "-an",
                      "-c:v", "libx264", "-preset", "veryfast", part], work, cancelled)
        parts.append(part)
    output = work / f"scene-{uuid4().hex}.mp4"
    await join(parts, output, work, cancelled)
    return output


async def execute_draft(job_id, payload):
    with SessionLocal() as db:
        job = db.get(Job, job_id)

        async def cancelled():
            db.refresh(job, ["cancel_requested"])
            return job.cancel_requested

        try:
            story_id = payload.get("story_id")
            scene_id = payload.get("scene_id")
            if story_id:
                story = db.get(Story, story_id)
                if not story or not story.approved or not story.content.strip():
                    raise RuntimeError("The script must still be approved and nonempty.")
                project = story.project
                revision = script_revision(story)
                scenes = await scenes_for_draft(db, job, story, cancelled)
            else:
                scene = db.get(Scene, scene_id)
                if not scene:
                    raise RuntimeError("Scene no longer exists.")
                project = scene.project
                scenes = [scene]

            root = (settings.projects_root.resolve() / project.id).resolve()
            destination = root / "renders"
            destination.mkdir(parents=True, exist_ok=True)
            template = (settings.draft_image_workflow.read_text(encoding="utf-8")
                        if settings.draft_image_workflow and not payload.get("placeholders_only") else None)
            with tempfile.TemporaryDirectory(dir=destination) as folder:
                work = Path(folder)
                parts = []
                for index, scene in enumerate(scenes):
                    if await cancelled():
                        raise RuntimeError("Cancelled")
                    job.progress = 10 + 80 * index / len(scenes)
                    job.message = f"Rendering scene {index + 1} of {len(scenes)}"
                    db.commit()
                    source = reusable_preview(db, scene, root) if story_id else None
                    if source:
                        cached = work / f"{uuid4().hex}.mp4"
                        shutil.copyfile(source, cached)
                        parts.append(cached)
                    else:
                        if scene_id:
                            payload = {**payload, "scene_revision": scene_revision(scene)}
                        parts.append(await render_scene(scene, root, work, template, bool(scene_id), cancelled))
                output = parts[0]
                if story_id:
                    output = work / f"draft-{uuid4().hex}.mp4"
                    await join(parts, output, work, cancelled)
                if await cancelled():
                    raise RuntimeError("Cancelled")
                if story_id:
                    db.refresh(story)
                    if not story.approved or script_revision(story) != revision:
                        raise RuntimeError("The approved script changed during rendering. Build the draft again.")
                output.replace(destination / output.name)
                asset = Asset(project_id=project.id, asset_type="scene_preview" if scene_id else "render",
                              relative_path=f"renders/{output.name}", provider="ffmpeg",
                              provenance=json.dumps({"draft": True, **payload}))
                db.add(asset)
                db.flush()
                job.message = f"Preview ready: {asset.id}"
                job.status = JobStatus.COMPLETED
                job.progress = 100
                db.commit()
        except (Exception, asyncio.CancelledError) as exc:
            db.rollback()
            job.status = JobStatus.CANCELLED if job.cancel_requested else JobStatus.FAILED
            job.message = "Cancelled by user" if job.cancel_requested else str(exc)[:2000]
            db.commit()
