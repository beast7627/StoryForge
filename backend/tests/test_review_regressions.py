from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.database.connection import SessionLocal
from app.database.models import Job, ResearchSession
from app.production.timeline import visual_filters


def create_project(client):
    response = client.post("/api/v1/projects", json={"name": "Review", "story_title": "Review"})
    return response.raise_for_status().json()["id"]


def test_adjacent_fractional_clips_share_rounded_boundaries():
    clips = [
        (SimpleNamespace(start_seconds=i * 0.12, duration_seconds=0.12, transition="cut"), None, None)
        for i in range(6)
    ]
    filters, duration = visual_filters(clips, 64, 64, 24)
    assert len(filters) == 7
    assert duration == 17 / 24
    clips[-1][0].start_seconds -= 0.01
    with pytest.raises(ValueError, match="overlap"):
        visual_filters(clips, 64, 64, 24)


@pytest.mark.parametrize("previous_report", ["{}", '{"ideas":[{"id":"previous"}]}'])
def test_cancel_queued_research_allows_run_again(client, monkeypatch, previous_report):
    monkeypatch.setattr(settings, "gemini_api_key", "offline-test")
    session_id = client.post("/api/v1/research", json={"topic": "Cancellation test"}).raise_for_status().json()["id"]
    endpoint = f"/api/v1/research/{session_id}"
    with SessionLocal() as db:
        db.get(ResearchSession, session_id).report = previous_report
        db.commit()
    client.post(f"{endpoint}/run").raise_for_status()
    with SessionLocal() as db:
        job_id = db.scalar(select(Job.id).where(Job.job_type == "research.generate"))
    assert client.post(f"/api/v1/jobs/{job_id}/cancel").raise_for_status().json()["status"] == "cancelled"
    session = client.get(endpoint).raise_for_status().json()
    assert session["status"] == ("draft" if previous_report == "{}" else "complete")
    assert client.post(f"{endpoint}/run").status_code == 202
    assert client.post(f"/api/v1/jobs/{job_id}/retry").status_code == 409


def test_delete_scene_removes_only_its_timeline_items(client):
    project_id = create_project(client)
    timeline_id = client.post("/api/v1/timelines", json={
        "project_id": project_id, "name": "Timeline",
    }).raise_for_status().json()["id"]
    scenes = []
    for position in (1, 2):
        scene = client.post(f"/api/v1/projects/{project_id}/scenes", json={
            "title": f"Scene {position}", "position": position,
        }).raise_for_status().json()
        shot = client.post(f"/api/v1/scenes/{scene['id']}/shots", json={
            "description": "Shot",
        }).raise_for_status().json()
        asset = client.post(f"/api/v1/shots/{shot['id']}/assets", json={
            "asset_type": "image", "relative_path": f"images/{position}.png",
        }).raise_for_status().json()
        client.post(f"/api/v1/timelines/{timeline_id}/items", json={
            "asset_id": asset["id"], "position": position, "track": "video",
        }).raise_for_status()
        scenes.append((scene["id"], asset["id"]))
    assert client.delete(f"/api/v1/scenes/{scenes[0][0]}").status_code == 204
    timeline = client.get(f"/api/v1/timelines/projects/{project_id}").raise_for_status().json()[0]
    assert [item["asset_id"] for item in timeline["items"]] == [scenes[1][1]]
    assert [scene["id"] for scene in client.get(f"/api/v1/projects/{project_id}/scenes").json()] == [scenes[1][0]]


def test_project_patch_rejects_explicit_null_but_allows_omitted_fields(client):
    project_id = create_project(client)
    endpoint = f"/api/v1/projects/{project_id}"
    for field in ("name", "description", "status"):
        response = client.patch(endpoint, json={field: None})
        assert response.status_code == 422
        assert response.json()["detail"][0]["loc"] == ["body", field]
    result = client.patch(endpoint, json={"description": "Updated description"}).raise_for_status().json()
    assert result["name"] == "Review" and result["description"] == "Updated description"
