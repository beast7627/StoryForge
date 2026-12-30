from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator


class ResearchCreate(BaseModel):
    topic: str = Field(min_length=3, max_length=500)
    instructions: str = Field(default="", max_length=2000)
    source_urls: list[HttpUrl] = Field(default_factory=list, max_length=20)
    requested_video_types: list[str] = Field(default_factory=lambda: ["explanation", "theory"], max_length=12)
    idea_count: int = Field(default=5, ge=1, le=12)
    research_depth: str = Field(default="standard", pattern="^(quick|standard|deep)$")

    @field_validator("requested_video_types")
    @classmethod
    def clean_types(cls, values: list[str]) -> list[str]:
        cleaned = [value.strip()[:80] for value in values if value.strip()]
        return list(dict.fromkeys(cleaned))

    @field_validator("source_urls")
    @classmethod
    def unique_urls(cls, values: list[HttpUrl]) -> list[HttpUrl]:
        return list(dict.fromkeys(values))


class ResearchRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    topic: str
    instructions: str
    source_urls: list[str]
    requested_video_types: list[str]
    idea_count: int
    research_depth: str
    status: str
    report: dict[str, Any]
    error: str
    model: str
    created_at: datetime
    updated_at: datetime


class CreateProjectsRequest(BaseModel):
    profile_version_id: str | None = None
    idea_ids: list[str] = Field(min_length=1, max_length=12)
    video_format: str = Field(default="long-form", pattern="^(long-form|short-form)$")
    orientation: str = Field(default="landscape", pattern="^(landscape|portrait|square)$")
    target_duration_seconds: int = Field(default=600, ge=15, le=36000)
