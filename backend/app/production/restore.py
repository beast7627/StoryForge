import filecmp
import json
import os
import shutil
import tempfile
import zipfile
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path, PureWindowsPath

from fastapi import HTTPException
from sqlalchemy import DateTime, Enum, select
from sqlalchemy.exc import IntegrityError

from app.database import models as m
from app.production.backups import MANIFEST, is_scene_media, project_root, require_idle, row_data


def fail(message):
    raise HTTPException(409, message)


def relative_file(name):
    parts = name.split("/")
    if ("\\" in name or ":" in name or any(
        not part or part in {".", ".."} or part.endswith((" ", "."))
        or PureWindowsPath(part).is_reserved() for part in parts
    )):
        fail("The backup contains an unsafe file path.")
    return Path(*parts)


def insert_row(db, model, row):
    clean = {}
    for column in model.__table__.columns:
        if column.name not in row:
            continue
        value = row[column.name]
        if value is not None and isinstance(column.type, DateTime):
            value = datetime.fromisoformat(value)
        elif value is not None and isinstance(column.type, Enum):
            value = column.type.enum_class(value)
        clean[column.name] = value
    db.execute(model.__table__.insert().values(**clean))


def project_records(db, records, project_id):
    for model in (m.ResearchSession, m.VideoProfile, m.VideoProfileVersion, m.Project, m.Story,
                  m.Chapter, m.Scene, m.Shot, m.Asset, m.Timeline, m.TimelineItem, m.Character,
                  m.MemoryFact, m.Job, m.ProductionRun, m.Feedback, m.ProjectCreativeBrief,
                  m.ScenePlanTrainingExample, m.AuditEvent):
        for archived in records.get(model.__tablename__, []):
            row = dict(archived)
            if "project_id" in row and row["project_id"] != project_id:
                fail("The backup contains records belonging to another project.")
            if model in (m.ResearchSession, m.VideoProfile, m.VideoProfileVersion, m.AuditEvent) and db.get(model, row["id"]):
                continue
            if model is m.ResearchSession and row["status"] in {"queued", "researching"}:
                row.update(status="complete" if json.loads(row["report"] or "{}") else "draft", error="")
            if model is m.Job and row["status"] in {"queued", "running"}:
                row.update(status="cancelled", cancel_requested=True, worker_id=None,
                           heartbeat_at=None, message="Interrupted by project restore")
            insert_row(db, model, row)


def restored_scene_records(db, records, project_id, scene, messages):
    scene = dict(scene)
    if scene["project_id"] != project_id:
        fail("This scene does not belong to the backed-up project.")
    if db.get(m.Scene, scene["id"]):
        fail("A scene with this ID already exists.")
    chapter = db.get(m.Chapter, scene.get("chapter_id")) if scene.get("chapter_id") else None
    if scene.get("chapter_id") and (not chapter or chapter.story.project_id != project_id):
        scene["chapter_id"] = None
        messages.append("The original chapter is unavailable. The scene was restored without a chapter.")
    positions = db.scalars(select(m.Scene.position).where(m.Scene.project_id == project_id)).all()
    if scene["position"] in positions:
        scene["position"] = max(positions) + 1
        messages.append("The original scene position was occupied, so the scene was added at the end.")
    shots = [row for row in records.get("shots", []) if row["scene_id"] == scene["id"]]
    shot_ids = {row["id"] for row in shots}
    assets = [
        row for row in records.get("assets", []) if row["project_id"] == project_id and (
            row["shot_id"] in shot_ids or
            is_scene_media(row["asset_type"], row["relative_path"], row["provenance"], scene["id"])
        )
    ]
    insert_row(db, m.Scene, scene)
    for row in shots:
        insert_row(db, m.Shot, row)
    for row in assets:
        insert_row(db, m.Asset, row)

    asset_ids = {row["id"] for row in assets}
    timeline_items = records.get("timeline_items", [])
    timeline_ids = {row["timeline_id"] for row in timeline_items if row["asset_id"] in asset_ids}
    skipped = 0
    for timeline_id in timeline_ids:
        saved = [row for row in timeline_items if row["timeline_id"] == timeline_id]
        timeline = db.get(m.Timeline, timeline_id)
        restored = [row for row in saved if row["asset_id"] in asset_ids]
        previous = {row["id"]: row for row in saved if row["asset_id"] not in asset_ids}
        if (not timeline or timeline.project_id != project_id
                or {item.id: row_data(item) for item in timeline.items} != previous):
            skipped += len(restored)
            continue
        for row in restored:
            insert_row(db, m.TimelineItem, row)
    if skipped:
        messages.append(f"{skipped} timeline entries were skipped because their timelines changed. The scene and media were restored.")
    return assets


