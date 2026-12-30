import json

from app.api import drafts
from app.database.connection import SessionLocal
from app.database.models import Job, Project, ResearchSession
from app.inference.prompt_manager import story_prompt
from app.inference.providers.ollama import OllamaProvider


PROFILE = {"name": "Explainers", "guidelines": "Lead with a question",
           "references": [{"url": "https://example.com/video", "notes": "Short opening"}]}
BRIEF = {"topic": "Solar eclipses", "duration_seconds": 60}


def create_profile(client):
    return client.post("/api/v1/trainer/profiles", json=PROFILE).raise_for_status().json()


def test_profile_version_project_snapshot_and_export(client):
    profile = create_profile(client)
    first = profile["active_version_id"]
    preview = client.post(f"/api/v1/trainer/versions/{first}/preview", json=BRIEF).raise_for_status().json()
    assert "Lead with a question" in preview["prompt"] and "Short opening" in preview["prompt"]
    client.post(f"/api/v1/trainer/versions/{first}/examples",
                json={**BRIEF, "approved_prompt": "Open with a one-line question."}).raise_for_status()
    example = json.loads(client.get("/api/v1/trainer/examples.jsonl").raise_for_status().text)
    assert "Solar eclipses" in example["prompt"] and example["completion"] == "Open with a one-line question."
    project = client.post("/api/v1/projects", json={
        "name": "Science", "story_title": "Solar eclipses", "profile_version_id": first,
        "production_prompt": "Open with a one-line question.",
    }).raise_for_status().json()
    edited = client.put(f"/api/v1/trainer/profiles/{profile['id']}",
                        json={**PROFILE, "guidelines": "Open with the result"}).raise_for_status().json()
    assert len(edited["versions"]) == 2 and edited["active_version_id"] != first
    with SessionLocal() as db:
        saved = db.get(Project, project["id"])
        assert saved.creative_brief.version_id == first
        assert "Open with a one-line question." in story_prompt(saved, saved.stories[0], "outline", "", [])
    restored = client.post(f"/api/v1/trainer/versions/{first}/activate").raise_for_status().json()
    assert restored["active_version_id"] == first
    assert client.delete(f"/api/v1/projects/{project['id']}").status_code == 204


def test_compare_runs_same_script_and_scores_validity(client, monkeypatch):
    profile = create_profile(client)
    updated = client.put(f"/api/v1/trainer/profiles/{profile['id']}",
                         json={**PROFILE, "guidelines": "Open with the result"}).json()
    calls = []

    async def generate(self, prompt):
        calls.append(prompt)
        if len(calls) == 2:
            return "invalid JSON"
        return json.dumps({"chapters": [{"title": "Opening", "scenes": [{
            "title": "Eclipse", "description": "The moon moves across the sun", "estimated_duration_seconds": 30,
            "shots": [{"description": "Moon shadow", "visual_prompt": "Wide sky shot", "duration_seconds": 30}],
        }]}]})

    monkeypatch.setattr(OllamaProvider, "generate", generate)
    response = client.post("/api/v1/trainer/compare", json={
        **BRIEF, "left_version_id": profile["active_version_id"], "right_version_id": updated["active_version_id"],
        "script": "The moon moves across the sun.",
    }).raise_for_status().json()
    assert response[0]["valid_json"] and response[0]["duration_error_seconds"] == 30
    assert not response[1]["valid_json"]
    assert all("The moon moves across the sun." in call for call in calls)
    assert "Lead with a question" in calls[0] and "Open with the result" in calls[1]


def test_suggested_guidelines_require_review_before_saving(client, monkeypatch):
    profile = create_profile(client)

    async def generate(self, prompt):
        assert "Open with a question at 0:04" in prompt
        return "Open with a concise question."

    monkeypatch.setattr(OllamaProvider, "generate", generate)
    result = client.post("/api/v1/trainer/extract-guidelines", json={
        "observations": "Open with a question at 0:04",
    }).raise_for_status().json()
    assert result["guidelines"] == "Open with a concise question."
    assert client.get("/api/v1/trainer/profiles").json()[0]["versions"] == profile["versions"]


def test_preflight_and_quick_draft_option(client, monkeypatch):
    monkeypatch.setattr(drafts.shutil, "which", lambda name: name)
    project = client.post("/api/v1/projects", json={"name": "Preflight", "story_title": "Demo"}).json()
    project_id = project["id"]
    scene_id = client.post(f"/api/v1/projects/{project_id}/scenes", json={"title": "Opening"}).json()["id"]
    for position in (1, 2):
        client.post(f"/api/v1/scenes/{scene_id}/shots", json={
            "position": position, "description": "Shot", "visual_prompt": "The same skyline", "duration_seconds": 32,
        }).raise_for_status()
    report = client.get(f"/api/v1/production/projects/{project_id}/quality-report").raise_for_status().json()
    assert report["planned_seconds"] == 64 and report["missing_visuals"] == 2
    assert any("repeated" in item["message"] and item["shot_id"] for item in report["issues"])
    assert any("narration" in item["message"] for item in report["issues"])
    story = client.post(f"/api/v1/projects/{project_id}/stories", json={"title": "Story", "content": "Script"}).json()
    endpoint = f"/api/v1/stories/{story['id']}"
    client.patch(endpoint, json={"approved": True}).raise_for_status()
    job_id = client.post(f"{endpoint}/draft", json={"placeholders_only": True}).raise_for_status().json()["job_id"]
    assert client.get(f"{endpoint}/draft").json()["job_id"] == job_id
    with SessionLocal() as db:
        assert json.loads(db.get(Job, job_id).payload)["placeholders_only"] is True


def test_research_projects_can_pin_profile(client):
    profile = create_profile(client)
    session = client.post("/api/v1/research", json={"topic": "Solar eclipses"}).raise_for_status().json()
    with SessionLocal() as db:
        item = db.get(ResearchSession, session["id"])
        item.status = "complete"
        item.report = json.dumps({"ideas": [{"id": "idea-1", "title": "What causes an eclipse?"}]})
        db.commit()
    project = client.post(f"/api/v1/research/{session['id']}/projects", json={
        "idea_ids": ["idea-1"], "profile_version_id": profile["active_version_id"],
    }).raise_for_status().json()[0]
    with SessionLocal() as db:
        saved = db.get(Project, project["id"])
        assert saved.creative_brief.version_id == profile["active_version_id"]
        assert "What causes an eclipse?" in saved.creative_brief.prompt
