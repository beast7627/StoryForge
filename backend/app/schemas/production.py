from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field
from app.database.models import SceneStatus
from app.schemas.patch import NonNullPatch

class SceneCreate(BaseModel):
    chapter_id:str|None=None;position:int=Field(default=1,ge=1);title:str=Field(min_length=1,max_length=200);description:str="";location:str="";time_of_day:str="";mood:str="";action:str="";dialogue:str="";narration:str="";estimated_duration_seconds:int=Field(default=30,ge=1,le=7200)
class SceneUpdate(NonNullPatch):
    position:int|None=Field(default=None,ge=1);title:str|None=None;description:str|None=None;location:str|None=None;time_of_day:str|None=None;mood:str|None=None;action:str|None=None;dialogue:str|None=None;narration:str|None=None;estimated_duration_seconds:int|None=Field(default=None,ge=1,le=7200);status:SceneStatus|None=None;approved:bool|None=None
class SceneRead(SceneCreate):
    model_config=ConfigDict(from_attributes=True);id:str;project_id:str;status:SceneStatus;approved:bool;version:int;created_at:datetime;updated_at:datetime
class ShotCreate(BaseModel):
    position:int=Field(default=1,ge=1);description:str=Field(min_length=1,max_length=50000);visual_prompt:str="";negative_prompt:str="";camera:str="";duration_seconds:float=Field(default=5,gt=0,le=300)
class ShotUpdate(NonNullPatch):
    position:int|None=Field(default=None,ge=1);description:str|None=None;visual_prompt:str|None=None;negative_prompt:str|None=None;camera:str|None=None;duration_seconds:float|None=Field(default=None,gt=0,le=300);approved:bool|None=None
class ShotRead(ShotCreate):
    model_config=ConfigDict(from_attributes=True);id:str;scene_id:str;approved:bool;version:int;created_at:datetime;updated_at:datetime
