# Installation

Requirements: Python 3.11+, Node.js 20+, and npm. FFmpeg is optional in Phase 1 and required for later rendering. Copy `.env.example` to `.env` for custom paths.

Use the commands in the root README. The backend creates SQLite tables at startup. No model downloads or API keys are required. On Windows, install FFmpeg separately and ensure `ffmpeg.exe` is on `PATH`; StoryForge reports its real availability.
