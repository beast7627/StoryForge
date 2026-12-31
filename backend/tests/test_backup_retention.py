import io
import json
import zipfile
from datetime import datetime, timedelta, timezone

from app.api import backups as backup_api
from app.core.config import settings
from app.database import models
from app.production import backups


def project(client):
    return client.post("/api/v1/projects", json={
        "name": "Backup test", "story_title": "Saved story",
    }).raise_for_status().json()["id"]


def test_deleted_project_removes_live_files_and_keeps_full_backup(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "projects_root", tmp_path)
    key = project(client)
    base = f"/api/v1/projects/{key}"
    story = client.post(f"{base}/stories", json={"title": "Story", "content": "The full script."}).raise_for_status().json()
    client.post(f"/api/v1/stories/{story['id']}/chapters", json={"title": "Opening", "content": "Chapter text"}).raise_for_status()
    (tmp_path / key / "videos" / "clip.mp4").write_bytes(b"original media")
    assert client.delete(base).status_code == 204
    assert client.get(base).status_code == 404
    assert not (tmp_path / key).exists()
    listing = client.get("/api/v1/backups").raise_for_status().json()
    assert len(listing) == 1 and listing[0]["reason"] == "project deleted"
    endpoint = f"/api/v1/backups/{listing[0]['id']}"
    response = client.get(f"{endpoint}/download").raise_for_status()
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.read("videos/clip.mp4") == b"original media"
        data = json.loads(archive.read(backups.MANIFEST))
        assert data["records"]["stories"][0]["content"] == "The full script."
        assert data["records"]["chapters"][0]["content"] == "Chapter text"
    assert client.get(f"{endpoint}/manifest").json()["project_id"] == key


def test_review_reminder_and_explicit_deletion_before_review(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "projects_root", tmp_path)
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(models, "utcnow", lambda: start)
    monkeypatch.setattr(backup_api, "utcnow", lambda: start)
    key = project(client)
    first, second = [client.post(f"/api/v1/backups/projects/{key}").raise_for_status().json() for _ in range(2)]
    endpoint = f"/api/v1/backups/{first['id']}"
    assert first["can_delete"]
    assert client.request("DELETE", endpoint, json={"confirm": False}).status_code == 409
    assert client.request("DELETE", endpoint, json={"confirm": True}).status_code == 204
    assert not (tmp_path / "_backups" / first["backup"]).exists()
    assert client.get(f"/api/v1/projects/{key}").status_code == 200
    first = client.post(f"/api/v1/backups/projects/{key}").raise_for_status().json()
    endpoint = f"/api/v1/backups/{first['id']}"
    assert client.post(f"{endpoint}/keep").status_code == 409
    assert client.get("/api/v1/backups/review-due").json() == {"count": 0}
    monkeypatch.setattr(backup_api, "utcnow", lambda: start + timedelta(days=30))
    assert client.get("/api/v1/backups/review-due").json() == {"count": 2}
    assert client.post(f"{endpoint}/keep").raise_for_status().json()["kept"]
    assert client.get("/api/v1/backups/review-due").json() == {"count": 1}
    target = f"/api/v1/backups/{second['id']}"
    assert client.request("DELETE", target, json={"confirm": False}).status_code == 409
    assert client.request("DELETE", target, json={"confirm": True}).status_code == 204
    assert client.get("/api/v1/backups/review-due").json() == {"count": 0}
    assert client.get(f"{endpoint}/download").status_code == 200
    assert not (tmp_path / "_backups" / second["backup"]).exists()


def test_purge_live_project_only_removes_its_own_backups(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "projects_root", tmp_path)
    key, other = project(client), project(client)
    owned, unrelated = [client.post(f"/api/v1/backups/projects/{value}").raise_for_status().json()
                        for value in (key, other)]
    base = f"/api/v1/projects/{key}"
    assert client.post(f"{base}/purge").status_code == 409
    assert client.get(base).status_code == 200
    result = client.post(f"{base}/purge?confirm=true").raise_for_status().json()
    assert result == {"backups_removed": 1, "cleanup_pending": False}
    assert client.get(base).status_code == 404
    assert not (tmp_path / key).exists()
    assert not (tmp_path / "_backups" / owned["backup"]).exists()
    assert (tmp_path / "_backups" / unrelated["backup"]).is_file()
    assert [item["id"] for item in client.get("/api/v1/backups").json()] == [unrelated["id"]]


def test_failed_backup_does_not_delete_project(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "projects_root", tmp_path)
    key = project(client)

    def fail(*args, **kwargs):
        raise OSError("No disk space")

    monkeypatch.setattr(backups, "build_backup", fail)
    assert client.delete(f"/api/v1/projects/{key}").status_code == 507
    assert client.get(f"/api/v1/projects/{key}").status_code == 200
    assert (tmp_path / key).is_dir()


def test_character_and_memory_deletions_have_recoverable_snapshots(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "projects_root", tmp_path)
    key = project(client)
    base = f"/api/v1/projects/{key}"
    character = client.post(f"{base}/characters", json={"name": "Mira"}).raise_for_status().json()
    fact = client.post(f"{base}/memory", json={
        "category": "canon", "subject": "Signal", "fact": "It repeats.",
    }).raise_for_status().json()
    for path, reason, table, item in [
        ("characters", "character deleted", "characters", character),
        ("memory", "memory fact deleted", "memory_facts", fact),
    ]:
        assert client.delete(f"/api/v1/{path}/{item['id']}").status_code == 204
        entry = next(row for row in client.get("/api/v1/backups").json() if row["reason"] == reason)
        data = client.get(f"/api/v1/backups/{entry['id']}/manifest").raise_for_status().json()
        assert item["id"] in {row["id"] for row in data["records"][table]}
        assert not client.get(f"{base}/{path}").raise_for_status().json()


def test_scene_files_removed_from_live_storage_without_removing_shared_files(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "projects_root", tmp_path)
    key = project(client)
    base = f"/api/v1/projects/{key}"
    first, second = [client.post(f"{base}/scenes", json={"title": title}).raise_for_status().json()["id"]
                     for title in ("Deleted", "Kept")]
    shots = [client.post(f"/api/v1/scenes/{scene}/shots", json={"description": "Shot"}).raise_for_status().json()["id"]
             for scene in (first, second)]
    root = tmp_path / key / "images"
    (root / "shared.png").write_bytes(b"shared")
    (root / "removed.png").write_bytes(b"removed")
    for shot, paths in zip(shots, [("shared.png", "removed.png"), ("shared.png",)]):
        for filename in paths:
            client.post(f"/api/v1/shots/{shot}/assets", json={
                "asset_type": "image", "relative_path": f"images/{filename}",
            }).raise_for_status()
    assert client.delete(f"/api/v1/scenes/{first}").status_code == 204
    assert (root / "shared.png").exists() and not (root / "removed.png").exists()
    record = client.get("/api/v1/backups").json()[0]
    assert record["reason"] == "scene deleted"
    archive = client.get(f"/api/v1/backups/{record['id']}/download").raise_for_status()
    with zipfile.ZipFile(io.BytesIO(archive.content)) as data:
        assert data.read("images/removed.png") == b"removed"
