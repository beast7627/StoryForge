import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.database.models import ScenePlanTrainingExample, Story
from app.production.planner import parse_plan
from app.production.revisions import fingerprint
from app.production.scene_training import plan_metrics, script_digest, snapshot

router = APIRouter(prefix="/trainer/scene-plans", tags=["scene-plan training"])


class Approval(BaseModel):
    source_revision: str = Field(min_length=64, max_length=64)
    corrected_plan_json: str = Field(min_length=1, max_length=200000)


def approved_story(db, story_id):
    story = db.get(Story, story_id)
    if not story:
        raise HTTPException(404, "Story not found")
    try:
        prompt, plan, revision = snapshot(db, story)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return story, prompt, plan, revision


@router.get("/{story_id}/snapshot")
def get_snapshot(story_id: str, db: Session = Depends(get_db)):
    story, prompt, plan, revision = approved_story(db, story_id)
    return {"title": story.title, "source_revision": revision, "prompt": prompt, "plan": plan,
            "target_seconds": story.project.target_duration_seconds}


@router.post("/{story_id}/examples", status_code=201)
def save_example(story_id: str, approval: Approval, db: Session = Depends(get_db)):
    story, prompt, plan, revision = approved_story(db, story_id)
    if approval.source_revision != revision:
        raise HTTPException(409, "The script or plan changed. Reload the draft before approving an example.")
    try:
        corrected = parse_plan(approval.corrected_plan_json).model_dump_json()
    except ValueError as exc:
        raise HTTPException(422, str(exc)[:1600]) from exc
    key = fingerprint([story.id, prompt, corrected])
    target = story.project.target_duration_seconds
    item = ScenePlanTrainingExample(
        project_id=story.project_id, story_id=story.id, title=story.title,
        script_digest=script_digest(story.content), target_seconds=target, prompt=prompt,
        original_plan=json.dumps(plan, ensure_ascii=False), approved_plan=corrected, snapshot_key=key,
    )
    db.add(item)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if db.scalar(select(ScenePlanTrainingExample.id).where(ScenePlanTrainingExample.snapshot_key == key)):
            raise HTTPException(409, "This approved plan is already in the training dataset.") from exc
        raise
    return {"id": item.id, "metrics": plan_metrics(corrected, target)}
