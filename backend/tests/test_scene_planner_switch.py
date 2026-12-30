import asyncio
import json

import httpx

from app.api import lora as lora_api
from app.core.config import settings
from app.database.connection import SessionLocal
from app.database.models import Job, JobStatus, Story
from app.inference.providers.base import ProviderStatus
from app.inference.providers.ollama import OllamaProvider
from app.production import drafts
from app.production.lora import COMPARE_JOB, TRAIN_JOB, candidate_name, workspace_for
from app.production.planner import execute_breakdown_job

PREFIX = "/api/v1/trainer/lora"
PLAN = json.dumps({"chapters": [{"title": "Opening", "scenes": [{
    "title": "Arrival", "description": "The train arrives.", "estimated_duration_seconds": 5,
    "shots": [{"description": "Arrival", "visual_prompt": "Wide platform view", "duration_seconds": 5}],
}]}]})


def completed_run(task="scene_plan", *, valid=True, comparison=True):
    with SessionLocal() as db:
        training = Job(job_type=TRAIN_JOB, status=JobStatus.COMPLETED, payload=json.dumps({
            "task": task, "profile_id": None, "base_model": "base:test",
            "train_ids": [], "evaluation_ids": [],
        }))
        db.add(training)
        db.flush()
        key = training.id
        comparison_id = None
        if comparison:
            review = Job(job_type=COMPARE_JOB, status=JobStatus.COMPLETED,
                         payload=json.dumps({"training_id": key}))
            db.add(review)
            db.flush()
            comparison_id = review.id
        db.commit()
    if comparison_id:
        workspace_for(key).mkdir(parents=True, exist_ok=True)
        (workspace_for(key) / f"comparison-{comparison_id}.json").write_text(
            json.dumps([{"candidate": {"valid_plan": valid, "truncated": False}}]), encoding="utf-8",
        )
    return key, comparison_id


def activation(client, key, comparison, reviewed=True):
    return client.post(f"{PREFIX}/runs/{key}/activate-scene-planner", json={
        "comparison_id": comparison or "missing", "reviewed_comparison": reviewed,
    })


def test_scene_planner_requires_exact_reviewed_usable_comparison(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "lora_artifacts_root", tmp_path)
    monkeypatch.setattr(settings, "ollama_model", "base:test")
    key, review = completed_run()
    assert activation(client, key, review, reviewed=False).status_code == 409
    assert activation(client, key, "outdated").status_code == 409
    key_without, _ = completed_run(comparison=False)
    assert activation(client, key_without, review).status_code == 409
    key_invalid, invalid_review = completed_run(valid=False)
    assert activation(client, key_invalid, invalid_review).status_code == 409
    key_prompt, prompt_review = completed_run(task="prompt")
    assert activation(client, key_prompt, prompt_review).status_code == 422

    async def unavailable(model):
        raise httpx.ConnectError("Ollama offline")

    monkeypatch.setattr(lora_api, "ollama_show", unavailable)
    assert activation(client, key, review).status_code == 503
    assert client.get(f"{PREFIX}/scene-planner").json()["model"] == "base:test"


def test_candidate_and_rollback_route_both_planners_without_changing_script_model(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "lora_artifacts_root", tmp_path)
    monkeypatch.setattr(settings, "ollama_model", "base:test")
    run, review = completed_run()
    candidate = candidate_name(run, "scene_plan")
    calls = []

    async def show(model):
        assert model == candidate
        return {"template": "{{ .Prompt }}"}

    async def generate(self, prompt, *, model=None):
        calls.append(model)
        return PLAN

    async def status(self):
        return ProviderStatus(True, "ollama", "fixture", ("base:test", candidate))

    monkeypatch.setattr(lora_api, "ollama_show", show)
    monkeypatch.setattr(OllamaProvider, "generate", generate)
    monkeypatch.setattr(OllamaProvider, "status", status)

    def create_story():
        project = client.post("/api/v1/projects", json={"name": "Switch test", "story_title": "Train"}).raise_for_status().json()
        p = project["id"]
        story = client.post(f"/api/v1/projects/{p}/stories", json={
            "title": "Train", "content": "The train arrives.",
        }).raise_for_status().json()
        client.patch(f"/api/v1/stories/{story['id']}", json={"approved": True}).raise_for_status()
        return p, story["id"]

    def check_both(expected):
        project, story = create_story()
        with SessionLocal() as db:
            job = Job(project_id=project, job_type="planning.breakdown")
            db.add(job)
            db.commit()
            key = job.id
        asyncio.run(execute_breakdown_job(key, project, story))
        assert client.get(f"/api/v1/jobs/{key}").raise_for_status().json()["status"] == "completed"
        assert calls[-1] == expected

        project, story = create_story()
        with SessionLocal() as db:
            job = Job(project_id=project, job_type="draft.build")
            db.add(job)
            db.commit()

            async def not_cancelled():
                return False

            scenes = asyncio.run(drafts.scenes_for_draft(db, job, db.get(Story, story), not_cancelled))
            assert scenes[0].title == "Arrival"
        assert calls[-1] == expected
        return story

    assert activation(client, run, review).raise_for_status().json()["model"] == candidate
    assert client.get(f"{PREFIX}/scene-planner").json()["comparison_id"] == review
    story = check_both(candidate)
    client.post(f"/api/v1/stories/{story}/generate", json={"operation": "outline"}).raise_for_status()
    assert calls[-1] is None
    assert settings.ollama_model == "base:test"
    assert client.post(f"{PREFIX}/scene-planner/base").raise_for_status().json()["model"] == "base:test"
    assert client.get(f"{PREFIX}/scene-planner").json()["training_id"] is None
    check_both(None)
