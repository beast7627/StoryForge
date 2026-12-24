import asyncio
import json
import os
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

from app.api import rendering
from app.core.config import settings
from app.database.connection import SessionLocal
from app.database.models import Asset, Job, JobStatus, Project, Timeline, TimelineItem
from app.production import drafts, process
from app.production.revisions import project_revision, timeline_revision
from app.production.timeline import write_subtitles


def test_media_process_drains_large_errors_and_can_cancel(monkeypatch):
    popen = subprocess.Popen

    def noisy_child(args, **kwargs):
        return popen([sys.executable, "-c", "import sys; sys.stderr.write('x' * 200000 + 'DONE'); sys.exit(1)"], **kwargs)

    monkeypatch.setattr(process.subprocess, "Popen", noisy_child)
    job = SimpleNamespace(cancel_requested=False)
    db = SimpleNamespace(refresh=lambda *_: None, commit=lambda: None)
    with pytest.raises(RuntimeError, match="DONE$"):
        process.run_media_process(["ffmpeg"], db, job, 5)
    job.cancel_requested = True
    assert not process.run_media_process(["ffmpeg"], db, job, 5)
    assert job.status == JobStatus.CANCELLED


def test_subtitles_support_vtt_offset_and_clip(tmp_path):
    source = tmp_path / "source.vtt"
    source.write_text("WEBVTT\n\n00:00.000 --> 00:02.000\nTwo lines\nof text\n\n00:02.000 --> 00:03.000\nOutside\n", encoding="utf-8")
    output = tmp_path / "merged.srt"
    item = SimpleNamespace(start_seconds=1, duration_seconds=1.5)
    assert write_subtitles([(item, None, source)], 5, output)
    assert output.read_text(encoding="utf-8") == "1\n00:00:01,000 --> 00:00:02,500\nTwo lines\nof text\n"


def test_production_requires_real_final_output(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "projects_root", tmp_path)
    project_id = client.post("/api/v1/projects", json={"name": "Production", "story_title": "Production"}).json()["id"]
    story = client.post(f"/api/v1/projects/{project_id}/stories", json={"title": "Story", "content": "Script"}).json()
    client.patch(f"/api/v1/stories/{story['id']}", json={"approved": True}).raise_for_status()
    run_id = client.post("/api/v1/production/start", json={"project_id": project_id}).json()["id"]
    endpoint = f"/api/v1/production/{run_id}/advance"
    assert client.post(endpoint).json()["stage"] == "planning"
    assert client.post(endpoint).status_code == 409
    scene_id = client.post(f"/api/v1/projects/{project_id}/scenes", json={"title": "Scene"}).json()["id"]
    shot_id = client.post(f"/api/v1/scenes/{scene_id}/shots", json={"description": "Shot"}).json()["id"]
    assert client.post(endpoint).json()["stage"] == "images"
    assert client.post(endpoint).status_code == 409
    image = tmp_path / project_id / "images" / "shot.png"
    image.write_bytes(b"mock image")
    with SessionLocal() as db:
        db.add(Asset(project_id=project_id, shot_id=shot_id, asset_type="image",
                     relative_path="images/shot.png", approved=True))
        db.commit()
    client.patch(f"/api/v1/scenes/{scene_id}", json={"approved": True}).raise_for_status()
    for stage in ("video", "audio", "subtitles", "scenes", "chapters", "movie"):
        assert client.post(endpoint).raise_for_status().json()["stage"] == stage
    with SessionLocal() as db:
        path = tmp_path / project_id / "renders" / "movie.mp4"
        path.write_bytes(b"mock completed render")
        asset = Asset(project_id=project_id, asset_type="render", relative_path="renders/movie.mp4",
                      provider="ffmpeg", provenance=json.dumps({"draft": True}))
        db.add(asset)
        db.commit()
        asset_id = asset.id
    assert client.post(endpoint).status_code == 409
    with SessionLocal() as db:
        db.get(Asset, asset_id).provenance = json.dumps({"project_revision": project_revision(db, project_id)})
        db.commit()
    for stage in ("export", "improvement"):
        assert client.post(endpoint).raise_for_status().json()["stage"] == stage
    result = client.post(endpoint).raise_for_status().json()
    assert result["state"] == "completed" and result["report"]["final_asset_id"] == asset_id


