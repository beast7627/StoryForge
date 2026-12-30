from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.database.models import ProjectStatus
from app.schemas.patch import NonNullPatch


class ProjectCreate(BaseModel):
    profile_version_id: str | None = None
    production_prompt: str | None = Field(default=None, min_length=1, max_length=24000)
    name: str = Field(min_length=1, max_length=160)
    story_title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=5000)
    genre: str = Field(default="Drama", max_length=80)
    target_audience: str = Field(default="General", max_length=100)
    language: str = Field(default="English", max_length=40)
    story_length: str = Field(default="Short", max_length=40)
    video_format: str = Field(default="long-form", pattern="^(long-form|short-form)$")
    orientation: str = Field(default="landscape", pattern="^(landscape|portrait|square)$")
    target_duration_minutes: int = Field(default=10, ge=1, le=600)
    target_duration_seconds: int = Field(default=600, ge=15, le=36000)
    visual_style: str = Field(default="Cinematic", max_length=100)
    aspect_ratio: str = Field(default="16:9", pattern=r"^\d{1,2}:\d{1,2}$")
    resolution: str = Field(default="1920x1080", pattern=r"^\d{3,5}x\d{3,5}$")
    frame_rate: int = Field(default=24, ge=1, le=120)
    narration_enabled: bool = True
    dialogue_enabled: bool = True
    subtitles_enabled: bool = True
    production_mode: str = Field(default="manual", pattern="^(manual|semi-automatic|autonomous)$")


class ProjectUpdate(NonNullPatch):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=5000)
    status: ProjectStatus | None = None


class ProjectRead(ProjectCreate):
    model_config = ConfigDict(from_attributes=True)
    id: str
    research_session_id: str | None = None
    status: ProjectStatus
    created_at: datetime
    updated_at: datetime

