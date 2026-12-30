def sample_project():
    return {"name": "The Glass Horizon", "story_title": "The Glass Horizon", "description": "An original science-fantasy test story."}


def test_health(client):
    response = client.get("/api/v1/system/health")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


def test_project_persistence_and_dashboard(client):
    created = client.post("/api/v1/projects", json=sample_project())
    assert created.status_code == 201
    project_id = created.json()["id"]
    assert client.get(f"/api/v1/projects/{project_id}").json()["story_title"] == "The Glass Horizon"
    summary = client.get("/api/v1/dashboard/summary").json()
    assert summary["projects"]["total"] == 1
    assert summary["generation_providers"]["llm"] == "not_configured"


def test_validation_rejects_invalid_project(client):
    response = client.post("/api/v1/projects", json={"name": "", "story_title": ""})
    assert response.status_code == 422

def test_short_form_portrait_project_applies_vertical_preset(client):
    response=client.post("/api/v1/projects",json={"name":"Vertical Story","story_title":"Vertical Story","video_format":"short-form","orientation":"portrait","target_duration_seconds":30})
    assert response.status_code==201
    data=response.json();assert data["video_format"]=="short-form" and data["orientation"]=="portrait"
    assert data["aspect_ratio"]=="9:16" and data["resolution"]=="1080x1920"
    assert data["target_duration_seconds"]==30

def test_project_duplication_uses_a_new_name_and_id(client):
    original=client.post("/api/v1/projects",json=sample_project()).json()
    response=client.post(f"/api/v1/projects/{original['id']}/duplicate")
    assert response.status_code==201
    duplicate=response.json();assert duplicate["id"]!=original["id"]
    assert duplicate["name"]==f"{original['name']} Copy" and duplicate["status"]=="draft"

def test_project_duplication_clones_editable_production_graph(client):
    original=client.post("/api/v1/projects",json=sample_project()).json();story=client.post(f"/api/v1/projects/{original['id']}/stories",json={"title":"Source story","outline":"Act one"}).json()
    client.post(f"/api/v1/stories/{story['id']}/chapters",json={"position":1,"title":"Opening"})
    client.post(f"/api/v1/projects/{original['id']}/characters",json={"name":"Mara"});client.post(f"/api/v1/projects/{original['id']}/memory",json={"category":"canon","subject":"Signal","fact":"It repeats."})
    scene=client.post(f"/api/v1/projects/{original['id']}/scenes",json={"title":"Arrival"}).json();shot=client.post(f"/api/v1/scenes/{scene['id']}/shots",json={"description":"Wide arrival"}).json();client.post(f"/api/v1/shots/{shot['id']}/assets",json={"asset_type":"image","relative_path":"images/source.png"})
    duplicate=client.post(f"/api/v1/projects/{original['id']}/duplicate").json();duplicate_id=duplicate["id"]
    assert len(client.get(f"/api/v1/projects/{duplicate_id}/stories").json())==1
    assert len(client.get(f"/api/v1/projects/{duplicate_id}/characters").json())==1
    assert len(client.get(f"/api/v1/projects/{duplicate_id}/memory").json())==1
    cloned_scenes=client.get(f"/api/v1/projects/{duplicate_id}/scenes").json();assert len(cloned_scenes)==1
    assert len(client.get(f"/api/v1/scenes/{cloned_scenes[0]['id']}/shots").json())==1

def test_project_delete_cascades_production_records(client):
    from sqlalchemy import func,select
    from app.database.connection import SessionLocal
    from app.database.models import Asset,Scene
    project=client.post("/api/v1/projects",json=sample_project()).json();scene=client.post(f"/api/v1/projects/{project['id']}/scenes",json={"title":"Temporary"}).json();shot=client.post(f"/api/v1/scenes/{scene['id']}/shots",json={"description":"Temporary shot"}).json();client.post(f"/api/v1/shots/{shot['id']}/assets",json={"asset_type":"image","relative_path":"images/temp.png"})
    assert client.delete(f"/api/v1/projects/{project['id']}").status_code==204
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Scene).where(Scene.project_id==project["id"]))==0
        assert db.scalar(select(func.count()).select_from(Asset).where(Asset.project_id==project["id"]))==0

def test_story_character_chapter_and_memory_workflow(client):
    project_id = client.post("/api/v1/projects", json=sample_project()).json()["id"]
    story = client.post(f"/api/v1/projects/{project_id}/stories", json={"title": "The Glass Horizon", "premise": "A cartographer maps a moving sky."})
    assert story.status_code == 201
    story_id = story.json()["id"]
    assert client.patch(f"/api/v1/stories/{story_id}", json={"outline": "The map reveals a warning."}).json()["outline"]
    assert client.post(f"/api/v1/stories/{story_id}/chapters", json={"position": 1, "title": "A Sky in Motion"}).status_code == 201
    assert client.post(f"/api/v1/projects/{project_id}/characters", json={"name": "Mara Vey", "role": "Cartographer"}).status_code == 201
    fact = client.post(f"/api/v1/projects/{project_id}/memory", json={"category": "world", "subject": "Sky", "fact": "The constellations move every midnight.", "locked": True})
    assert fact.status_code == 201
    assert client.delete(f"/api/v1/memory/{fact.json()['id']}").status_code == 409
    assert len(client.get(f"/api/v1/projects/{project_id}/memory?q=constellations").json()) == 1

