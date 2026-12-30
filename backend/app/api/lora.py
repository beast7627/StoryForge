import json
from pathlib import Path
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.database.connection import get_db
from app.database.models import Job, JobStatus, PromptTrainingExample, ScenePlannerSelection, ScenePlanTrainingExample, VideoProfile, VideoProfileVersion
from app.production.lora import (
    COMPARE_JOB, TRAIN_JOB, candidate_name, generate_prompt, ollama_show, readiness, split_examples, workspace_for,
)
from app.production.scene_model import selection
from app.production.scene_training import split_scene_examples

router = APIRouter(prefix="/trainer/lora", tags=["LoRA training"])
ACTIVE = {JobStatus.QUEUED, JobStatus.RUNNING}


class TrainRequest(BaseModel):
    profile_id: str | None = None
    task: Literal["prompt", "scene_plan"] = "prompt"
    confirm_matching_checkpoint: bool
    epochs: int = Field(default=2, ge=1, le=5)
    rank: int = Field(default=8, ge=4, le=32)


class RefineRequest(BaseModel):
    brief: str = Field(min_length=1, max_length=5000)
    initial_prompt: str = Field(min_length=1, max_length=12000)
    reviewed_comparison: bool


class ScenePlannerActivation(BaseModel):
    comparison_id: str
    reviewed_comparison: bool


def planner_view(active):
    return {
        "model": active.model if active and active.model else settings.ollama_model,
        "base_model": settings.ollama_model,
        "training_id": active.training_job_id if active else None,
        "comparison_id": active.comparison_job_id if active else None,
    }


@router.get("/scene-planner")
def scene_planner(db: Session = Depends(get_db)):
    return planner_view(selection(db))


@router.post("/scene-planner/base")
def use_base_scene_planner(db: Session = Depends(get_db)):
    active = selection(db)
    if active:
        active.model = active.training_job_id = active.comparison_job_id = None
        db.commit()
    return planner_view(active)


def job_info(job):
    return {"id": job.id, "status": job.status.value, "progress": job.progress, "message": job.message}


def training_job(db, key):
    job = db.get(Job, key)
    if not job or job.job_type != TRAIN_JOB:
        raise HTTPException(404, "Training run not found")
    return job


def latest_comparison(db, key):
    return db.scalar(select(Job).where(
        Job.job_type == COMPARE_JOB, Job.payload == json.dumps({"training_id": key}),
    ).order_by(Job.created_at.desc(), Job.id.desc()).limit(1))


def run_view(db, job):
    payload = json.loads(job.payload)
    comparison = latest_comparison(db, job.id)
    task = payload.get("task", "prompt")
    return {**job_info(job), "task": task, "profile_id": payload["profile_id"], "base_model": payload["base_model"],
            "candidate": candidate_name(job.id, task), "training_count": len(payload["train_ids"]),
            "held_out_count": len(payload["evaluation_ids"]),
            "comparison": job_info(comparison) if comparison else None}


@router.get("/status")
def status():
    return {"issues": readiness(), "base_model": settings.ollama_model}


@router.get("/runs")
def runs(profile_id: str | None = None, task: Literal["prompt", "scene_plan"] = "prompt",
         db: Session = Depends(get_db)):
    jobs = db.scalars(select(Job).where(Job.job_type == TRAIN_JOB).order_by(Job.created_at.desc()))
    return [run_view(db, job) for job in jobs if
            (payload := json.loads(job.payload)).get("task", "prompt") == task and payload["profile_id"] == profile_id]


@router.post("/runs", status_code=202)
def train(payload: TrainRequest, db: Session = Depends(get_db)):
    if payload.task == "prompt" and (not payload.profile_id or not db.get(VideoProfile, payload.profile_id)):
        raise HTTPException(404, "Video profile not found")
    if payload.task == "scene_plan" and payload.profile_id is not None:
        raise HTTPException(422, "Scene-planner training uses the separate scene-plan dataset.")
    if not payload.confirm_matching_checkpoint:
        raise HTTPException(422, "Confirm the checkpoint matches the configured Ollama base model.")
    try:
        if payload.task == "scene_plan":
            rows = db.scalars(select(ScenePlanTrainingExample).order_by(ScenePlanTrainingExample.id))
            train_ids, evaluation_ids = split_scene_examples(rows)
        else:
            rows = db.scalars(select(PromptTrainingExample).join(VideoProfileVersion).where(
                VideoProfileVersion.profile_id == payload.profile_id,
            ).order_by(PromptTrainingExample.id))
            train_ids, evaluation_ids = split_examples(rows)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    issues = readiness()
    if issues:
        raise HTTPException(503, " ".join(issues))
    if db.scalar(select(Job.id).where(Job.job_type == TRAIN_JOB, Job.status.in_(ACTIVE)).limit(1)):
        raise HTTPException(409, "A LoRA training job is already queued or running.")
    job = Job(job_type=TRAIN_JOB, max_attempts=1, message="LoRA training queued", payload=json.dumps({
        "profile_id": payload.profile_id, "task": payload.task, "base_model": settings.ollama_model.strip(),
        "checkpoint": str(Path(settings.lora_checkpoint).expanduser().resolve()),
        "train_ids": train_ids, "evaluation_ids": evaluation_ids, "epochs": payload.epochs, "rank": payload.rank,
    }))
    db.add(job)
    db.commit()
    return run_view(db, job)


