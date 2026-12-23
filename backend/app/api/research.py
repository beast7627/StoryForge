import json
import re
from urllib.parse import urlparse
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.database.connection import SessionLocal, get_db
from app.database.models import AuditEvent, Job, JobStatus, MemoryFact, Project, ResearchSession, Story
from app.schemas.project import ProjectRead
from app.schemas.research import CreateProjectsRequest, ResearchCreate, ResearchRead

router = APIRouter(prefix="/research", tags=["research"])


def serialize(session: ResearchSession) -> ResearchRead:
    return ResearchRead(
        id=session.id,
        topic=session.topic,
        instructions=session.instructions,
        source_urls=json.loads(session.source_urls or "[]"),
        requested_video_types=json.loads(session.requested_video_types or "[]"),
        idea_count=session.idea_count,
        research_depth=session.research_depth,
        status=session.status,
        report=json.loads(session.report or "{}"),
        error=session.error,
        model=session.model,
        created_at=session.created_at,
        updated_at=session.updated_at,
    )


def require_session(db: Session, session_id: str) -> ResearchSession:
    session = db.get(ResearchSession, session_id)
    if not session:
        raise HTTPException(404, "Research session not found")
    return session


def create_project_folders(project_id: str) -> None:
    root = settings.projects_root.resolve()
    directory = (root / project_id).resolve()
    if root not in directory.parents:
        raise HTTPException(400, "Invalid project path")
    for child in ("story", "characters", "locations", "chapters", "scenes", "shots", "images", "videos", "audio", "subtitles", "renders", "manifests", "exports"):
        (directory / child).mkdir(parents=True, exist_ok=True)


def parse_json(text: str) -> dict[str, Any]:
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.IGNORECASE)
    try:
        result = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise HTTPException(502, f"Gemini returned an invalid research report: {exc.msg}") from exc
    if not isinstance(result, dict) or not isinstance(result.get("ideas"), list):
        raise HTTPException(502, "Gemini research report did not contain video ideas")
    for index, idea in enumerate(result["ideas"], 1):
        if isinstance(idea, dict):
            idea.setdefault("id", f"idea-{index}")
    return result


def research_prompt(session: ResearchSession) -> str:
    urls = json.loads(session.source_urls or "[]")
    kinds = json.loads(session.requested_video_types or "[]")
    limits = {"quick": (8, 8, 8), "standard": (15, 12, 15), "deep": (25, 20, 25)}
    claim_limit, source_limit, outline_limit = limits[session.research_depth]
    return f"""Research this topic using Google Search and the supplied references.

Topic: {session.topic}
Creator instructions: {session.instructions or 'None'}
Reference URLs: {json.dumps(urls)}
Requested video types: {json.dumps(kinds)}
Research depth: {session.research_depth}
Number of ideas: {session.idea_count}

Prefer primary sources, then reputable reporting. Separate facts, reports, conflicts, and speculation. Cite every factual claim with source URLs. Paraphrase; never copy scripts or articles. Be concise: at most {claim_limit} items in each claim section, {source_limit} best sources, and {outline_limit} short outline points across each idea. Return exactly {session.idea_count} distinct ideas.

Return only valid JSON with this structure:
{{
  "summary": "research overview",
  "confirmed_facts": [{{"claim":"...","source_urls":["https://..."],"confidence":"high|medium|low"}}],
  "reported_claims": [{{"claim":"...","source_urls":["https://..."],"confidence":"high|medium|low"}}],
  "rumors_and_theories": [{{"claim":"...","source_urls":["https://..."],"warning":"..."}}],
  "conflicts": [{{"topic":"...","positions":["..."],"source_urls":["https://..."]}}],
  "sources": [{{"url":"https://...","title":"...","publisher":"...","published_at":"date or unknown","source_type":"official|reporting|reference|creator|other"}}],
  "ideas": [{{"id":"idea-1","title":"...","angle":"...","video_type":"...","premise":"...","outline":["..."],"source_urls":["https://..."],"fact_safety_notes":["..."]}}]
}}
"""


def output_token_limit(session: ResearchSession) -> int:
    depth_limit = {"quick": 3000, "standard": 5000, "deep": 8000}[session.research_depth]
    return min(depth_limit, settings.gemini_research_max_output_tokens)


def research_parts(session: ResearchSession) -> list[dict[str, Any]]:
    parts: list[dict[str, Any]] = [{"text": research_prompt(session)}]
    video_count = 0
    for url in json.loads(session.source_urls or "[]"):
        hostname = (urlparse(url).hostname or "").lower()
        if (hostname == "youtu.be" or hostname.endswith("youtube.com")) and video_count < settings.gemini_max_video_references:
            parts.append({"file_data": {"file_uri": url}})
            video_count += 1
    return parts


