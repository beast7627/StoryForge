import json
import logging
import shutil
import tempfile
import uuid
import zipfile
from contextlib import contextmanager
from datetime import timedelta
from enum import Enum
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import select

from app.core.config import settings
from app.database import models as m
from app.production.metadata import parse_provenance

RETENTION = timedelta(days=30)
MANIFEST = "storyforge-backup.json"
log = logging.getLogger(__name__)


def project_root(project_id):
    parent = settings.projects_root.resolve()
    path = parent / project_id
    if path.parent != parent or path.is_symlink() or path.resolve() != path or path.name == "_backups":
        raise HTTPException(409, "The project storage path could not be safely archived.")
    return path


def backup_root():
    parent = settings.projects_root.resolve()
    root = parent / "_backups"
    if root.is_symlink() or root.resolve() != root:
        raise HTTPException(409, "Invalid backup storage path.")
    return root


def archive_path(filename):
    root = backup_root()
    path = root / filename
    if path.parent != root or path.suffix != ".zip" or path.is_symlink() or path.resolve().parent != root:
        raise HTTPException(409, "Invalid backup storage path.")
    return path


def row_data(row):
    return {column.name: value.value if isinstance(value := getattr(row, column.name), Enum) else value
            for column in row.__table__.columns}


def project_data(db, project):
    key = project.id
    records = {m.Project.__tablename__: [row_data(project)]}
    for model in (m.Story, m.Scene, m.Character, m.MemoryFact, m.Asset, m.Job, m.ProductionRun,
                  m.Timeline, m.Feedback, m.ProjectCreativeBrief, m.ScenePlanTrainingExample):
        records[model.__tablename__] = [row_data(row) for row in db.scalars(select(model).where(model.project_id == key))]
    for model, column, parent in (
        (m.Chapter, m.Chapter.story_id, m.Story), (m.Shot, m.Shot.scene_id, m.Scene),
        (m.TimelineItem, m.TimelineItem.timeline_id, m.Timeline),
    ):
        records[model.__tablename__] = [row_data(row) for row in db.scalars(
            select(model).where(column.in_(select(parent.id).where(parent.project_id == key)))
        )]
    ids = {row["id"] for rows in records.values() for row in rows if "id" in row}
    if project.research_session_id:
        research = db.get(m.ResearchSession, project.research_session_id)
        if research:
            records[m.ResearchSession.__tablename__] = [row_data(research)]
            ids.add(research.id)
    brief = db.get(m.ProjectCreativeBrief, key)
    if brief:
        version = db.get(m.VideoProfileVersion, brief.version_id)
        if version:
            records[m.VideoProfileVersion.__tablename__] = [row_data(version)]
            profile = db.get(m.VideoProfile, version.profile_id)
            if profile:
                records[m.VideoProfile.__tablename__] = [row_data(profile)]
    records[m.AuditEvent.__tablename__] = [row_data(row) for row in db.scalars(
        select(m.AuditEvent).where(m.AuditEvent.entity_id.in_(ids))
    )]
    return records


def build_backup(db, project, reason="manual", label=None, *, item_id=None):
    return write_backup(db, project.id, project.name, project_data(db, project), reason, label, item_id=item_id)


def write_backup(db, project_id, project_name, records, reason, label=None, *, item_id=None):
    now = m.utcnow()
    key = str(uuid.uuid4())
    target = archive_path(f"{project_id}-{now:%Y%m%d-%H%M%S}-{key}.zip")
    target.parent.mkdir(parents=True, exist_ok=True)
    source = project_root(project_id)
    manifest = {
        "schema_version": 2, "project_id": project_id, "name": project_name,
        "created_at": now.isoformat(), "review_at": (now + RETENTION).isoformat(),
        "reason": reason, "item_label": label, "item_id": item_id,
        "assets": [{"id": a["id"], "type": a["asset_type"], "path": a["relative_path"],
                    "provider": a["provider"], "provenance": parse_provenance(a["provenance"])}
                   for a in records.get("assets", [])],
        "records": records,
    }
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        partial = Path(folder) / "snapshot.zip"
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in source.rglob("*"):
                relative = path.relative_to(source)
                if (path.is_file() and source in path.resolve().parents
                        and relative.as_posix() != MANIFEST):
                    archive.write(path, relative)
            archive.writestr(MANIFEST, json.dumps(manifest, default=str, ensure_ascii=False))
        partial.replace(target)
    item = m.ProjectBackup(id=key, project_id=project_id, project_name=project_name,
                           filename=target.name, reason=reason, item_label=label,
                           size_bytes=target.stat().st_size, created_at=now, review_at=now + RETENTION)
    db.add(item)
    return item


