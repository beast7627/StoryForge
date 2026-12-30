import asyncio

from app.api import drafts as draft_api
from app.production import drafts
from app.inference.providers.ollama import OllamaProvider


def test_approved_draft_and_isolated_scene_preview(client, monkeypatch, tmp_path):
    monkeypatch.setattr(draft_api.shutil, "which", lambda name: name)
    monkeypatch.setattr(drafts.settings, "projects_root", tmp_path)
    monkeypatch.setattr(drafts.settings, "draft_image_workflow", None)
    rendered = []

    async def render(scene, root, work, template, regenerate, cancelled):
        rendered.append((scene.id, regenerate))
        output = work / f"{scene.id}.mp4"
        output.write_bytes(b"mock scene")
        return output

    async def join(parts, output, work, cancelled):
        output.write_bytes(b"".join(part.read_bytes() for part in parts))

    monkeypatch.setattr(drafts, "render_scene", render)
    monkeypatch.setattr(drafts, "join", join)
    project = client.post("/api/v1/projects", json={"name": "Draft test", "story_title": "Draft test"}).json()
    base = f"/api/v1/projects/{project['id']}"
    story = client.post(f"{base}/stories", json={"title": "Test", "content": "An approved script."}).json()
    story_url = f"/api/v1/stories/{story['id']}"
    assert client.post(f"{story_url}/draft").status_code == 409
    client.patch(story_url, json={"approved": True}).raise_for_status()
    scene_ids = [
        client.post(f"{base}/scenes", json={"title": title, "position": position}).json()["id"]
        for position, title in enumerate(["One", "Two"], 1)
    ]
    endpoint = f"{story_url}/draft"
    job = client.post(endpoint).raise_for_status().json()["job_id"]
    assert client.post(endpoint).json()["job_id"] == job
    asyncio.run(drafts.execute_draft(job, {"story_id": story["id"]}))
    draft = client.get(f"/api/v1/draft-jobs/{job}/asset").raise_for_status().json()
    assert client.get(draft["content_url"]).content == b"mock scenemock scene"
    assert rendered == [(scene_id, False) for scene_id in scene_ids]

    selected = scene_ids[1]
    endpoint = f"/api/v1/scenes/{selected}/preview"
    job = client.post(endpoint).raise_for_status().json()["job_id"]
    asyncio.run(drafts.execute_draft(job, {"scene_id": selected}))
    assert client.get(endpoint).json()["job_id"] == job
    preview = client.get(f"/api/v1/draft-jobs/{job}/asset").raise_for_status().json()
    assert preview["asset_type"] == "scene_preview"
    assert rendered[2:] == [(selected, True)]
    assert client.get(draft["content_url"]).content == b"mock scenemock scene"
    rendered.clear()
    job = client.post(f"{story_url}/draft").raise_for_status().json()["job_id"]
    asyncio.run(drafts.execute_draft(job, {"story_id": story["id"]}))
    assert rendered == [(scene_ids[0], False)]

    revised = client.patch(story_url, json={"content": "A revised script."}).raise_for_status().json()
    assert not revised["approved"]
    client.patch(story_url, json={"approved": True}).raise_for_status()

    async def generate(self, prompt):
        assert "A revised script." in prompt
        return '{"chapters":[{"title":"New chapter","scenes":[{"title":"New scene","description":"New action","estimated_duration_seconds":2,"shots":[{"description":"New shot","visual_prompt":"New image","duration_seconds":2}]}]}]}'

    monkeypatch.setattr(OllamaProvider, "generate", generate)
    rendered.clear()
    job = client.post(f"{story_url}/draft").raise_for_status().json()["job_id"]
    asyncio.run(drafts.execute_draft(job, {"story_id": story["id"]}))
    assert client.get(f"/api/v1/draft-jobs/{job}/asset").status_code == 200
    assert len(rendered) == 1 and rendered[0][0] not in scene_ids
