from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field

class CharacterCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    role: str = Field(default="", max_length=100)
    appearance: str = Field(default="", max_length=20000)
    personality: str = Field(default="", max_length=20000)
    background: str = Field(default="", max_length=30000)
    voice_description: str = Field(default="", max_length=10000)
    dialogue_style: str = Field(default="", max_length=10000)
    character_arc: str = Field(default="", max_length=30000)

class CharacterRead(CharacterCreate):
    model_config = ConfigDict(from_attributes=True)
    id: str
    project_id: str
    created_at: datetime
    updated_at: datetime

