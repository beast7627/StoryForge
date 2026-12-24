import asyncio
import importlib
import json
import subprocess
import sys
import zipfile
from datetime import datetime, timezone

import pytest

from app.api import audio_mixing, backups, research
from app.core.config import settings
from app.database.connection import SessionLocal, engine
from app.database.models import Asset, Job, JobStatus, Project, ResearchSession
from app.jobs.manager import recover_interrupted_jobs
from app.services import system_monitor
from app.voice_generation.providers.piper import PiperProvider


def project(client, name="Stabilization"):
    return client.post("/api/v1/projects", json={"name": name, "story_title": "Script"}).raise_for_status().json()


def test_long_name_duplication_and_legacy_repair(client, monkeypatch):
    original = project(client, "x" * 160)
    duplicate = client.post(f"/api/v1/projects/{original['id']}/duplicate").raise_for_status().json()
    assert len(duplicate["name"]) == 160 and duplicate["name"].endswith(" Copy")
    with SessionLocal() as db:
        db.get(Project, duplicate["id"]).name = "y" * 160 + " Copy"
        db.commit()
    migration = importlib.import_module("migrations.versions.0006_repair_project_names")
    with engine.begin() as connection:
        monkeypatch.setattr(migration.op, "get_bind", lambda: connection)
        migration.upgrade()
    names = {entry["id"]: entry["name"] for entry in client.get("/api/v1/projects").raise_for_status().json()}
    assert names[duplicate["id"]] == "y" * 155 + " Copy"
    assert names[original["id"]] == original["name"]


def test_provenance_and_distinct_backups_at_same_timestamp(client, monkeypatch, tmp_path):
    class Frozen:
        @staticmethod
        def now(tz):
            return datetime(2026, 12, 24, tzinfo=timezone.utc)

    monkeypatch.setattr(backups, "datetime", Frozen)
    monkeypatch.setattr(settings, "projects_root", tmp_path)
    project_id = project(client)["id"]
    scene = client.post(f"/api/v1/projects/{project_id}/scenes", json={"title": "Scene"}).raise_for_status().json()
    shot = client.post(f"/api/v1/scenes/{scene['id']}/shots", json={"description": "Shot"}).raise_for_status().json()
    endpoint = f"/api/v1/shots/{shot['id']}/assets"
    for bad in ("not JSON", "[]", '{"value":NaN}', '{"value":1e999}'):
        assert client.post(endpoint, json={"asset_type":"image","relative_path":"images/example.png","provenance":bad}).status_code == 422
    asset = client.post(endpoint, json={"asset_type":"image","relative_path":"images/example.png","provenance":"{\"ok\":true}"}).raise_for_status().json()
    with SessionLocal() as db:
        db.get(Asset, asset["id"]).provenance = "legacy invalid JSON"
        db.commit()
    assert client.get(f"/api/v1/assets/projects/{project_id}").raise_for_status().json()[0]["provenance"] == {}
    assert client.get(f"/api/v1/images/shots/{shot['id']}/assets").raise_for_status().json()[0]["provenance"] == {}
    marker = tmp_path / project_id / "story" / "marker.txt"
    marker.write_text("first", encoding="utf-8")
    endpoint = f"/api/v1/backups/projects/{project_id}"
    first = client.post(endpoint).raise_for_status().json()["backup"]
    marker.write_text("second", encoding="utf-8")
    second = client.post(endpoint).raise_for_status().json()["backup"]
    assert first != second
    for filename, contents in ((first, b"first"), (second, b"second")):
        with zipfile.ZipFile(tmp_path / "_backups" / filename) as archive:
            assert archive.read("story/marker.txt") == contents
            manifest = json.loads(archive.read("storyforge-backup.json"))
            assert manifest["assets"][0]["provenance"] == {}


def test_scene_can_only_reference_a_chapter_in_its_project(client):
    first, second = project(client, "First"), project(client, "Second")
    story = client.post(f"/api/v1/projects/{first['id']}/stories", json={"title":"Story"}).raise_for_status().json()
    chapter = client.post(f"/api/v1/stories/{story['id']}/chapters", json={"title":"Chapter"}).raise_for_status().json()
    assert client.post(f"/api/v1/projects/{first['id']}/scenes", json={"title":"Valid","chapter_id":chapter["id"]}).status_code == 201
    assert client.post(f"/api/v1/projects/{first['id']}/scenes", json={"title":"Missing","chapter_id":"missing"}).status_code == 404
    assert client.post(f"/api/v1/projects/{second['id']}/scenes", json={"title":"Invalid","chapter_id":chapter["id"]}).status_code == 404
    assert client.patch(f"/api/v1/stories/{story['id']}", json={"content":None}).status_code == 422


