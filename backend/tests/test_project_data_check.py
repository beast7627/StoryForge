from uuid import uuid4

from app.core.config import settings
from app.database.connection import SessionLocal
from app.database.models import AuditEvent


def create_project(client, name):
    return client.post("/api/v1/projects", json={"name": name, "story_title": name}).raise_for_status().json()


def test_check_reports_one_live_project_and_two_legacy_folders(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "projects_root", tmp_path)
    live = create_project(client, "Live project")
    orphan_ids = [str(uuid4()) for _ in range(2)]
    for key in orphan_ids:
        (tmp_path / key).mkdir()
    (tmp_path / "_backups").mkdir()
    with SessionLocal() as db:
        db.add(AuditEvent(action="project.deleted", entity_type="project", entity_id=orphan_ids[0], detail="Deleted project"))
        db.commit()
    result = client.post("/api/v1/projects/data-check", json={"displayed_projects": [live]}).raise_for_status().json()
    assert result["frontend_count"] == result["backend_count"] == 1
    assert result["storage_folder_count"] == 3 and result["issue_count"] == 2
    assert result["both"][0]["id"] == live["id"]
    assert not result["backend_only"] and not result["frontend_only"]
    orphans = {row["id"]: row["name"] for row in result["orphan_folders"]}
    assert set(orphans) == set(orphan_ids) and orphans[orphan_ids[0]] == "Deleted project"


def test_check_reports_records_visible_on_only_one_side_and_metadata_differences(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "projects_root", tmp_path)
    matched = create_project(client, "Actual name")
    missing = create_project(client, "Backend only")
    extra = {"id": str(uuid4()), "name": "Old browser item", "status": "draft"}
    response = client.post("/api/v1/projects/data-check", json={
        "displayed_projects": [{**matched, "name": "Old name"}, extra, extra],
    }).raise_for_status().json()
    assert [row["id"] for row in response["backend_only"]] == [missing["id"]]
    assert response["frontend_only"] == [extra]
    assert response["metadata_differences"][0]["backend"]["name"] == "Actual name"
    assert response["duplicate_frontend_ids"] == [extra["id"]]


def test_remove_orphan_requires_confirmation_and_preserves_files_in_backup(client, monkeypatch, tmp_path):
    import io
    import zipfile

    monkeypatch.setattr(settings, "projects_root", tmp_path)
    live = create_project(client, "Do not remove")
    folder = str(uuid4())
    (tmp_path / folder).mkdir()
    (tmp_path / folder / "notes.txt").write_text("saved orphan data", encoding="utf-8")
    prefix = "/api/v1/projects/data-check/orphan-folders"
    assert client.post(f"{prefix}/{live['id']}/remove", json={"confirm": True}).status_code == 409
    assert client.post(f"{prefix}/{folder}/remove", json={"confirm": False}).status_code == 422
    assert (tmp_path / folder).is_dir()
    result = client.post(f"{prefix}/{folder}/remove", json={"confirm": True}).raise_for_status().json()
    assert not (tmp_path / folder).exists()
    data = client.get(f"/api/v1/backups/{result['backup_id']}/download").raise_for_status().content
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert archive.read("notes.txt") == b"saved orphan data"
    entry = client.get("/api/v1/backups", params={"project_id": folder}).json()[0]
    assert entry["reason"] == "orphan storage removed" and entry["restore_scope"] is None
    assert client.get(f"/api/v1/projects/{live['id']}").status_code == 200


def test_purge_orphan_removes_only_its_folder_and_backups(client, monkeypatch, tmp_path):
    import json
    import zipfile

    from app.production.backups import MANIFEST, write_backup

    monkeypatch.setattr(settings, "projects_root", tmp_path)
    live = create_project(client, "Keep me")
    folder = str(uuid4())
    source = tmp_path / folder
    source.mkdir()
    (source / "notes.txt").write_text("orphan data", encoding="utf-8")
    with SessionLocal() as db:
        item = write_backup(db, folder, "Orphan", {}, "fixture")
        db.commit()
        backup_id = item.id
    existing = client.post(f"/api/v1/backups/projects/{live['id']}").raise_for_status().json()
    backup_dir = tmp_path / "_backups"
    legacy = backup_dir / f"{folder}-legacy.zip"
    other = backup_dir / f"{folder}-unrelated.zip"
    for path, owner in [(legacy, folder), (other, live["id"])]:
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(MANIFEST, json.dumps({"project_id": owner}))
    endpoint = f"/api/v1/projects/data-check/orphan-folders/{folder}/purge"
    assert client.post(endpoint, json={"confirm": False}).status_code == 422
    assert client.post(f"/api/v1/projects/data-check/orphan-folders/{live['id']}/purge", json={"confirm": True}).status_code == 409
    assert client.get(f"/api/v1/backups/{backup_id}/download").status_code == 200
    result = client.post(endpoint, json={"confirm": True}).raise_for_status().json()
    assert result == {"backups_removed": 2, "cleanup_pending": False}
    assert not source.exists() and not legacy.exists() and other.exists()
    assert client.get(f"/api/v1/backups/{backup_id}/download").status_code == 404
    assert client.get(f"/api/v1/backups/{existing['id']}/download").status_code == 200
    assert {path.name for path in backup_dir.glob("*.zip")} == {existing["backup"], other.name}
