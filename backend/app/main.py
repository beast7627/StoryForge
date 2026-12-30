from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import assets, audio_mixing, audio_subtitles, backups, characters, dashboard, drafts, images, improvement, jobs, memory, models, orchestration, planning, production, projects, rendering, research, stories, system, timelines, videos, voices
from app.core.logging import configure_logging
from app.database.migrations import upgrade_database
from app.database.connection import SessionLocal
from app.jobs.manager import recover_interrupted_jobs
from app.api import lora, project_data_check, scene_training, trainer


@asynccontextmanager
async def lifespan(_: FastAPI):
    configure_logging()
    upgrade_database()
    with SessionLocal() as db:
        recover_interrupted_jobs(db)
    yield


app = FastAPI(title="StoryForge API", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_origin_regex=r"http://192\.168\.\d{1,3}\.\d{1,3}:3000",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(system.router, prefix="/api/v1")
app.include_router(trainer.router, prefix="/api/v1")
app.include_router(lora.router, prefix="/api/v1")
app.include_router(scene_training.router, prefix="/api/v1")
app.include_router(dashboard.router, prefix="/api/v1")
app.include_router(project_data_check.router, prefix="/api/v1")
app.include_router(projects.router, prefix="/api/v1")
app.include_router(jobs.router, prefix="/api/v1")
app.include_router(stories.router, prefix="/api/v1")
app.include_router(characters.router, prefix="/api/v1")
app.include_router(memory.router, prefix="/api/v1")
app.include_router(models.router, prefix="/api/v1")
app.include_router(improvement.router, prefix="/api/v1")
app.include_router(production.router, prefix="/api/v1")
app.include_router(drafts.router, prefix="/api/v1")
app.include_router(images.router, prefix="/api/v1")
app.include_router(audio_subtitles.router, prefix="/api/v1")
app.include_router(rendering.router, prefix="/api/v1")
app.include_router(orchestration.router, prefix="/api/v1")
app.include_router(planning.router, prefix="/api/v1")
app.include_router(videos.router, prefix="/api/v1")
app.include_router(voices.router, prefix="/api/v1")
app.include_router(timelines.router, prefix="/api/v1")
app.include_router(audio_mixing.router, prefix="/api/v1")
app.include_router(backups.router, prefix="/api/v1")
app.include_router(assets.router, prefix="/api/v1")
app.include_router(research.router, prefix="/api/v1")