@contextmanager
def install_files(staging, root, *, new_project):
    files = []
    directories = []

    def ensure_directory(path):
        if path == root:
            if new_project:
                path.mkdir()
                directories.append(path)
            return
        if path.is_dir():
            if path.resolve() != path:
                fail("A restore path points outside the project.")
            return
        if path.parent != root:
            ensure_directory(path.parent)
        path.mkdir()
        directories.append(path)

    try:
        if new_project:
            ensure_directory(root)
        for source in staging.rglob("*"):
            if not source.is_file():
                continue
            target = root / source.relative_to(staging)
            if target.resolve() != target or root not in target.parents:
                fail("A restore path points outside the project.")
            if target.exists():
                if not target.is_file() or not filecmp.cmp(source, target, shallow=False):
                    fail(f"Restoring would overwrite {target.relative_to(root).as_posix()}.")
                continue
            if target.parent != root:
                ensure_directory(target.parent)
            try:
                os.link(source, target)
                files.append(target)
            except OSError:
                with target.open("xb") as output:
                    files.append(target)
                    with source.open("rb") as original:
                        shutil.copyfileobj(original, output)
        yield
    except Exception:
        for file in reversed(files):
            file.unlink(missing_ok=True)
        for directory in reversed(directories):
            try:
                directory.rmdir()
            except OSError:
                # Another operation may have added a file. Leave it intact.
                pass
        raise


def extract_files(archive, staging, paths=None):
    for entry in archive.infolist():
        if entry.is_dir() or entry.filename == MANIFEST or (paths is not None and entry.filename not in paths):
            continue
        target = staging / relative_file(entry.filename)
        target.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(entry) as source, target.open("xb") as destination:
            shutil.copyfileobj(source, destination)


def archived_scene(db, backup, manifest):
    scenes = manifest["records"].get("scenes", [])
    item_id = manifest.get("item_id")
    if item_id:
        matches = [scene for scene in scenes if scene["id"] == item_id]
    else:
        matches = [scene for scene in scenes if scene["title"] == backup.item_label
                   and not db.get(m.Scene, scene["id"])]
    if len(matches) != 1:
        fail("This backup does not identify a single deleted scene, or the scene is already restored.")
    return matches[0]


def restore_backup(db, backup, path, scope):
    project_id = backup.project_id
    root = project_root(project_id)
    messages = []
    existing = db.get(m.Project, project_id)
    if scope == "project" and (existing or root.exists()):
        fail("This project or its storage folder already exists. Restore will not overwrite it.")
    if scope == "scene":
        if backup.reason != "scene deleted" or not existing or not root.is_dir():
            fail("Scene restore needs a scene-deletion backup and its original live project.")
        require_idle(db, project_id)
    try:
        with zipfile.ZipFile(path) as archive, tempfile.TemporaryDirectory(dir=root.parent) as temp:
            manifest = json.loads(archive.read(MANIFEST))
            records = manifest.get("records")
            if not records or manifest.get("project_id") != project_id or [
                row["id"] for row in records.get("projects", [])
            ] != [project_id]:
                fail("This backup does not contain restorable project records.")
            scene_id = None
            if scope == "scene":
                scene = archived_scene(db, backup, manifest)
                scene_id = scene["id"]
                assets = restored_scene_records(db, records, project_id, scene, messages)
                paths = {relative_file(asset["relative_path"].replace("\\", "/")).as_posix() for asset in assets}
                extract_files(archive, Path(temp), paths)
                missing = paths.difference(archive.namelist())
                if missing:
                    messages.append(f"{len(missing)} media files were already missing when the backup was made.")
            else:
                project_records(db, records, project_id)
                extract_files(archive, Path(temp))
            with install_files(Path(temp), root, new_project=scope == "project"):
                db.add(m.AuditEvent(action=f"{scope}.restored", entity_type=scope,
                                    entity_id=scene_id or project_id, detail=backup.id))
                db.commit()
    except (IntegrityError, KeyError, ValueError, TypeError, zipfile.BadZipFile) as exc:
        db.rollback()
        raise HTTPException(409, "The backup is damaged or conflicts with current records.") from exc
    except (HTTPException, OSError) as exc:
        db.rollback()
        if isinstance(exc, HTTPException):
            raise
        raise HTTPException(409, "Restore could not write the project files. Check available disk space and file access.") from exc
    return {"project_id": project_id, "scene_id": scene_id, "messages": messages}
