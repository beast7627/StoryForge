from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables."""

    model_config = SettingsConfigDict(env_prefix="STORYFORGE_", env_file=".env", extra="ignore")
    app_name: str = "StoryForge"
    database_url: str = "sqlite:///./storyforge.db"
    projects_root: Path = Path("../projects")
    log_level: str = "INFO"
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = ""
    lora_checkpoint: str = ""
    lora_artifacts_root: Path = Path("../models/adapters")
    comfyui_url: str = "http://127.0.0.1:8188"
    draft_image_workflow: Path | None = None
    piper_model: str = ""
    audio_library: str = ""
    moss_python: str = ""
    moss_checkpoint: str = ""
    moss_device: str = "cuda"
    gemini_api_key: str = ""
    gemini_research_model: str = "gemini-3.5-flash-lite"
    gemini_research_fallback_model: str = "gemini-3.1-flash-lite"
    gemini_research_max_output_tokens: int = 8000
    gemini_max_video_references: int = 2


settings = Settings()