def test_generation_fails_clearly_without_provider(client):
    project_id = client.post("/api/v1/projects", json=sample_project()).json()["id"]
    story_id = client.post(f"/api/v1/projects/{project_id}/stories", json={"title": "Test"}).json()["id"]
    response = client.post(f"/api/v1/stories/{story_id}/generate", json={"operation": "outline"})
    assert response.status_code == 503
    assert "Ollama" in response.json()["detail"]

def test_improvement_requires_approval_and_evaluation(client):
    project_id = client.post("/api/v1/projects", json=sample_project()).json()["id"]
    assert client.post("/api/v1/improvement/datasets", json={"name": "Empty"}).status_code == 409
    client.post("/api/v1/improvement/feedback", json={"project_id": project_id, "source_text": "Weak line", "corrected_text": "Stronger line", "approved_for_training": True})
    dataset = client.post("/api/v1/improvement/datasets", json={"name": "Approved edits"})
    assert dataset.json()["validated"] is True
    version = client.post("/api/v1/improvement/versions", json={"name": "candidate-1", "provider": "ollama", "base_model": "example", "evaluation_score": 0.8}).json()
    assert client.post(f"/api/v1/improvement/versions/{version['id']}/promote").json()["promoted"] is True
    weaker = client.post("/api/v1/improvement/versions", json={"name": "candidate-2", "provider": "ollama", "base_model": "example", "evaluation_score": 0.7}).json()
    assert client.post(f"/api/v1/improvement/versions/{weaker['id']}/promote").status_code == 409
    assert client.post("/api/v1/improvement/training/start").status_code == 501

def test_production_manifest_and_selective_invalidation(client):
    project_id = client.post("/api/v1/projects", json=sample_project()).json()["id"]
    scene = client.post(f"/api/v1/projects/{project_id}/scenes", json={"position": 1, "title": "The observatory", "estimated_duration_seconds": 45}).json()
    shot = client.post(f"/api/v1/scenes/{scene['id']}/shots", json={"position": 1, "description": "Mara enters", "visual_prompt": "wide cinematic observatory"}).json()
    asset = client.post(f"/api/v1/shots/{shot['id']}/assets", json={"asset_type": "image", "relative_path": "images/shot-1.png", "provider": "user"})
    assert asset.status_code == 201
    changed = client.patch(f"/api/v1/shots/{shot['id']}", json={"visual_prompt": "moonlit cinematic observatory"}).json()
    assert changed["version"] == 2
    manifest = client.get(f"/api/v1/projects/{project_id}/manifest").json()
    assert manifest["scene_count"] == 1 and manifest["shot_count"] == 1
    assert manifest["scenes"][0]["shots"][0]["stale_assets"] == 1
    assert client.post(f"/api/v1/shots/{shot['id']}/assets", json={"asset_type": "image", "relative_path": "../secret"}).status_code == 400

def test_image_provider_is_honest_when_unavailable(client):
    status = client.get("/api/v1/images/provider")
    assert status.status_code == 200
    assert isinstance(status.json()["available"], bool)

def test_subtitles_persist_and_render_provider_is_honest(client):
    project_id=client.post("/api/v1/projects",json=sample_project()).json()["id"]
    scene=client.post(f"/api/v1/projects/{project_id}/scenes",json={"title":"Signal","narration":"The beacon wakes.\nMara looks up.","estimated_duration_seconds":10}).json()
    subtitles=client.post("/api/v1/subtitles/generate",json={"scene_id":scene["id"],"format":"srt"})
    assert subtitles.status_code==201 and subtitles.json()["cue_count"]==2
    provider=client.get("/api/v1/rendering/provider").json();assert isinstance(provider["available"],bool)

def test_production_requires_approval_and_can_pause_resume(client):
    project_id=client.post("/api/v1/projects",json=sample_project()).json()["id"]
    story=client.post(f"/api/v1/projects/{project_id}/stories",json={"title":"Ready"}).json()
    assert client.post("/api/v1/production/start",json={"project_id":project_id,"mode":"manual"}).status_code==409
    client.patch(f"/api/v1/stories/{story['id']}",json={"approved":True})
    run=client.post("/api/v1/production/start",json={"project_id":project_id,"mode":"semi-automatic"}).json()
    assert client.post(f"/api/v1/production/{run['id']}/pause").json()["state"]=="paused"
    assert client.post(f"/api/v1/production/{run['id']}/advance").status_code==409
    client.post(f"/api/v1/production/{run['id']}/resume")
    assert client.post(f"/api/v1/production/{run['id']}/advance").json()["stage"]=="planning"

