import json
import re
from urllib.parse import urlparse
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.jobs.manager import settle_research_session
from app.api.trainer import Brief, build_prompt, version_or_404
from app.database.models import ProjectCreativeBrief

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
    if not isinstance(result, dict) or not isinstance(result.get("ideas"), list) or not result["ideas"]:
        raise HTTPException(502, "Gemini research report did not contain video ideas")
    if result.get("summary") is not None and not isinstance(result["summary"], str):
        raise HTTPException(502, "Gemini returned an invalid research summary")
    ids = set()
    for index, idea in enumerate(result["ideas"], 1):
        if not isinstance(idea, dict):
            raise HTTPException(502, f"Gemini returned an invalid video idea at position {index}")
        idea_id = idea.setdefault("id", f"idea-{index}")
        if not isinstance(idea_id, str) or not idea_id.strip() or idea_id in ids:
            raise HTTPException(502, f"Gemini returned a missing or duplicate video idea ID at position {index}")
        ids.add(idea_id)
        for field in ("title", "angle", "video_type", "premise"):
            if idea.get(field) is not None and not isinstance(idea[field], str):
                raise HTTPException(502, f"Gemini returned an invalid {field} for video idea {index}")
        for field in ("outline", "source_urls", "fact_safety_notes"):
            if field in idea and (not isinstance(idea[field], list) or any(not isinstance(x, str) for x in idea[field])):
                raise HTTPException(502, f"Gemini returned an invalid {field} for video idea {index}")
    for field in ("confirmed_facts", "reported_claims", "rumors_and_theories", "conflicts", "sources"):
        entries = result.get(field, [])
        if not isinstance(entries, list) or any(not isinstance(item, dict) for item in entries):
            raise HTTPException(502, f"Gemini returned an invalid {field} section")
        for item in entries:
            for text_field in ("claim", "confidence", "warning", "topic", "url", "title", "publisher", "published_at", "source_type"):
                if item.get(text_field) is not None and not isinstance(item[text_field], str):
                    raise HTTPException(502, f"Gemini returned an invalid {text_field} in {field}")
            for array in ("source_urls", "positions"):
                if array in item or (field == "conflicts" and array == "positions"):
                    values = item.get(array)
                    if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
                        raise HTTPException(502, f"Gemini returned invalid {array} in {field}")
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
        if (hostname in {"youtu.be", "youtube.com"} or hostname.endswith(".youtube.com")) and video_count < settings.gemini_max_video_references:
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


async def request_research_report(session: ResearchSession, should_cancel=None) -> dict[str, Any]:
    payload = {
        "contents": [{"role": "user", "parts": research_parts(session)}],
        "tools": [{"google_search": {}}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "maxOutputTokens": output_token_limit(session),
            "temperature": 0.2,
        },
    }
    try:
        primary = settings.gemini_research_model.strip()
        fallback = settings.gemini_research_fallback_model.strip()
        models = list(dict.fromkeys(model for model in (primary, fallback) if model))
        if not models:
            raise RuntimeError("No Gemini research model is configured.")
        async with httpx.AsyncClient(timeout=180) as client:
            for index, model in enumerate(models):
                if should_cancel and should_cancel():
                    raise RuntimeError("Research cancelled")
                endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
                try:
                    response = await client.post(endpoint, headers={"x-goog-api-key": settings.gemini_api_key}, json=payload)
                    response.raise_for_status()
                except (httpx.ConnectError, httpx.ConnectTimeout):
                    if index + 1 == len(models):
                        raise
                except httpx.HTTPStatusError as exc:
                    status_code = exc.response.status_code
                    if index + 1 == len(models) or (status_code not in {404, 429} and not 500 <= status_code <= 599):
                        raise
                else:
                    break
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
    report["model_used"] = model
    return report


async def execute_research_job(job_id: str, session_id: str) -> None:
    with SessionLocal() as db:
        job=db.get(Job,job_id);session=db.get(ResearchSession,session_id)
        if not job or not session:raise RuntimeError("Research job or session no longer exists")
        previous_report=session.report;had_report=bool(json.loads(previous_report or "{}"))
        session.status="researching";session.error="";job.progress=10;job.message="Gemini is analyzing sources and searching the web";db.commit()
        try:
            if job.cancel_requested:raise RuntimeError("Research cancelled before execution")

            def should_cancel():
                db.refresh(job, ["cancel_requested"])
                return job.cancel_requested

            report=await request_research_report(session, should_cancel)
            db.refresh(job)
            if job.cancel_requested:
                job.status=JobStatus.CANCELLED;job.message="Research cancelled";session.status="complete" if had_report else "draft";session.report=previous_report
            else:
                session.report=json.dumps(report);session.status="complete";session.model=report["model_used"];job.status=JobStatus.COMPLETED;job.progress=100;job.message="Research completed"
                db.add(AuditEvent(action="research.completed",entity_type="research_session",entity_id=session.id,detail=session.topic))
            db.commit()
        except Exception as exc:
            db.rollback();job=db.get(Job,job_id);session=db.get(ResearchSession,session_id)
            cancelled = job is not None and job.cancel_requested
            if job:
                job.status = JobStatus.CANCELLED if cancelled else JobStatus.FAILED
                job.message = "Research cancelled" if cancelled else str(exc)[:2000]
            if session:
                session.report = previous_report
                settle_research_session(session, cancelled=cancelled, message=str(exc)[:2000])
            db.commit()


@router.post("/{session_id}/run", response_model=ResearchRead, status_code=202)
def run_research(session_id: str, db: Session = Depends(get_db)):
    session = require_session(db, session_id)
    if session.status in {"queued","researching"}:
        raise HTTPException(409, "This research session is already running")
    if not settings.gemini_api_key:
        raise HTTPException(503, "Gemini research is not configured. Set STORYFORGE_GEMINI_API_KEY in backend/.env and restart the API.")
    job=Job(job_type="research.generate",message="Research queued for worker",payload=json.dumps({"session_id":session.id}),max_attempts=2)
    session.status="queued";session.error="";db.add(job);db.commit();db.refresh(session);return serialize(session)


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
    version = version_or_404(db, payload.profile_version_id) if payload.profile_version_id else None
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
        if version:
            brief = Brief(topic=project.description.strip() or project.story_title,
                          format=project.video_format, orientation=project.orientation,
                          duration_seconds=project.target_duration_seconds)
            db.add(ProjectCreativeBrief(project_id=project.id, version_id=version.id,
                                        prompt=build_prompt(version, brief)))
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