@router.post("/runs/{key}/compare", status_code=202)
def compare(key: str, db: Session = Depends(get_db)):
    job = training_job(db, key)
    if job.status != JobStatus.COMPLETED:
        raise HTTPException(409, "Wait for the candidate to finish importing.")
    comparison = latest_comparison(db, key)
    if comparison and comparison.status in ACTIVE:
        return job_info(comparison)
    comparison = Job(job_type=COMPARE_JOB, max_attempts=1, message="Held-out comparison queued",
                     payload=json.dumps({"training_id": key}))
    db.add(comparison)
    db.commit()
    return job_info(comparison)


def comparison_result(db, key, expected_id=None):
    training_job(db, key)
    comparison = latest_comparison(db, key)
    if not comparison or comparison.status != JobStatus.COMPLETED or (expected_id and comparison.id != expected_id):
        raise HTTPException(409, "Run the held-out comparison first.")
    path = workspace_for(key) / f"comparison-{comparison.id}.json"
    if not path.is_file():
        raise HTTPException(409, "The comparison artifact is missing. Rerun the comparison.")
    return json.loads(path.read_text(encoding="utf-8"))


@router.get("/runs/{key}/comparison")
def comparison(key: str, db: Session = Depends(get_db)):
    return comparison_result(db, key)


@router.post("/runs/{key}/activate-scene-planner")
async def activate_scene_planner(key: str, payload: ScenePlannerActivation, db: Session = Depends(get_db)):
    job = training_job(db, key)
    if json.loads(job.payload).get("task") != "scene_plan":
        raise HTTPException(422, "Only a scene-planning candidate can be selected here.")
    if not payload.reviewed_comparison:
        raise HTTPException(409, "Review the held-out comparison before selecting the candidate.")
    comparison = latest_comparison(db, key)
    if job.status != JobStatus.COMPLETED or not comparison or comparison.id != payload.comparison_id:
        raise HTTPException(409, "Open the latest completed comparison before selecting this candidate.")
    results = comparison_result(db, key, expected_id=payload.comparison_id)
    if not any(case["candidate"].get("valid_plan") and not case["candidate"].get("truncated") for case in results):
        raise HTTPException(409, "The candidate needs at least one complete, valid held-out plan.")
    model = candidate_name(key, "scene_plan")
    try:
        await ollama_show(model)
    except (httpx.HTTPError, RuntimeError) as exc:
        raise HTTPException(503, "This candidate is unavailable in Ollama. The current planner is unchanged.") from exc
    latest = latest_comparison(db, key)
    if not latest or latest.id != payload.comparison_id or latest.status != JobStatus.COMPLETED:
        raise HTTPException(409, "The comparison changed. Review the latest results first.")
    active = selection(db)
    if not active:
        active = ScenePlannerSelection(id=1)
        db.add(active)
    active.model = model
    active.training_job_id = job.id
    active.comparison_job_id = comparison.id
    db.commit()
    return planner_view(active)


@router.post("/runs/{key}/refine")
async def refine(key: str, payload: RefineRequest, db: Session = Depends(get_db)):
    if json.loads(training_job(db, key).payload).get("task") == "scene_plan":
        raise HTTPException(422, "This candidate produces scene plans. Review its held-out plans instead.")
    comparison_result(db, key)
    if not payload.reviewed_comparison:
        raise HTTPException(409, "Review the side-by-side comparison before trying the candidate.")
    prompt = "Improve this production prompt for the brief.\nBrief: " + payload.brief + "\nInitial prompt:\n" + payload.initial_prompt
    try:
        return await generate_prompt(candidate_name(key), prompt)
    except (httpx.HTTPError, RuntimeError) as exc:
        raise HTTPException(503, "The candidate is unavailable in Ollama.") from exc
