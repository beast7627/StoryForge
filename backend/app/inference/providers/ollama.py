import httpx
from app.core.config import settings
from app.inference.providers.base import ProviderStatus, TextGenerationProvider

class OllamaProvider(TextGenerationProvider):
    def __init__(self, base_url: str | None = None) -> None:
        self.base_url = (base_url or settings.ollama_url).rstrip("/")

    async def status(self) -> ProviderStatus:
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                response = await client.get(f"{self.base_url}/api/tags")
                response.raise_for_status()
            models = tuple(item["name"] for item in response.json().get("models", []) if item.get("name"))
            return ProviderStatus(True, "ollama", "Connected", models)
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            return ProviderStatus(False, "ollama", f"Unavailable: {type(exc).__name__}")

    async def generate(self, prompt: str, *, model: str | None = None) -> str:
        selected = model or settings.ollama_model
        if not selected:
            raise RuntimeError("No Ollama model configured. Set STORYFORGE_OLLAMA_MODEL.")
        async with httpx.AsyncClient(timeout=300.0) as client:
            response = await client.post(f"{self.base_url}/api/generate", json={"model": selected, "prompt": prompt, "stream": False})
            response.raise_for_status()
        text = response.json().get("response", "").strip()
        if not text:
            raise RuntimeError("Ollama returned an empty response")
        return text