def test_failed_job_retry_contract(client):
    from app.database.connection import SessionLocal
    from app.database.models import Job,JobStatus
    with SessionLocal() as db:
        job=Job(job_type="unknown",status=JobStatus.FAILED,attempts=1,max_attempts=3);db.add(job);db.commit();job_id=job.id
    response=client.post(f"/api/v1/jobs/{job_id}/retry")
    assert response.status_code==200 and response.json()["status"]=="queued"

def test_queued_job_cancels_immediately(client):
    from app.database.connection import SessionLocal
    from app.database.models import Job
    with SessionLocal() as db:
        job=Job(job_type="image.generate");db.add(job);db.commit();job_id=job.id
    response=client.post(f"/api/v1/jobs/{job_id}/cancel")
    assert response.status_code==200
    assert response.json()["status"]=="cancelled" and response.json()["cancel_requested"] is True

def test_video_provider_reports_real_availability(client):
    response=client.get("/api/v1/videos/provider")
    assert response.status_code==200
    assert isinstance(response.json()["available"],bool)
    assert "image-to-video" in response.json()["capabilities"]

def test_voice_provider_reports_real_availability(client):
    response=client.get("/api/v1/voices/provider")
    assert response.status_code==200 and response.json()["provider"]=="piper"
    assert isinstance(response.json()["available"],bool)

def test_timeline_persists_and_auto_builds(client):
    project_id=client.post("/api/v1/projects",json=sample_project()).json()["id"]
    timeline=client.post("/api/v1/timelines",json={"project_id":project_id,"name":"Main movie","kind":"movie"})
    assert timeline.status_code==201
    built=client.post(f"/api/v1/timelines/{timeline.json()['id']}/auto-build")
    assert built.status_code==200 and built.json()["items"]==[]
    assert len(client.get(f"/api/v1/timelines/projects/{project_id}").json())==1

def test_backup_and_provenance_report(client):
    project_id=client.post("/api/v1/projects",json=sample_project()).json()["id"]
    report=client.get(f"/api/v1/backups/projects/{project_id}/provenance")
    assert report.status_code==200 and "synthetic-content" in report.json()["youtube_reminder"]
    backup=client.post(f"/api/v1/backups/projects/{project_id}")
    assert backup.status_code==201 and backup.json()["backup"].endswith(".zip")

def test_project_asset_library_lists_registered_assets(client):
    project_id=client.post("/api/v1/projects",json=sample_project()).json()["id"]
    scene=client.post(f"/api/v1/projects/{project_id}/scenes",json={"title":"Asset scene"}).json()
    shot=client.post(f"/api/v1/scenes/{scene['id']}/shots",json={"description":"Asset shot"}).json()
    client.post(f"/api/v1/shots/{shot['id']}/assets",json={"asset_type":"image","relative_path":"images/example.png"})
    response=client.get(f"/api/v1/assets/projects/{project_id}?asset_type=image")
    assert response.status_code==200 and len(response.json())==1
    assert response.json()[0]["content_url"].endswith("/content")

def test_research_session_is_saved_without_calling_gemini(client):
    response=client.post("/api/v1/research",json={"topic":"A cinematic universe timeline","source_urls":["https://example.com/reference"],"requested_video_types":["explanation","theory"],"idea_count":3})
    assert response.status_code==201
    session=response.json();assert session["status"]=="draft" and session["report"]=={}
    assert session["source_urls"]==["https://example.com/reference"]
    assert client.get(f"/api/v1/research/{session['id']}").json()["topic"]=="A cinematic universe timeline"

def test_research_run_fails_honestly_without_gemini_key(client, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "gemini_api_key", "")
    session=client.post("/api/v1/research",json={"topic":"A current entertainment topic"}).json()
    response=client.post(f"/api/v1/research/{session['id']}/run")
    assert response.status_code==503 and "STORYFORGE_GEMINI_API_KEY" in response.json()["detail"]

def test_selected_research_ideas_create_linked_projects(client):
    import json
    from app.database.connection import SessionLocal
    from app.database.models import ResearchSession
    session=client.post("/api/v1/research",json={"topic":"Connected films"}).json()
    with SessionLocal() as db:
        record=db.get(ResearchSession,session["id"]);record.status="complete";record.report=json.dumps({"ideas":[{"id":"idea-1","title":"The connection explained","premise":"A sourced explanation."},{"id":"idea-2","title":"A timeline","premise":"Events in order."}]});db.commit()
    response=client.post(f"/api/v1/research/{session['id']}/projects",json={"idea_ids":["idea-1"],"video_format":"short-form","orientation":"portrait","target_duration_seconds":60})
    assert response.status_code==201
    project=response.json()[0];assert project["research_session_id"]==session["id"]
    assert project["orientation"]=="portrait" and project["aspect_ratio"]=="9:16"

