import asyncio

from app.api import images, voices
from app.core.config import settings
from app.database.connection import SessionLocal
from app.database.models import Job
from app.production.revisions import shot_media_revision


def make_scene(client):
    project = client.post("/api/v1/projects", json={"name": "Workflow", "story_title": "Workflow"}).raise_for_status().json()
    scene = client.post(f"/api/v1/projects/{project['id']}/scenes", json={"title": "Scene", "narration": "Line one"}).raise_for_status().json()
    return project["id"], scene["id"]


def add_shot(client, scene_id, position=1):
    return client.post(f"/api/v1/scenes/{scene_id}/shots", json={
        "description": f"Shot {position}", "position": position,
    }).raise_for_status().json()["id"]


def register(client, shot_id, path, kind):
    return client.post(f"/api/v1/shots/{shot_id}/assets", json={
        "asset_type": kind, "relative_path": path,
    }).raise_for_status().json()["id"]


def test_all_approval_routes_preserve_stale_status(client):
    project_id, scene_id = make_scene(client)
    shot_id = add_shot(client, scene_id)
    still = register(client, shot_id, "images/still.png", "image")
    clip = register(client, shot_id, "videos/clip.mp4", "video")
    subtitle = client.post("/api/v1/subtitles/generate", json={"scene_id": scene_id}).raise_for_status().json()["asset_id"]
    client.post(f"/api/v1/assets/{still}/approve").raise_for_status()
    client.patch(f"/api/v1/scenes/{scene_id}", json={"narration": "Line two"}).raise_for_status()
    for endpoint in (f"/assets/{still}", f"/images/assets/{still}", f"/videos/assets/{clip}", f"/assets/{subtitle}"):
        assert client.post(f"/api/v1{endpoint}/approve").status_code == 409
    assets = client.get(f"/api/v1/assets/projects/{project_id}").raise_for_status().json()
    assert all(asset["stale"] and not asset["approved"] for asset in assets)


def test_image_from_previous_shot_revision_cannot_be_approved(client, monkeypatch):
    project_id, scene_id = make_scene(client)
    shot_id = add_shot(client, scene_id)
    with SessionLocal() as db:
        revision = shot_media_revision(db, shot_id)
        job = Job(project_id=project_id, job_type="image.generate")
        db.add(job)
        db.commit()
        job_id = job.id
    client.patch(f"/api/v1/shots/{shot_id}", json={"description": "Edited after queueing"}).raise_for_status()

    async def generate(self, workflow, output, should_cancel):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"image fixture")
        return {}

    monkeypatch.setattr(images.ComfyUIProvider, "generate", generate)
    asyncio.run(images.run_image_job(job_id, shot_id, {}, "Old prompt", "", revision))
    generated = client.get(f"/api/v1/assets/projects/{project_id}").raise_for_status().json()[0]
    assert generated["stale"] and not generated["approved"]
    assert client.post(f"/api/v1/images/assets/{generated['id']}/approve").status_code == 409


def test_voice_from_previous_scene_revision_cannot_be_approved(client, monkeypatch):
    project_id, scene_id = make_scene(client)
    with SessionLocal() as db:
        job = Job(project_id=project_id, job_type="voice.generate")
        db.add(job)
        db.commit()
        job_id = job.id
    client.patch(f"/api/v1/scenes/{scene_id}", json={"narration": "Edited after queueing"}).raise_for_status()

    async def synthesize(self, text, output, should_cancel):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"speech fixture")

    monkeypatch.setattr(voices.PiperProvider, "synthesize", synthesize)
    asyncio.run(voices.run_voice_job(job_id, scene_id, "narration", "Line one", "narrator", 1))
    generated = client.get(f"/api/v1/assets/projects/{project_id}").raise_for_status().json()[0]
    assert generated["stale"] and not generated["approved"]
    assert client.post(f"/api/v1/assets/{generated['id']}/approve").status_code == 409


def test_auto_build_is_atomic_and_existing_timeline_can_be_rebuilt(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "projects_root", tmp_path)
    project_id, scene_id = make_scene(client)
    first, second = [add_shot(client, scene_id, position) for position in (1, 2)]
    assets = [register(client, shot, f"images/{position}.png", "image")
              for position, shot in enumerate((first, second), 1)]
    (tmp_path / project_id / "images" / "1.png").write_bytes(b"first image")
    client.post(f"/api/v1/assets/{assets[0]}/approve").raise_for_status()
    timeline = client.post("/api/v1/timelines", json={"project_id": project_id, "name": "Movie"}).raise_for_status().json()
    base = f"/api/v1/timelines/{timeline['id']}"
    list_url = f"/api/v1/timelines/projects/{project_id}"
    assert client.post(f"{base}/auto-build").status_code == 409
    assert client.get(list_url).raise_for_status().json()[0]["items"] == []
    partial = client.post(f"{base}/items", json={"asset_id": assets[0], "track": "video", "position": 1}).raise_for_status().json()
    assert client.post(f"{base}/auto-build", json={"replace_existing": True}).status_code == 409
    assert client.get(list_url).raise_for_status().json()[0]["items"] == partial["items"]
    (tmp_path / project_id / "images" / "2.png").write_bytes(b"second image")
    client.post(f"/api/v1/assets/{assets[1]}/approve").raise_for_status()
    assert client.post(f"{base}/auto-build").status_code == 409
    built = client.post(f"{base}/auto-build", json={"replace_existing": True}).raise_for_status().json()
    assert [item["asset_id"] for item in built["items"]] == assets
    assert [item["start_seconds"] for item in built["items"]] == [0, 5]
