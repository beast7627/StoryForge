import json
import re
from collections import defaultdict

from sqlalchemy import select

from app.database.models import AuditEvent, Chapter, Scene
from app.production.drafts import revision_key, script_revision
from app.production.planner import ScenePlan, ShotPlan, parse_plan, story_planning_prompt
from app.production.revisions import fingerprint


def snapshot(db, story):
    if not story.approved or not story.content.strip():
        raise ValueError("Save and approve a nonempty script before capturing a plan.")
    scenes = list(db.scalars(
        select(Scene).outerjoin(Chapter, Scene.chapter_id == Chapter.id)
        .where(Scene.project_id == story.project_id,
               (Scene.chapter_id.is_(None)) | (Chapter.story_id == story.id))
        .order_by(Scene.position, Scene.id)
    ))
    latest = db.scalar(select(AuditEvent).where(
        AuditEvent.entity_type == "story", AuditEvent.entity_id == story.id,
        AuditEvent.action == "draft.scene_plan",
    ).order_by(AuditEvent.id.desc()).limit(1))
    if latest:
        plan = json.loads(latest.detail)
        if plan["revision"] != revision_key(script_revision(story)):
            raise ValueError("Build a plan from the current script before capturing a training example.")
        ids = set(plan["scene_ids"])
        scenes = [scene for scene in scenes if scene.id in ids or (
            scene.chapter_id is None and scene.created_at > latest.created_at
        )]
    if not scenes:
        raise ValueError("Add scenes or generate a plan before capturing a training example.")
    chapters = {}
    for scene in scenes:
        if scene.chapter_id not in chapters:
            chapter = db.get(Chapter, scene.chapter_id) if scene.chapter_id else None
            chapters[scene.chapter_id] = {
                "title": chapter.title if chapter else story.title,
                "summary": chapter.summary if chapter else "",
                "scenes": [],
            }
        record = {field: getattr(scene, field) for field in ScenePlan.model_fields if field != "shots"}
        record["shots"] = [
            {field: getattr(shot, field) for field in ShotPlan.model_fields}
            for shot in sorted(scene.shots, key=lambda shot: (shot.position, shot.id))
        ]
        chapters[scene.chapter_id]["scenes"].append(record)
    plan = {"chapters": list(chapters.values())}
    prompt = story_planning_prompt(story)
    return prompt, plan, fingerprint([prompt, plan])


def script_digest(text):
    return fingerprint(re.findall(r"\w+", text.casefold()))


def split_scene_examples(examples):
    """Group transitively by project or identical normalized script, then hold out whole groups."""
    projects_by_script = defaultdict(set)
    rows_by_project = defaultdict(list)
    for item in examples:
        projects_by_script[item.script_digest].add(item.project_id)
        rows_by_project[item.project_id].append(item)
    groups = []
    visited = set()
    for project_id in sorted(rows_by_project):
        pending = [project_id]
        group = []
        while pending:
            project = pending.pop()
            if project in visited:
                continue
            visited.add(project)
            for item in rows_by_project[project]:
                group.append(item)
                pending.extend(projects_by_script[item.script_digest] - visited)
        if group:
            groups.append(sorted(group, key=lambda item: item.id))
    if len(groups) < 3:
        raise ValueError("Approve scene plans from at least three independent projects with distinct scripts.")
    groups.sort(key=lambda group: fingerprint(sorted({item.script_digest for item in group})))
    count = max(1, min(5, len(groups) // 5))
    return [item.id for group in groups[count:] for item in group], [group[0].id for group in groups[:count]]


def plan_metrics(text, target_seconds):
    try:
        plan = parse_plan(text)
    except ValueError:
        return {"valid_plan": False, "scene_count": None, "shot_count": None,
                "shot_seconds": None, "duration_error_seconds": None}
    scenes = [scene for chapter in plan.chapters for scene in chapter.scenes]
    shots = [shot for scene in scenes for shot in scene.shots]
    seconds = sum(shot.duration_seconds for shot in shots)
    return {"valid_plan": True, "scene_count": len(scenes), "shot_count": len(shots),
            "shot_seconds": round(seconds, 2), "duration_error_seconds": round(abs(seconds-target_seconds), 2)}