def require_idle(db, project_id):
    if db.scalar(select(m.Job.id).where(m.Job.project_id == project_id,
                 m.Job.status.in_([m.JobStatus.QUEUED, m.JobStatus.RUNNING])).limit(1)):
        raise HTTPException(409, "Finish or cancel this project's active jobs before deleting.")


@contextmanager
def retain_before_delete(db, project, reason, label, *, move_files=None, move_project=False, item_id=None):
    try:
        item = build_backup(db, project, reason, label, item_id=item_id)
    except OSError as exc:
        log.exception("Could not back up project %s before deleting", project.id)
        raise HTTPException(507, "Could not save the backup. The project data was not deleted.") from exc
    source = project_root(project.id)
    if move_project:
        paths = [source] if source.exists() else []
    else:
        paths = [path for path in (move_files or ()) if path.is_file() and source in path.parents]
    with remove_backed_up_paths(db, item, paths):
        yield


@contextmanager
def remove_backed_up_paths(db, item, paths):
    target = archive_path(item.filename)
    parking = target.parent / f".delete-staging-{item.id}"
    moved = []
    try:
        db.flush()
        for index, path in enumerate(paths):
            parking.mkdir(exist_ok=True)
            parked = parking / str(index)
            path.rename(parked)
            moved.append((path, parked))
        yield
        db.commit()
    except Exception:
        db.rollback()
        for path, parked in reversed(moved):
            parked.rename(path)
        if parking.exists():
            parking.rmdir()
        target.unlink(missing_ok=True)
        raise
    else:
        if parking.exists() and not parking.is_symlink() and parking.resolve().parent == target.parent:
            try:
                shutil.rmtree(parking)
            except OSError:
                log.exception("Could not clean up deletion staging for backup %s", item.id)


def is_scene_media(asset_type, relative_path, provenance, scene_id):
    return asset_type in {"audio", "subtitle", "scene_preview"} and (
        parse_provenance(provenance).get("scene_id") == scene_id
        or (asset_type == "subtitle" and Path(relative_path).stem == scene_id)
    )


def legacy_project_archives(directory, project_id, catalog_names):
    for path in directory.glob(f"{project_id}-*.zip"):
        if path.name in catalog_names or path.is_symlink():
            continue
        path = archive_path(path.name)
        try:
            with zipfile.ZipFile(path) as archive:
                manifest = json.loads(archive.read(MANIFEST))
        except (OSError, KeyError, ValueError, zipfile.BadZipFile):
            continue
        if isinstance(manifest, dict) and manifest.get("project_id") == project_id:
            yield path


def purge_project_storage(db, project_id, source, *, live=False):
    """Discard project files and backups, staging moves so failures can be rolled back."""
    parent = source.parent
    backup_dir = backup_root()
    parking = parent / f".project-purge-{uuid.uuid4().hex}"
    moved = []
    staged = False
    try:
        action = "project.purged" if live else "project.orphan_storage_purged"
        db.add(m.AuditEvent(action=action, entity_type="project", entity_id=project_id))
        db.flush()
        project = db.get(m.Project, project_id)
        if live:
            if project is None:
                raise HTTPException(404, "Project not found")
            require_idle(db, project_id)
        elif project is not None:
            raise HTTPException(409, "A live project now owns this folder.")
        catalog = db.scalars(select(m.ProjectBackup).where(m.ProjectBackup.project_id == project_id)).all()
        if any(not item.filename.startswith(f"{project_id}-") for item in catalog):
            raise HTTPException(409, "A catalog entry has an unexpected filename. Nothing was removed.")
        catalog_names = set(db.scalars(select(m.ProjectBackup.filename)))
        paths = {archive_path(item.filename) for item in catalog}
        paths.update(legacy_project_archives(backup_dir, project_id, catalog_names))
        parking.mkdir()
        staged = True
        sources = [source] if source.exists() or not live else []
        for index, path in enumerate([*sources, *sorted(path for path in paths if path.is_file())]):
            destination = parking / str(index)
            path.rename(destination)
            moved.append((path, destination))
        for item in catalog:
            db.delete(item)
        if project is not None:
            db.delete(project)
        db.commit()
    except Exception as exc:
        db.rollback()
        for original, destination in reversed(moved):
            destination.rename(original)
        if staged:
            parking.rmdir()
        if isinstance(exc, OSError):
            raise HTTPException(409, "The folder or a backup is in use. Close any files from it and try again.") from exc
        raise
    try:
        if parking.is_symlink() or parking.resolve().parent != parent:
            raise OSError("Unsafe deletion staging path")
        shutil.rmtree(parking)
    except OSError:
        log.exception("Could not fully purge project storage %s", project_id)
        return {"backups_removed": len(paths), "cleanup_pending": True}
    return {"backups_removed": len(paths), "cleanup_pending": False}
