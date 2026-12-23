from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.database.models import JobStatus


class JobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    project_id: str | None
    job_type: str
    status: JobStatus
    progress: float
    message: str
    cancellable: bool
    attempts: int
    max_attempts: int
    cancel_requested: bool
    worker_id: str | None
    heartbeat_at: datetime | None
    created_at: datetime
    updated_at: datetime