@router.post("", response_model=ResearchRead, status_code=status.HTTP_201_CREATED)
def create_research(payload: ResearchCreate, db: Session = Depends(get_db)):
    session = ResearchSession(
        topic=payload.topic,
        instructions=payload.instructions,
        source_urls=json.dumps([str(url) for url in payload.source_urls]),
        requested_video_types=json.dumps(payload.requested_video_types),
        idea_count=payload.idea_count,
        research_depth=payload.research_depth,
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    return serialize(session)


@router.get("", response_model=list[ResearchRead])
def list_research(db: Session = Depends(get_db)):
    return [serialize(item) for item in db.scalars(select(ResearchSession).order_by(ResearchSession.updated_at.desc()))]


@router.get("/{session_id}", response_model=ResearchRead)
def get_research(session_id: str, db: Session = Depends(get_db)):
    return serialize(require_session(db, session_id))


async def request_research_report(session: ResearchSession) -> dict[str, Any]:
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.gemini_research_model}:generateContent"
    payload = {
        "contents": [{"role": "user", "parts": research_parts(session)}],
        "tools": [{"google_search": {}}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "maxOutputTokens": output_token_limit(session),
            "temperature": 0.2,
        },
    }
    async with httpx.AsyncClient(timeout=180) as client:
        response = await client.post(endpoint, params={"key": settings.gemini_api_key}, json=payload)
    try:
        response.raise_for_status()
        body = response.json()
        text = body["candidates"][0]["content"]["parts"][0]["text"]
        report = parse_json(text)
    except HTTPException as exc:
        raise RuntimeError(str(exc.detail)) from exc
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
        detail = str(exc)
        if isinstance(exc, httpx.HTTPStatusError):
            try:detail = exc.response.json().get("error", {}).get("message", detail)
            except ValueError:pass
        raise RuntimeError(f"Gemini research failed: {detail}") from exc
    report["usage"] = body.get("usageMetadata", {})
    report["grounding_metadata"] = body.get("candidates", [{}])[0].get("groundingMetadata", {})
    return report


async def execute_research_job(job_id: str, session_id: str) -> None:
    with SessionLocal() as db:
        job=db.get(Job,job_id);session=db.get(ResearchSession,session_id)
        if not job or not session:raise RuntimeError("Research job or session no longer exists")
        previous_report=session.report;had_report=bool(json.loads(previous_report or "{}"))
        session.status="researching";session.error="";session.model=settings.gemini_research_model;job.progress=10;job.message="Gemini is analyzing sources and searching the web";db.commit()
        try:
            if job.cancel_requested:raise RuntimeError("Research cancelled before execution")
            report=await request_research_report(session)
            db.refresh(job)
            if job.cancel_requested:
                job.status=JobStatus.CANCELLED;job.message="Research cancelled";session.status="complete" if had_report else "draft";session.report=previous_report
            else:
                session.report=json.dumps(report);session.status="complete";job.status=JobStatus.COMPLETED;job.progress=100;job.message="Research completed"
                db.add(AuditEvent(action="research.completed",entity_type="research_session",entity_id=session.id,detail=session.topic))
            db.commit()
        except Exception as exc:
            db.rollback();job=db.get(Job,job_id);session=db.get(ResearchSession,session_id)
            if job:job.status=JobStatus.FAILED;job.message=str(exc)[:2000]
            if session:session.status="complete" if had_report else "failed";session.report=previous_report;session.error=str(exc)[:2000]
            db.commit()


@router.post("/{session_id}/run", response_model=ResearchRead, status_code=202)
def run_research(session_id: str, db: Session = Depends(get_db)):
    session = require_session(db, session_id)
    if session.status in {"queued","researching"}:
        raise HTTPException(409, "This research session is already running")
    if not settings.gemini_api_key:
        raise HTTPException(503, "Gemini research is not configured. Set STORYFORGE_GEMINI_API_KEY in backend/.env and restart the API.")
    job=Job(job_type="research.generate",message="Research queued for worker",payload=json.dumps({"session_id":session.id}),max_attempts=2)
    session.status="queued";session.error="";session.model=settings.gemini_research_model;db.add(job);db.commit();db.refresh(session);return serialize(session)


@router.post("/{session_id}/projects", response_model=list[ProjectRead], status_code=201)
def create_projects(session_id: str, payload: CreateProjectsRequest, db: Session = Depends(get_db)):
    session = require_session(db, session_id)
    if session.status != "complete":
        raise HTTPException(409, "Complete and review the research before creating projects")
    report = json.loads(session.report or "{}")
    ideas = {str(idea.get("id")): idea for idea in report.get("ideas", []) if isinstance(idea, dict)}
    missing = [idea_id for idea_id in payload.idea_ids if idea_id not in ideas]
    if missing:
        raise HTTPException(400, f"Unknown research ideas: {', '.join(missing)}")
    preset = {"landscape": ("16:9", "1920x1080"), "portrait": ("9:16", "1080x1920"), "square": ("1:1", "1080x1080")}
    aspect_ratio, resolution = preset[payload.orientation]
    projects = []
    for idea_id in dict.fromkeys(payload.idea_ids):
        idea = ideas[idea_id]
        project = Project(
            name=str(idea.get("title") or session.topic)[:160],
            story_title=str(idea.get("title") or session.topic)[:200],
            description=str(idea.get("premise") or idea.get("angle") or "")[:5000],
            genre="Documentary",
            video_format=payload.video_format,
            orientation=payload.orientation,
            target_duration_seconds=payload.target_duration_seconds,
            target_duration_minutes=max(1, (payload.target_duration_seconds + 59) // 60),
            aspect_ratio=aspect_ratio,
            resolution=resolution,
            research_session_id=session.id,
        )
        db.add(project)
        db.flush()
        create_project_folders(project.id)
        outline="\n".join(f"{index}. {point}" for index,point in enumerate(idea.get("outline",[]),1))
        db.add(Story(project_id=project.id,title=project.story_title,premise=project.description,outline=outline))
        for fact in report.get("confirmed_facts",[]):
            if not isinstance(fact,dict) or not fact.get("claim"):continue
            urls=fact.get("source_urls") or []
            db.add(MemoryFact(project_id=project.id,category="research",subject=session.topic[:160],fact=str(fact["claim"])[:30000],source=(str(urls[0]) if urls else "Gemini grounded research")[:300],locked=True))
        db.add(AuditEvent(action="project.created_from_research", entity_type="project", entity_id=project.id, detail=idea_id))
        projects.append(project)
    db.commit()
    for project in projects:
        db.refresh(project)
    return projects
