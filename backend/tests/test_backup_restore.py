from pathlib import Path

from app.core.config import settings
from app.database.connection import SessionLocal
from app.database.models import Project
from app.production.backups import build_backup


def create_project(client, title):
    return client.post("/api/v1/projects", json={
        "name": title, "story_title": title,
    }).raise_for_status().json()["id"]


def scene_with_asset(client, root: Path, project, title, filename):
    scene = client.post(f"/api/v1/projects/{project}/scenes", json={
        "title": title, "description": f"Description of {title}",
    }).raise_for_status().json()["id"]
    shot = client.post(f"/api/v1/scenes/{scene}/shots", json={"description": title}).raise_for_status().json()["id"]
    relative = f"images/{filename}"
    (root / project / relative).write_bytes(title.encode())
    asset = client.post(f"/api/v1/shots/{shot}/assets", json={
        "asset_type": "image", "relative_path": relative,
    }).raise_for_status().json()["id"]
    return scene, shot, asset


def endpoint_for_backup(client, project, scope):
    listing = client.get("/api/v1/backups", params={"project_id": project}).raise_for_status().json()
    backup = next(entry for entry in listing if entry["restore_scope"] == scope)
    return f"/api/v1/backups/{backup['id']}"


def test_restore_project_recovers_records_files_and_leaves_archive(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "projects_root", tmp_path)
    project = create_project(client, "Restore full project")
    base = f"/api/v1/projects/{project}"
    story = client.post(f"{base}/stories", json={"title": "Script title", "content": "Saved script"}).raise_for_status().json()
    chapter = client.post(f"/api/v1/stories/{story['id']}/chapters", json={
        "title": "Opening", "content": "Saved chapter",
    }).raise_for_status().json()
    scene, shot, asset = scene_with_asset(client, tmp_path, project, "First scene", "frame.png")
    timeline = client.post("/api/v1/timelines", json={"project_id": project, "name": "Saved timeline"}).raise_for_status().json()
    clip = client.post(f"/api/v1/timelines/{timeline['id']}/items", json={
        "asset_id": asset, "position": 1, "track": "video",
    }).raise_for_status().json()["items"][0]
    assert client.delete(base).status_code == 204
    endpoint = endpoint_for_backup(client, project, "project")
    assert client.post(f"{endpoint}/restore", json={"scope": "project"}).raise_for_status().json()["project_id"] == project
    assert client.get(base).json()["name"] == "Restore full project"
    assert client.get(f"/api/v1/stories/{story['id']}").json()["content"] == "Saved script"
    assert client.get(f"/api/v1/stories/{story['id']}/chapters").json()[0]["id"] == chapter["id"]
    assert client.get(f"/api/v1/scenes/{scene}/shots").json()[0]["id"] == shot
    assert client.get(f"/api/v1/assets/{asset}/content").content == b"First scene"
    assert client.get(f"/api/v1/timelines/projects/{project}").json()[0]["items"] == [clip]
    assert client.get(f"{endpoint}/download").status_code == 200
    assert client.post(f"{endpoint}/restore", json={"scope": "project"}).status_code == 409


def test_restore_scene_preserves_other_live_work_and_timeline(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "projects_root", tmp_path)
    project = create_project(client, "Restore one scene")
    scene, shot, asset = scene_with_asset(client, tmp_path, project, "Deleted scene", "deleted.png")
    kept, _, _ = scene_with_asset(client, tmp_path, project, "Kept scene", "kept.png")
    timeline = client.post("/api/v1/timelines", json={"project_id": project, "name": "Edit"}).raise_for_status().json()
    clip = client.post(f"/api/v1/timelines/{timeline['id']}/items", json={
        "asset_id": asset, "position": 1, "track": "video",
    }).raise_for_status().json()["items"][0]
    assert client.delete(f"/api/v1/scenes/{scene}").status_code == 204
    client.patch(f"/api/v1/scenes/{kept}", json={"description": "Edited after deletion"}).raise_for_status()
    endpoint = endpoint_for_backup(client, project, "scene")
    result = client.post(f"{endpoint}/restore", json={"scope": "scene"}).raise_for_status().json()
    assert result["scene_id"] == scene
    scenes = {item["id"]: item for item in client.get(f"/api/v1/projects/{project}/scenes").json()}
    assert scenes[kept]["description"] == "Edited after deletion"
    assert scenes[scene]["title"] == "Deleted scene"
    assert client.get(f"/api/v1/scenes/{scene}/shots").json()[0]["id"] == shot
    assert client.get(f"/api/v1/assets/{asset}/content").content == b"Deleted scene"
    assert client.get(f"/api/v1/timelines/projects/{project}").json()[0]["items"] == [clip]
    assert client.post(f"{endpoint}/restore", json={"scope": "scene"}).status_code == 409


def test_restore_conflicting_media_leaves_live_project_untouched(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "projects_root", tmp_path)
    project = create_project(client, "File conflict")
    scene, _, asset = scene_with_asset(client, tmp_path, project, "Original scene", "shared.png")
    assert client.delete(f"/api/v1/scenes/{scene}").status_code == 204
    _, _, replacement = scene_with_asset(client, tmp_path, project, "New content", "shared.png")
    endpoint = endpoint_for_backup(client, project, "scene")
    assert client.post(f"{endpoint}/restore", json={"scope": "scene"}).status_code == 409
    assert client.get(f"/api/v1/assets/{replacement}/content").content == b"New content"
    assert client.get(f"/api/v1/assets/{asset}/content").status_code == 404
    assert all(item["id"] != scene for item in client.get(f"/api/v1/projects/{project}/scenes").json())
    assert client.get(f"{endpoint}/download").status_code == 200


def test_restore_older_scene_backup_skips_a_timeline_edited_since_deletion(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "projects_root", tmp_path)
    project = create_project(client, "Older snapshot")
    scene, _, asset = scene_with_asset(client, tmp_path, project, "Unique scene", "scene.png")
    _, _, other = scene_with_asset(client, tmp_path, project, "Other scene", "other.png")
    timeline = client.post("/api/v1/timelines", json={"project_id": project, "name": "Edit"}).raise_for_status().json()
    items = f"/api/v1/timelines/{timeline['id']}/items"
    client.post(items, json={"asset_id": asset, "position": 1, "track": "video"}).raise_for_status()
    with SessionLocal() as db:
        older = build_backup(db, db.get(Project, project), "scene deleted", "Unique scene")
        db.commit()
        backup_id = older.id
    client.delete(f"/api/v1/scenes/{scene}").raise_for_status()
    edited = client.post(items, json={"asset_id": other, "position": 1, "track": "video"}).raise_for_status().json()
    result = client.post(f"/api/v1/backups/{backup_id}/restore", json={"scope": "scene"}).raise_for_status().json()
    assert result["scene_id"] == scene and any("timelines changed" in msg for msg in result["messages"])
    assert client.get(f"/api/v1/timelines/projects/{project}").json()[0]["items"] == edited["items"]
    assert client.get(f"/api/v1/assets/{asset}/content").content == b"Unique scene"
