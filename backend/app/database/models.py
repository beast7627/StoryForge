import enum
import uuid
from datetime import datetime, timezone

from sqlalchemy import BigInteger, Boolean, DateTime, Enum, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.connection import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ProjectStatus(str, enum.Enum):
    DRAFT = "draft"
    ACTIVE = "active"
    COMPLETED = "completed"
    ARCHIVED = "archived"


class JobStatus(str, enum.Enum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class Project(Base):
    __tablename__ = "projects"
    creative_brief: Mapped["ProjectCreativeBrief | None"] = relationship(uselist=False, passive_deletes=True)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(160), index=True)
    story_title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    genre: Mapped[str] = mapped_column(String(80), default="Drama")
    target_audience: Mapped[str] = mapped_column(String(100), default="General")
    language: Mapped[str] = mapped_column(String(40), default="English")
    story_length: Mapped[str] = mapped_column(String(40), default="Short")
    video_format: Mapped[str] = mapped_column(String(30), default="long-form", index=True)
    orientation: Mapped[str] = mapped_column(String(20), default="landscape", index=True)
    target_duration_minutes: Mapped[int] = mapped_column(Integer, default=10)
    target_duration_seconds: Mapped[int] = mapped_column(Integer, default=600)
    visual_style: Mapped[str] = mapped_column(String(100), default="Cinematic")
    aspect_ratio: Mapped[str] = mapped_column(String(20), default="16:9")
    resolution: Mapped[str] = mapped_column(String(20), default="1920x1080")
    frame_rate: Mapped[int] = mapped_column(Integer, default=24)
    narration_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    dialogue_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    subtitles_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    production_mode: Mapped[str] = mapped_column(String(30), default="manual")
    status: Mapped[ProjectStatus] = mapped_column(Enum(ProjectStatus), default=ProjectStatus.DRAFT, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    research_session_id: Mapped[str | None] = mapped_column(ForeignKey("research_sessions.id"), nullable=True, index=True)
    jobs: Mapped[list["Job"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    stories: Mapped[list["Story"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    characters: Mapped[list["Character"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    memory_facts: Mapped[list["MemoryFact"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    scenes: Mapped[list["Scene"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    assets: Mapped[list["Asset"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    production_runs: Mapped[list["ProductionRun"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    timelines: Mapped[list["Timeline"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    feedback_items: Mapped[list["Feedback"]] = relationship(back_populates="project", cascade="all, delete-orphan")


class ResearchSession(Base):
    __tablename__ = "research_sessions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    topic: Mapped[str] = mapped_column(String(500), index=True)
    instructions: Mapped[str] = mapped_column(Text, default="")
    source_urls: Mapped[str] = mapped_column(Text, default="[]")
    requested_video_types: Mapped[str] = mapped_column(Text, default="[]")
    idea_count: Mapped[int] = mapped_column(Integer, default=5)
    research_depth: Mapped[str] = mapped_column(String(20), default="standard")
    status: Mapped[str] = mapped_column(String(30), default="draft", index=True)
    report: Mapped[str] = mapped_column(Text, default="{}")
    error: Mapped[str] = mapped_column(Text, default="")
    model: Mapped[str] = mapped_column(String(100), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Story(Base):
    __tablename__ = "stories"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    premise: Mapped[str] = mapped_column(Text, default="")
    outline: Mapped[str] = mapped_column(Text, default="")
    content: Mapped[str] = mapped_column(Text, default="")
    approved: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    project: Mapped[Project] = relationship(back_populates="stories")
    chapters: Mapped[list["Chapter"]] = relationship(back_populates="story", cascade="all, delete-orphan", order_by="Chapter.position")


class Chapter(Base):
    __tablename__ = "chapters"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    story_id: Mapped[str] = mapped_column(ForeignKey("stories.id"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=1)
    title: Mapped[str] = mapped_column(String(200))
    summary: Mapped[str] = mapped_column(Text, default="")
    content: Mapped[str] = mapped_column(Text, default="")
    approved: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    story: Mapped[Story] = relationship(back_populates="chapters")


class Character(Base):
    __tablename__ = "characters"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String(160), index=True)
    role: Mapped[str] = mapped_column(String(100), default="")
    appearance: Mapped[str] = mapped_column(Text, default="")
    personality: Mapped[str] = mapped_column(Text, default="")
    background: Mapped[str] = mapped_column(Text, default="")
    voice_description: Mapped[str] = mapped_column(Text, default="")
    dialogue_style: Mapped[str] = mapped_column(Text, default="")
    character_arc: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    project: Mapped[Project] = relationship(back_populates="characters")


class MemoryFact(Base):
    __tablename__ = "memory_facts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    category: Mapped[str] = mapped_column(String(80), index=True)
    subject: Mapped[str] = mapped_column(String(160), index=True)
    fact: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(300), default="user")
    locked: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    project: Mapped[Project] = relationship(back_populates="memory_facts")


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id"), index=True)
    job_type: Mapped[str] = mapped_column(String(80), index=True)
    status: Mapped[JobStatus] = mapped_column(Enum(JobStatus), default=JobStatus.QUEUED, index=True)
    progress: Mapped[float] = mapped_column(Float, default=0)
    message: Mapped[str] = mapped_column(Text, default="")
    cancellable: Mapped[bool] = mapped_column(Boolean, default=True)
    payload: Mapped[str] = mapped_column(Text, default="{}")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    worker_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    project: Mapped[Project | None] = relationship(back_populates="jobs")


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    action: Mapped[str] = mapped_column(String(80), index=True)
    entity_type: Mapped[str] = mapped_column(String(80))
    entity_id: Mapped[str] = mapped_column(String(80), index=True)
    detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


Index("ix_audit_entity", AuditEvent.entity_type, AuditEvent.entity_id)

class Feedback(Base):
    __tablename__ = "feedback"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    source_text: Mapped[str] = mapped_column(Text)
    corrected_text: Mapped[str] = mapped_column(Text)
    notes: Mapped[str] = mapped_column(Text, default="")
    approved_for_training: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    project: Mapped[Project] = relationship(back_populates="feedback_items")

class TrainingDataset(Base):
    __tablename__ = "training_datasets"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(160))
    example_count: Mapped[int] = mapped_column(Integer, default=0)
    manifest: Mapped[str] = mapped_column(Text, default="[]")
    validated: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

class ModelVersion(Base):
    __tablename__ = "model_versions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(160), index=True)
    provider: Mapped[str] = mapped_column(String(80))
    base_model: Mapped[str] = mapped_column(String(300))
    artifact_path: Mapped[str] = mapped_column(String(500), default="")
    evaluation_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    promoted: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

class SceneStatus(str, enum.Enum):
    DRAFT = "draft"
    READY = "ready"
    GENERATING = "generating"
    COMPLETED = "completed"
    FAILED = "failed"

class Scene(Base):
    __tablename__ = "scenes"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    chapter_id: Mapped[str | None] = mapped_column(ForeignKey("chapters.id"), index=True, nullable=True)
    position: Mapped[int] = mapped_column(Integer, default=1, index=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    location: Mapped[str] = mapped_column(String(200), default="")
    time_of_day: Mapped[str] = mapped_column(String(80), default="")
    mood: Mapped[str] = mapped_column(String(120), default="")
    action: Mapped[str] = mapped_column(Text, default="")
    dialogue: Mapped[str] = mapped_column(Text, default="")
    narration: Mapped[str] = mapped_column(Text, default="")
    estimated_duration_seconds: Mapped[int] = mapped_column(Integer, default=30)
    status: Mapped[SceneStatus] = mapped_column(Enum(SceneStatus), default=SceneStatus.DRAFT, index=True)
    approved: Mapped[bool] = mapped_column(Boolean, default=False)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    shots: Mapped[list["Shot"]] = relationship(back_populates="scene", cascade="all, delete-orphan", order_by="Shot.position")
    project: Mapped[Project] = relationship(back_populates="scenes")

class Shot(Base):
    __tablename__ = "shots"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    scene_id: Mapped[str] = mapped_column(ForeignKey("scenes.id"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=1)
    description: Mapped[str] = mapped_column(Text)
    visual_prompt: Mapped[str] = mapped_column(Text, default="")
    negative_prompt: Mapped[str] = mapped_column(Text, default="")
    camera: Mapped[str] = mapped_column(String(200), default="")
    duration_seconds: Mapped[float] = mapped_column(Float, default=5)
    approved: Mapped[bool] = mapped_column(Boolean, default=False)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    scene: Mapped[Scene] = relationship(back_populates="shots")
    assets: Mapped[list["Asset"]] = relationship(back_populates="shot", cascade="all, delete-orphan")

class Asset(Base):
    __tablename__ = "assets"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    shot_id: Mapped[str | None] = mapped_column(ForeignKey("shots.id"), index=True, nullable=True)
    asset_type: Mapped[str] = mapped_column(String(50), index=True)
    relative_path: Mapped[str] = mapped_column(String(500))
    provider: Mapped[str] = mapped_column(String(100), default="user")
    provenance: Mapped[str] = mapped_column(Text, default="{}")
    stale: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    approved: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    shot: Mapped[Shot | None] = relationship(back_populates="assets")
    project: Mapped[Project] = relationship(back_populates="assets")

class ProductionRun(Base):
    __tablename__="production_runs"
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid.uuid4()))
    project_id:Mapped[str]=mapped_column(ForeignKey("projects.id"),index=True)
    mode:Mapped[str]=mapped_column(String(30),default="manual")
    stage:Mapped[str]=mapped_column(String(50),default="story")
    state:Mapped[str]=mapped_column(String(30),default="running",index=True)
    progress:Mapped[float]=mapped_column(Float,default=0)
    report:Mapped[str]=mapped_column(Text,default="{}")
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=utcnow)
    updated_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=utcnow,onupdate=utcnow)
    project:Mapped[Project]=relationship(back_populates="production_runs")

class Timeline(Base):
    __tablename__="timelines"
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid.uuid4()))
    project_id:Mapped[str]=mapped_column(ForeignKey("projects.id"),index=True)
    name:Mapped[str]=mapped_column(String(200));kind:Mapped[str]=mapped_column(String(30),default="movie")
    resolution:Mapped[str]=mapped_column(String(20),default="1920x1080");frame_rate:Mapped[int]=mapped_column(Integer,default=24)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=utcnow);updated_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=utcnow,onupdate=utcnow)
    items:Mapped[list["TimelineItem"]]=relationship(back_populates="timeline",cascade="all, delete-orphan",order_by="TimelineItem.position")
    project:Mapped[Project]=relationship(back_populates="timelines")
class TimelineItem(Base):
    __tablename__="timeline_items"
    id:Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid.uuid4()));timeline_id:Mapped[str]=mapped_column(ForeignKey("timelines.id"),index=True);asset_id:Mapped[str]=mapped_column(ForeignKey("assets.id"),index=True);position:Mapped[int]=mapped_column(Integer);track:Mapped[str]=mapped_column(String(30));start_seconds:Mapped[float]=mapped_column(Float,default=0);duration_seconds:Mapped[float]=mapped_column(Float,default=0);transition:Mapped[str]=mapped_column(String(50),default="cut")
    timeline:Mapped[Timeline]=relationship(back_populates="items")


class VideoProfile(Base):
    __tablename__ = "video_profiles"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(160))
    active_version_id: Mapped[str | None] = mapped_column(String(36), nullable=True)


class VideoProfileVersion(Base):
    __tablename__ = "video_profile_versions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    profile_id: Mapped[str] = mapped_column(ForeignKey("video_profiles.id"), index=True)
    guidelines: Mapped[str] = mapped_column(Text)
    references_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ProjectCreativeBrief(Base):
    __tablename__ = "project_creative_briefs"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    version_id: Mapped[str] = mapped_column(ForeignKey("video_profile_versions.id"))
    prompt: Mapped[str] = mapped_column(Text)


class PromptTrainingExample(Base):
    __tablename__ = "prompt_training_examples"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    version_id: Mapped[str] = mapped_column(ForeignKey("video_profile_versions.id"), index=True)
    context: Mapped[str] = mapped_column(Text)
    generated: Mapped[str] = mapped_column(Text)
    approved: Mapped[str] = mapped_column(Text)


class ScenePlanTrainingExample(Base):
    __tablename__ = "scene_plan_training_examples"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    story_id: Mapped[str] = mapped_column(ForeignKey("stories.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    script_digest: Mapped[str] = mapped_column(String(64), index=True)
    target_seconds: Mapped[int] = mapped_column(Integer)
    prompt: Mapped[str] = mapped_column(Text)
    original_plan: Mapped[str] = mapped_column(Text)
    approved_plan: Mapped[str] = mapped_column(Text)
    snapshot_key: Mapped[str] = mapped_column(String(64), unique=True)


class ScenePlannerSelection(Base):
    __tablename__ = "scene_planner_selection"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    training_job_id: Mapped[str | None] = mapped_column(ForeignKey("jobs.id"), nullable=True)
    comparison_job_id: Mapped[str | None] = mapped_column(ForeignKey("jobs.id"), nullable=True)
    model: Mapped[str | None] = mapped_column(String(255), nullable=True)


class ProjectBackup(Base):
    __tablename__ = "project_backups"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id: Mapped[str] = mapped_column(String(36), index=True)
    project_name: Mapped[str] = mapped_column(String(160))
    filename: Mapped[str] = mapped_column(String(255), unique=True)
    reason: Mapped[str] = mapped_column(String(80))
    item_label: Mapped[str | None] = mapped_column(String(200), nullable=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    review_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    kept_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

