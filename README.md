# StoryForge

### Automatic audio exports

In **Production Editor → Automatic audio**, choose Battle, Calm, or Narration
only and render. StoryForge uses the latest movie timeline with video, or builds
one from current approved shot visuals. The ordinary timeline **Render** action
still uses only the manually placed audio. The automatic presets preserve that
audio, fill missing scene speech with Piper when configured, and report skipped
cues in the export result.

For background sounds, point `STORYFORGE_AUDIO_LIBRARY` in `backend/.env` at a
local folder you have cleared for your intended commercial use. Add audio files
to named subfolders such as `wind`, `rain`, `roar`, `impact`, `debris`, `steps`,
`music-battle`, and `music-calm`. Use loop-ready files for ambience and music.
StoryForge reads this folder locally, and you keep the original license records.
For optional MOSS effects, install the official OpenMOSS MOSS-SoundEffect v2
inference environment separately, point `STORYFORGE_MOSS_PYTHON` at its Python
executable, and set `STORYFORGE_MOSS_CHECKPOINT` to the local v2 checkpoint
directory. The default device is CUDA. Restart the API and worker after setup.

### Backups and deleted project data

Create a manual snapshot from a project's **Manage** page. StoryForge also saves a
snapshot when you choose **Delete project only** or delete a scene, character, or memory fact.
Choose **Delete project and backups** to permanently remove the project and all
of its snapshots.
The ZIP includes project files and a JSON manifest of saved database records.
It lives in `_backups` under the configured projects directory and is available
to inspect or download in **Backups**.

Choose **Delete backup** at any time to permanently remove an individual snapshot.
After 30 days, StoryForge shows an in-app reminder. Choose **Keep backup** to
dismiss the reminder and retain the archive. Backups are never purged automatically. Projects with queued or
running jobs must finish or cancel those jobs before you delete the project or a scene.

Use **Restore project** to recover a deleted project from a snapshot, or
**Restore scene** on a scene-deletion backup to recover just that scene in its
original project. Restore keeps the backup and blocks file conflicts. It adds
saved scene timeline entries back only when the original timelines still match.

### Train and evaluate a prompt LoRA

Install the optional training dependencies in the backend worker's virtual environment
with `python -m pip install -r requirements-lora.txt` from `backend`. For GPU training,
use the PyTorch build for the training machine. Put Ollama on PATH and configure
`STORYFORGE_OLLAMA_MODEL` and `STORYFORGE_LORA_CHECKPOINT` in `backend/.env`.
The checkpoint must be a local instruction-tuned Safetensors directory with a tokenizer
and chat template that matches the Ollama base model's weights. StoryForge checks
availability, and you confirm the match before starting. The architecture must support
Ollama Safetensors import. Restart the API and worker after changing settings.

In **Trainer**, approve corrected prompt examples from at least three distinct topics
for a profile. Train the adapter, then run **Compare with base model**. Entire topics
are held out, and the comparison shows each output next to the approved reference.
Word overlap measures similarity, so review the outputs for quality yourself. After
review, you can explicitly try the candidate on a new prompt. This does not change
the model used for regular projects.

The run writes its dataset, adapter, merged weights, logs and evaluation files under
`models/adapters` by default. Plan for disk space for both the base checkpoint and
merged model plus Ollama's imported copy. The worker may be occupied while training.

### Train and compare a scene planner

1. In a project, approve the script and create or generate its scenes and shots.
2. In **Scene Manager → Approve scene plan for training**, load the current plan,
   correct the JSON, and approve the snapshot. Corrections in this form are stored
   as training examples and do not edit the production scene list.
3. Collect examples from at least three independent projects with distinct scripts.
   In **Trainer → Scene planner LoRA**, train and import a candidate using the same
   local checkpoint setup described above. Prompt-refinement examples are separate.
4. Run **Compare with base model**. StoryForge holds out whole project/script groups,
   runs both models on identical planner inputs, and reports JSON schema validity,
   scene and shot counts, and shot-runtime error. Open the script, approved plan,
   and both outputs to review story coverage and editing effort.
5. In the reviewed comparison, confirm you reviewed the results and choose
   **Use candidate for scene planning**. This applies to new scene generation in
   both production planning and draft builds. Existing scene plans remain usable.
   Choose **Switch back to base model** in the same Trainer panel to undo it.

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
