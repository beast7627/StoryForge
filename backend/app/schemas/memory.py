from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field
from app.schemas.patch import NonNullPatch

class MemoryFactCreate(BaseModel):
    category: str = Field(min_length=1, max_length=80)
    subject: str = Field(min_length=1, max_length=160)
    fact: str = Field(min_length=1, max_length=30000)
    source: str = Field(default="user", max_length=300)
    locked: bool = False

class MemoryFactUpdate(NonNullPatch):
    fact: str | None = Field(default=None, min_length=1, max_length=30000)
    locked: bool | None = None

class MemoryFactRead(MemoryFactCreate):
    model_config = ConfigDict(from_attributes=True)
    id: str
    project_id: str
    created_at: datetime
    updated_at: datetime
