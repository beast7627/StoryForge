# StoryForge

### Playable drafts and scene previews

In a project's Story workspace, save and approve the script, then select **Build playable draft**. Keep the backend worker running (`python -m app.jobs.worker` from `backend`). Drafts use the existing scene plan when available, or ask the configured Ollama model to create one. In **Scenes**, select a scene and choose **Regenerate & preview scene** to render just that scene. The full draft stays available as a separate render.

These are silent MP4 previews. FFmpeg must be on PATH, with H.264 encoding, the `drawtext` filter, and an available font for placeholder cards. The draft uses approved shot images or clips where available. To generate missing images for drafts and fresh images for regenerated scenes, set `STORYFORGE_DRAFT_IMAGE_WORKFLOW` in `backend/.env` to a ComfyUI API-format workflow JSON file. Put `{{prompt}}` in the positive text input and optionally `{{negative_prompt}}` in the negative text input. Include a Save Image output and keep ComfyUI running.

StoryForge is a local-first AI storytelling and video-production studio built with FastAPI, Next.js, SQLite, and a durable background worker. It supports standard creative projects and research-driven projects that turn grounded web/video research into reusable production plans.

## Current capabilities

- Standard long-form, short-form, landscape, portrait, and square projects
- Gemini-grounded research sessions with public YouTube references
- Research reports separating facts, reporting, conflicts, rumors, and theories
- Multiple cited project ideas generated from one saved research session
- Story, chapter, character, canon-memory, scene, and shot management
- Ollama-assisted story editing and production breakdowns
- ComfyUI image and video generation through user-supplied workflows
- Piper narration and dialogue generation
- Durable, cancellable jobs with atomic claims and worker heartbeats
- Asset review libraries for generated images, clips, audio, and final renders
- Timelines containing video, still images, and audio
- FFmpeg rendering with resolution, aspect-ratio, frame-rate, and audio normalization
- Project backups, provenance reports, duplication, archiving, and recoverable file retention

## Requirements

- Python 3.11+
- Node.js and npm
- FFmpeg for audio mixing and final rendering
- Optional: Ollama for local writing/planning
- Optional: ComfyUI for image/video generation
- Optional: Piper plus a compatible voice model
- Optional: Gemini API key for research-driven projects

SQLite is embedded through Python; no separate SQLite server is required.

## Setup

### Backend

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item ..\.env.example .env
python -m uvicorn app.main:app --reload
```

Edit `backend/.env` to configure the providers you intend to use. Never commit this file.

### Durable worker

Run this in a second activated backend terminal:

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
python -m app.jobs.worker
```

Research, planning, media generation, speech, mixing, and rendering jobs require the worker.

### Frontend

```powershell
cd frontend
npm install
npm run dev
```

Open [http://localhost:3000](http://localhost:3000). API documentation is available at [http://localhost:8000/docs](http://localhost:8000/docs).

## Gemini research configuration

Add the following to `backend/.env`:

```env
STORYFORGE_GEMINI_API_KEY=your_key
STORYFORGE_GEMINI_RESEARCH_MODEL=gemini-3.5-flash-lite
STORYFORGE_GEMINI_RESEARCH_MAX_OUTPUT_TOKENS=8000
STORYFORGE_GEMINI_MAX_VIDEO_REFERENCES=2
```

Gemini is called only when a research-driven session is explicitly started or refreshed. Saved reports are reused when creating related projects.

## Validation

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -q

cd ..\frontend
npm run build
```

The current suite contains 27 backend tests, and the frontend is validated through the Next.js production build and TypeScript compiler.

## Current limitations

- ComfyUI generation still requires compatible workflow JSON.
- Production orchestration queues planning but later generation stages still require user-controlled media workflows.
- Timeline rendering supports normalized images, video, and approved audio; subtitle burn-in and transitions remain planned.
- Training datasets and model-version governance exist, but LoRA execution is not bundled.

## Responsible use

Only analyze or publish media you are permitted to use. Review source citations and distinguish confirmed information from reporting, rumors, and theories. Before publishing generated media, follow the applicable platform disclosure, copyright, personality-rights, and commercial-use requirements.
