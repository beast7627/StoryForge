import hashlib
import json

from sqlalchemy import select

from app.database.models import Asset, Project, Scene, Shot, Story, Timeline, TimelineItem


def fingerprint(parts):
    return hashlib.sha256(json.dumps(parts, default=str, separators=(",", ":")).encode()).hexdigest()


def shot_media_revision(db, shot_id):
    row = db.execute(select(Scene.version, Shot.version).select_from(Shot).join(Scene)
                     .where(Shot.id == shot_id)).one_or_none()
    return list(row) if row else None


def project_revision(db, project_id):
    settings = db.execute(select(
        Project.resolution, Project.frame_rate, Project.target_duration_seconds,
        Project.narration_enabled, Project.dialogue_enabled, Project.subtitles_enabled,
    ).where(Project.id == project_id)).one()
    stories = db.execute(select(Story.id, Story.updated_at, Story.approved)
                         .where(Story.project_id == project_id).order_by(Story.id))
    scenes = db.execute(select(Scene.id, Scene.chapter_id, Scene.position, Scene.version)
                        .where(Scene.project_id == project_id).order_by(Scene.id))
    shots = db.execute(select(Shot.id, Shot.scene_id, Shot.position, Shot.version)
                       .join(Scene).where(Scene.project_id == project_id).order_by(Shot.id))
    return fingerprint([tuple(settings), [tuple(row) for row in stories],
                        [tuple(row) for row in scenes], [tuple(row) for row in shots]])


def timeline_revision(db, timeline_id):
    timeline = db.execute(select(Timeline.kind, Timeline.resolution, Timeline.frame_rate)
                          .where(Timeline.id == timeline_id)).one_or_none()
    if timeline is None:
        return None
    items = db.execute(select(
        TimelineItem.id, TimelineItem.asset_id, TimelineItem.track, TimelineItem.position,
        TimelineItem.start_seconds, TimelineItem.duration_seconds, TimelineItem.transition,
        Asset.relative_path, Asset.approved, Asset.stale,
    ).join(Asset, TimelineItem.asset_id == Asset.id).where(TimelineItem.timeline_id == timeline_id)
        .order_by(TimelineItem.id))
    return fingerprint([tuple(timeline), [tuple(row) for row in items]])
