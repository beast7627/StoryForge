from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field
from app.schemas.patch import NonNullPatch

class StoryCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    premise: str = Field(default="", max_length=20000)
    outline: str = Field(default="", max_length=100000)
    content: str = Field(default="", max_length=1000000)

class StoryUpdate(NonNullPatch):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    premise: str | None = Field(default=None, max_length=20000)
    outline: str | None = Field(default=None, max_length=100000)
    content: str | None = Field(default=None, max_length=1000000)
    approved: bool | None = None

class StoryRead(StoryCreate):
    model_config = ConfigDict(from_attributes=True)
    id: str
    project_id: str
    approved: bool
    created_at: datetime
    updated_at: datetime

class ChapterCreate(BaseModel):
    position: int = Field(default=1, ge=1)
    title: str = Field(min_length=1, max_length=200)
    summary: str = Field(default="", max_length=20000)
    content: str = Field(default="", max_length=300000)

class ChapterRead(ChapterCreate):
    model_config = ConfigDict(from_attributes=True)
    id: str
    story_id: str
    approved: bool
    created_at: datetime
    updated_at: datetime

class GenerationRequest(BaseModel):
    operation: str = Field(pattern="^(premise|outline|continue|rewrite|expand|shorten|dialogue|pacing|tone|continuity)$")
    instruction: str = Field(default="", max_length=10000)

