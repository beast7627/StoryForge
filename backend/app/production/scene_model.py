import httpx

from app.database.models import ScenePlannerSelection
from app.inference.providers.ollama import OllamaProvider


def selection(db):
    return db.get(ScenePlannerSelection, 1)


async def generate_scene_plan(db, prompt):
    active = selection(db)
    provider = OllamaProvider()
    if not active or not active.model:
        return await provider.generate(prompt)
    try:
        return await provider.generate(prompt, model=active.model)
    except (RuntimeError, httpx.HTTPError) as exc:
        raise RuntimeError(
            f"Scene planner {active.model} failed. Check Ollama or switch to the base model in Trainer."
        ) from exc
