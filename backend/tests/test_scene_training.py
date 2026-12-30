import json
from types import SimpleNamespace

import pytest

from app.api import lora as lora_api
from app.core.config import settings
from app.database.connection import SessionLocal
from app.database.models import Job, ScenePlanTrainingExample
from app.jobs.worker import dispatch
from app.production import lora
from app.production.scene_training import split_scene_examples


def make_plan(client, title, content):
    project = client.post("/api/v1/projects", json={
        "name": title, "story_title": title, "target_duration_seconds": 30, "orientation": "portrait",
    }).raise_for_status().json()
    base = f"/api/v1/projects/{project['id']}"
    story = client.post(f"{base}/stories", json={"title": title, "content": content}).raise_for_status().json()
    client.patch(f"/api/v1/stories/{story['id']}", json={"approved": True}).raise_for_status()
    scene = client.post(f"{base}/scenes", json={"title": "Opening", "description": "Set up the main event."}).raise_for_status().json()
    shot = client.post(f"/api/v1/scenes/{scene['id']}/shots", json={
        "description": "First shot", "visual_prompt": "Wide shot", "duration_seconds": 20,
    }).raise_for_status().json()
    return story["id"], shot["id"]


def approve(client, story_id):
    url = f"/api/v1/trainer/scene-plans/{story_id}"
    source = client.get(f"{url}/snapshot").raise_for_status().json()
    source["plan"]["chapters"][0]["scenes"][0]["shots"][0]["duration_seconds"] = 30
    body = {"source_revision": source["source_revision"], "corrected_plan_json": json.dumps(source["plan"])}
    return client.post(f"{url}/examples", json=body), body


def test_approve_corrected_plan_validates_and_preserves_production(client):
    story, shot = make_plan(client, "Rain", "Clouds roll over the city.")
    response, body = approve(client, story)
    assert response.status_code == 201 and response.json()["metrics"]["duration_error_seconds"] == 0
    endpoint = f"/api/v1/trainer/scene-plans/{story}/examples"
    assert client.post(endpoint, json=body).status_code == 409
    assert client.post(endpoint, json={**body, "corrected_plan_json": "bad"}).status_code == 422
    with SessionLocal() as db:
        item = db.get(ScenePlanTrainingExample, response.json()["id"])
        assert "Clouds roll over the city." in item.prompt and "portrait" in item.prompt
        assert json.loads(item.original_plan)["chapters"][0]["scenes"][0]["shots"][0]["duration_seconds"] == 20
        assert json.loads(item.approved_plan)["chapters"][0]["scenes"][0]["shots"][0]["duration_seconds"] == 30
    client.patch(f"/api/v1/shots/{shot}", json={"description": "New shot direction"}).raise_for_status()
    assert client.post(endpoint, json=body).status_code == 409
    client.patch(f"/api/v1/stories/{story}", json={"content": "Changed script"}).raise_for_status()
    assert client.get(f"/api/v1/trainer/scene-plans/{story}/snapshot").status_code == 409


def test_scene_split_keeps_projects_and_duplicate_scripts_together():
    rows = [SimpleNamespace(id=key, project_id=project, script_digest=digest)
            for key, project, digest in [("a", "one", "x"), ("b", "one", "y"), ("c", "two", "y"),
                                         ("d", "three", "z"), ("e", "four", "w")]]
    with pytest.raises(ValueError):
        split_scene_examples(rows[:-1])
    train, evaluation = split_scene_examples(rows)
    assert evaluation
    assert not (set(train) & {"a", "b", "c"} and set(evaluation) & {"a", "b", "c"})


def test_scene_training_worker_uses_held_out_script_and_reports_metrics(client, monkeypatch, tmp_path):
    for title, content in [("Rain", "Clouds roll over the city."),
                           ("Train", "The train crosses the valley."),
                           ("Moon", "The moon rises above an ocean.")]:
        story_id, _ = make_plan(client, title, content)
        approve(client, story_id)[0].raise_for_status()
    monkeypatch.setattr(settings, "lora_checkpoint", str(tmp_path / "checkpoint"))
    monkeypatch.setattr(settings, "lora_artifacts_root", tmp_path / "runs")
    monkeypatch.setattr(settings, "ollama_model", "base:test")
    monkeypatch.setattr(lora_api, "readiness", lambda: [])
    monkeypatch.setattr(lora, "readiness", lambda: [])
    calls = []
    processes = []

    async def show(model):
        return {"template": "{{ .Prompt }}", "modelfile": "FROM base"}

    def process(args, cwd, db, job, log_name, **kwargs):
        processes.append(log_name)
        if log_name == "train.log":
            (cwd / "adapter").mkdir()
            (cwd / "adapter" / "adapter_model.safetensors").write_bytes(b"fixture")

    async def generate(model, prompt):
        calls.append((model, prompt))
        return {"text": "not JSON" if model == "base:test" else expected.approved_plan, "truncated": False}

    monkeypatch.setattr(lora, "ollama_show", show)
    monkeypatch.setattr(lora, "run_process", process)
    monkeypatch.setattr(lora, "generate_prompt", generate)
    endpoint = "/api/v1/trainer/lora/runs"
    run = client.post(endpoint, json={"task": "scene_plan", "confirm_matching_checkpoint": True}).raise_for_status().json()
    assert "scene-planner" in run["candidate"] and run["training_count"] == 2 and run["held_out_count"] == 1
    assert client.get(endpoint).json() == []
    assert client.get(endpoint, params={"task": "scene_plan"}).json()[0]["id"] == run["id"]
    with SessionLocal() as db:
        payload = json.loads(db.get(Job, run["id"]).payload)
        expected = db.get(ScenePlanTrainingExample, payload["evaluation_ids"][0])
    dispatch(run["id"], lora.TRAIN_JOB, payload)
    assert processes == ["train.log", "import.log"]
    records = [json.loads(line) for line in (lora.workspace_for(run["id"]) / "train.jsonl")
               .read_text(encoding="utf-8").splitlines()]
    assert len(records) == 2 and expected.prompt not in {row["prompt"] for row in records}
    compare = client.post(f"{endpoint}/{run['id']}/compare").raise_for_status().json()
    dispatch(compare["id"], lora.COMPARE_JOB, {"training_id": run["id"]})
    case = client.get(f"{endpoint}/{run['id']}/comparison").raise_for_status().json()[0]
    assert calls == [("base:test", expected.prompt), (run["candidate"], expected.prompt)]
    assert case["base"]["valid_plan"] is False and case["candidate"]["valid_plan"] is True
    assert case["candidate"]["shot_count"] == 1 and case["candidate"]["duration_error_seconds"] == 0