def test_production_rejects_outdated_script_and_timeline(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "projects_root", tmp_path)
    project_id = client.post("/api/v1/projects", json={"name": "Review", "story_title": "Review"}).json()["id"]
    story = client.post(f"/api/v1/projects/{project_id}/stories", json={"title": "Story", "content": "First script"}).json()
    story_url = f"/api/v1/stories/{story['id']}"
    client.patch(story_url, json={"approved": True}).raise_for_status()
    run_id = client.post("/api/v1/production/start", json={"project_id": project_id}).json()["id"]
    endpoint = f"/api/v1/production/{run_id}/advance"
    from app.database.models import ProductionRun
    with SessionLocal() as db:
        db.get(ProductionRun, run_id).stage = "movie"
        timeline = Timeline(project_id=project_id, name="Current edit", kind="movie", resolution="64x64", frame_rate=10)
        db.add(timeline)
        db.flush()
        path = tmp_path / project_id / "renders" / "render.mp4"
        path.write_bytes(b"mock completed render")
        asset = Asset(project_id=project_id, asset_type="render", provider="ffmpeg", relative_path="renders/render.mp4")
        db.add(asset)
        db.flush()
        timeline_id, asset_id = timeline.id, asset.id
        asset.provenance = json.dumps({"timeline_id": timeline_id, "project_revision": project_revision(db, project_id),
                                       "timeline_revision": timeline_revision(db, timeline_id)})
        db.commit()
    assert client.post(endpoint).raise_for_status().json()["stage"] == "export"
    client.patch(story_url, json={"content": "Revised script"}).raise_for_status()
    assert client.post(endpoint).status_code == 409
    client.patch(story_url, json={"approved": True}).raise_for_status()
    assert client.post(endpoint).status_code == 409
    with SessionLocal() as db:
        asset = db.get(Asset, asset_id)
        info = json.loads(asset.provenance)
        info["project_revision"] = project_revision(db, project_id)
        asset.provenance = json.dumps(info)
        db.commit()
    assert client.post(endpoint).raise_for_status().json()["stage"] == "improvement"
    with SessionLocal() as db:
        db.get(Timeline, timeline_id).frame_rate = 15
        db.commit()
    assert client.post(endpoint).status_code == 409