def test_repeated_subtitle_generation_preserves_original(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "projects_root", tmp_path)
    project_id = project(client)["id"]
    scene = client.post(f"/api/v1/projects/{project_id}/scenes", json={"title":"Scene","narration":"First take"}).raise_for_status().json()
    payload = {"scene_id": scene["id"], "format": "srt"}
    first = client.post("/api/v1/subtitles/generate", json=payload).raise_for_status().json()
    client.patch(f"/api/v1/scenes/{scene['id']}", json={"narration":"Second take"}).raise_for_status()
    second = client.post("/api/v1/subtitles/generate", json=payload).raise_for_status().json()
    assert first["relative_path"] != second["relative_path"]
    for item, phrase in ((first, b"First take"), (second, b"Second take")):
        assert phrase in client.get(f"/api/v1/assets/{item['asset_id']}/content").raise_for_status().content
    copy_id = client.post(f"/api/v1/projects/{project_id}/duplicate").raise_for_status().json()["id"]
    copied_scene = client.get(f"/api/v1/projects/{copy_id}/scenes").raise_for_status().json()[0]
    copied_assets = client.get(f"/api/v1/assets/projects/{copy_id}").raise_for_status().json()
    assert all(asset["provenance"]["scene_id"] == copied_scene["id"] for asset in copied_assets)


def test_repeated_audio_mixes_use_distinct_files(client, monkeypatch, tmp_path):
    from pathlib import Path

    monkeypatch.setattr(settings, "projects_root", tmp_path)
    monkeypatch.setattr(audio_mixing.shutil, "which", lambda _: "ffmpeg")
    project_id = project(client)["id"]
    root = tmp_path / project_id
    input_path = root / "audio" / "source.wav"
    input_path.write_bytes(b"first fixture")
    monkeypatch.setattr(audio_mixing, "run_media_process",
                        lambda args, *_: Path(args[-1]).write_bytes(input_path.read_bytes()) > 0)
    outputs = []
    for data in (b"first fixture", b"second fixture"):
        input_path.write_bytes(data)
        response = client.post("/api/v1/audio/mix", json={
            "project_id": project_id, "inputs": ["audio/source.wav"],
        }).raise_for_status().json()
        audio_mixing.run_mix_job(response["job_id"], project_id, ["audio/source.wav"], "mix.wav")
        result = root / "audio" / response["output_name"]
        assert result.read_bytes() == data
        outputs.append(result)
    assert outputs[0] != outputs[1]
    assert outputs[0].read_bytes() == b"first fixture"


@pytest.mark.parametrize("cancelled,attempts,job_status,session_status", [
    (False, 1, JobStatus.QUEUED, "queued"),
    (False, 2, JobStatus.FAILED, "failed"),
    (True, 1, JobStatus.CANCELLED, "draft"),
])
def test_interrupted_research_state_is_recovered(client, cancelled, attempts, job_status, session_status):
    session_id = client.post("/api/v1/research", json={"topic":"Interrupted research"}).raise_for_status().json()["id"]
    with SessionLocal() as db:
        session = db.get(ResearchSession, session_id)
        session.status = "researching"
        job = Job(job_type="research.generate", payload=json.dumps({"session_id": session_id}),
                  status=JobStatus.RUNNING, attempts=attempts, max_attempts=2, cancel_requested=cancelled)
        db.add(job)
        db.commit()
        assert recover_interrupted_jobs(db) == 1
        assert job.status == job_status and session.status == session_status


def test_invalid_model_report_is_rejected_before_project_creation():
    assert research.parse_json('{"ideas":[{"title":"Example"}]}')["ideas"][0]["id"] == "idea-1"
    for payload in ('{"ideas":[null]}', '{"ideas":[{"outline":null}]}',
                    '{"ideas":[{"id":"same"},{"id":"same"}]}', '{"ideas":[{}],"confirmed_facts":{}}'):
        with pytest.raises(research.HTTPException) as error:
            research.parse_json(payload)
        assert error.value.status_code == 502


def test_piper_returns_large_subprocess_error_without_hanging(monkeypatch, tmp_path):
    spawn = asyncio.create_subprocess_exec

    async def stand_in(*args, **kwargs):
        return await spawn(sys.executable, "-c", "import sys; sys.stdin.read(); sys.stderr.write('x'*1000000+'FAIL'); sys.exit(1)", **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", stand_in)
    provider = PiperProvider(sys.executable)
    provider.executable = sys.executable
    output = tmp_path / "voice.wav"
    with pytest.raises(RuntimeError, match="FAIL$"):
        asyncio.run(asyncio.wait_for(provider.synthesize("Test", output), timeout=5))
    assert list(tmp_path.iterdir()) == []


def test_tool_probe_handles_empty_output(monkeypatch):
    monkeypatch.setattr(system_monitor.shutil, "which", lambda _: "ffmpeg")
    monkeypatch.setattr(system_monitor.subprocess, "run",
                        lambda *args, **kwargs: subprocess.CompletedProcess([], 1, "", ""))
    assert system_monitor._command_version("ffmpeg", ["-version"]) == {
        "available": False, "path": "ffmpeg", "version": None,
    }
