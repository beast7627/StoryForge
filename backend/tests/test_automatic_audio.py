import json
import os
import shutil
import subprocess
from types import SimpleNamespace
import wave

import pytest

from app.api import rendering
from app.core.config import settings
from app.database.connection import SessionLocal
from app.database.models import Asset, Job, Project
from app.production import automatic_audio


def test_battle_layers_local_and_moss_sounds_and_gives_missing_speech_feedback(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "audio_library", str(tmp_path / "library"))
    for tag in ("wind", "impact"):
        directory = tmp_path / "library" / tag
        directory.mkdir(parents=True)
        (directory / "fixture.wav").touch()
    roar = tmp_path / "roar.wav"
    roar.touch()
    seen = []

    def build(db, job, work, tags, warnings):
        seen.append(tags)
        return {"roar": roar}

    monkeypatch.setattr(automatic_audio, "build_moss_sounds", build)
    monkeypatch.setattr(automatic_audio.PiperProvider, "status", lambda self: {"available": False})
    scene = SimpleNamespace(id="scene", description="Battle", narration="A warning.", dialogue="", position=1)
    visuals = []
    for index, description in enumerate(("Monster roars", "Heavy impact")):
        item = SimpleNamespace(start_seconds=index, duration_seconds=1)
        shot = SimpleNamespace(scene=scene, description=description, visual_prompt="")
        visuals.append((item, SimpleNamespace(shot=shot), None))
    project = SimpleNamespace(narration_enabled=True, dialogue_enabled=True)
    cues, warnings = automatic_audio.prepare_audio(None, None, project, visuals, [], 2, "battle", tmp_path)
    assert seen == [{"roar"}]
    assert [cue.source for cue in cues] == ["local:wind/fixture.wav", "MOSS-SoundEffect-v2.0", "local:impact/fixture.wav"]
    assert cues[0].loop and cues[0].start == 0 and cues[1].start == .15 and cues[2].start == 1.15
    assert any("Piper" in warning for warning in warnings)


def test_automatic_audio_can_build_and_export_movie(client, monkeypatch, tmp_path):
    binary = os.environ.get("STORYFORGE_TEST_FFMPEG") or shutil.which("ffmpeg")
    if not binary:
        pytest.skip("FFmpeg required")
    find = shutil.which
    monkeypatch.setattr(rendering.shutil, "which", lambda name: binary if name == "ffmpeg" else find(name))
    monkeypatch.setattr(settings, "projects_root", tmp_path / "projects")
    monkeypatch.setattr(settings, "audio_library", str(tmp_path / "library"))
    monkeypatch.setattr(settings, "moss_checkpoint", "")
    folder = tmp_path / "library" / "wind"
    folder.mkdir(parents=True)
    with wave.open(str(folder / "test.wav"), "wb") as fixture:
        fixture.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        fixture.writeframes(b"\x00\x00" * 800)
    pid = client.post("/api/v1/projects", json={"name": "Auto audio", "story_title": "Auto audio"}).raise_for_status().json()["id"]
    sid = client.post(f"/api/v1/projects/{pid}/scenes", json={
        "title": "Windy scene", "narration": "A voice speaks.",
    }).raise_for_status().json()["id"]
    shot = client.post(f"/api/v1/scenes/{sid}/shots", json={
        "description": "Wide shot", "duration_seconds": 1,
    }).raise_for_status().json()["id"]
    root = settings.projects_root / pid
    with SessionLocal() as db:
        project = db.get(Project, pid)
        project.resolution = "64x64"
        project.frame_rate = 10
        clip = root / "videos" / "test.mp4"
        subprocess.run([binary, "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
                        "color=blue:s=64x64:r=10", "-t", "1", "-c:v", "libx264", str(clip)], check=True)
        db.add(Asset(project_id=pid, shot_id=shot, asset_type="video",
                     relative_path="videos/test.mp4", approved=True))
        speech = root / "audio" / "voice.wav"
        shutil.copyfile(folder / "test.wav", speech)
        db.add(Asset(project_id=pid, asset_type="audio", relative_path="audio/voice.wav",
                     provider="piper", approved=True,
                     provenance=json.dumps({"scene_id": sid, "track_type": "narration"})))
        db.commit()
    response = client.post(f"/api/v1/rendering/projects/{pid}/automatic-audio", json={
        "audio_preset": "calm",
    }).raise_for_status().json()
    job_id = response["job_id"]
    with SessionLocal() as db:
        payload = json.loads(db.get(Job, job_id).payload)
    rendering.run_timeline_render(job_id, payload["timeline_id"], payload["audio_preset"])
    job = client.get(f"/api/v1/jobs/{job_id}").json()
    assert job["status"] == "completed", job["message"]
    assets = client.get(f"/api/v1/assets/projects/{pid}?asset_type=render").json()
    assert assets[0]["provenance"]["audio_preset"] == "calm"
    assert {cue["kind"] for cue in assets[0]["provenance"]["audio_cues"]} == {"voice", "bed"}
    assert any(cue["source"] == "local:wind/test.wav" for cue in assets[0]["provenance"]["audio_cues"])
    subprocess.run([binary, "-v", "error", "-i", str(root / assets[0]["relative_path"]),
                    "-map", "0:a:0", "-f", "null", "-"], check=True)