def test_timeline_renders_position_fade_and_subtitles(client, monkeypatch, tmp_path):
    binary = os.environ.get("STORYFORGE_TEST_FFMPEG") or shutil.which("ffmpeg")
    if not binary:
        pytest.skip("FFmpeg is required for the real render integration test")
    find = shutil.which
    monkeypatch.setattr(rendering.shutil, "which", lambda name: binary if name == "ffmpeg" else find(name))
    monkeypatch.setattr(settings, "projects_root", tmp_path)
    project_id = client.post("/api/v1/projects", json={"name": "Timeline", "story_title": "Timeline"}).json()["id"]
    root = tmp_path / project_id
    subprocess.run([binary, "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
                    "color=red:s=64x64:r=10", "-t", "0.3", "-c:v", "libx264", str(root / "clip.mp4")], check=True)
    (root / "caption.srt").write_text("1\n00:00:00,000 --> 00:00:00,900\nStoryForge\n", encoding="utf-8")
    with SessionLocal() as db:
        timeline = Timeline(project_id=project_id, name="Test movie", kind="movie", resolution="64x64", frame_rate=10)
        db.add(timeline)
        db.flush()
        for position, (kind, filename, start, duration, transition) in enumerate([
            ("video", "clip.mp4", 0.5, 1.0, "fade"),
            ("subtitle", "caption.srt", 0.6, 0.5, "cut"),
        ], 1):
            asset = Asset(project_id=project_id, asset_type=kind, relative_path=filename, approved=True)
            db.add(asset)
            db.flush()
            db.add(TimelineItem(timeline_id=timeline.id, asset_id=asset.id, position=position,
                                track=kind, start_seconds=start, duration_seconds=duration, transition=transition))
        db.commit()
        timeline_id = timeline.id
    result = client.post(f"/api/v1/rendering/timelines/{timeline_id}").raise_for_status().json()
    rendering.run_timeline_render(result["job_id"], timeline_id)
    with SessionLocal() as db:
        job = db.get(Job, result["job_id"])
        assert job.status == JobStatus.COMPLETED, job.message
    movie = root / "renders" / result["output_name"]
    subtitles = subprocess.check_output([binary, "-nostdin", "-loglevel", "error", "-i", str(movie),
                                         "-map", "0:s:0", "-f", "srt", "-"]).decode()
    assert "00:00:00,600 --> 00:00:01,100" in subtitles and "StoryForge" in subtitles
    frames = subprocess.check_output([binary, "-nostdin", "-loglevel", "error", "-i", str(movie),
                                      "-map", "0:v:0", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"])
    frame_size = 64 * 64 * 3
    assert len(frames) == 15 * frame_size
    assert frames[0] < 10 and frames[8 * frame_size] > 200 and frames[14 * frame_size] < 150
    original = movie.read_bytes()
    with SessionLocal() as db:
        item = db.get(Timeline, timeline_id).items[0]
        item.transition = "cut"
        db.commit()
    second = client.post(f"/api/v1/rendering/timelines/{timeline_id}").raise_for_status().json()
    rendering.run_timeline_render(second["job_id"], timeline_id)
    assert second["output_name"] != result["output_name"]
    assert movie.read_bytes() == original
    assert (root / "renders" / second["output_name"]).read_bytes() != original

    # A legal apostrophe in a media filename must survive the concat manifest.
    (root / "clip.mp4").rename(root / "editor's clip.mp4")
    concat = client.post("/api/v1/rendering/concat", json={
        "project_id": project_id, "inputs": ["editor's clip.mp4"],
    }).raise_for_status().json()
    rendering.run_render(concat["job_id"], project_id, ["editor's clip.mp4"], "movie.mp4")
    assert (root / "renders" / concat["output_name"]).is_file(), client.get(f"/api/v1/jobs/{concat['job_id']}").json()


def test_draft_and_regenerated_scene_are_playable_mp4s(client, monkeypatch, tmp_path):
    binary = os.environ.get("STORYFORGE_TEST_FFMPEG") or shutil.which("ffmpeg")
    if not binary:
        pytest.skip("FFmpeg is required for the real draft integration test")
    find = shutil.which
    monkeypatch.setattr(drafts.shutil, "which", lambda name: binary if name == "ffmpeg" else find(name))
    monkeypatch.setattr(settings, "projects_root", tmp_path)
    monkeypatch.setattr(settings, "draft_image_workflow", None)
    project_id = client.post("/api/v1/projects", json={"name": "Draft", "story_title": "Draft"}).json()["id"]
    root = tmp_path / project_id
    subprocess.run([binary, "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
                    "color=red:s=64x64:r=10", "-t", "0.3", "-c:v", "libx264", str(root / "clip.mp4")], check=True)
    project_url = f"/api/v1/projects/{project_id}"
    story = client.post(f"{project_url}/stories", json={"title": "Story", "content": "Script"}).json()
    story_url = f"/api/v1/stories/{story['id']}"
    client.patch(story_url, json={"approved": True}).raise_for_status()
    scene_id = client.post(f"{project_url}/scenes", json={"title": "Scene"}).json()["id"]
    shot_id = client.post(f"/api/v1/scenes/{scene_id}/shots", json={"description": "Shot", "duration_seconds": 0.5}).json()["id"]
    with SessionLocal() as db:
        project = db.get(Project, project_id)
        project.resolution, project.frame_rate = "64x64", 10
        db.add(Asset(project_id=project_id, shot_id=shot_id, asset_type="video",
                     relative_path="clip.mp4", approved=True))
        db.commit()
    for endpoint, payload in [
        (f"{story_url}/draft", {"story_id": story["id"]}),
        (f"/api/v1/scenes/{scene_id}/preview", {"scene_id": scene_id}),
        (f"{story_url}/draft", {"story_id": story["id"]}),
    ]:
        job_id = client.post(endpoint).raise_for_status().json()["job_id"]
        asyncio.run(drafts.execute_draft(job_id, payload))
        job = client.get(f"/api/v1/jobs/{job_id}").json()
        assert job["status"] == "completed", job["message"]
        asset = client.get(f"/api/v1/draft-jobs/{job_id}/asset").raise_for_status().json()
        subprocess.run([binary, "-nostdin", "-loglevel", "error", "-i", str(root / asset["relative_path"]),
                        "-map", "0:v:0", "-f", "null", "-"], check=True)
