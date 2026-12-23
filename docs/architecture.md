# Architecture

StoryForge separates storytelling, filmmaking production, and replaceable provider adapters. HTTP handlers do not load heavyweight models. Durable jobs hold long-running work, workers will report progress, and persisted manifests will identify asset dependencies.

Phase 1 implements the control plane: FastAPI, SQLAlchemy/SQLite, typed APIs, project workspaces, audit events, persistent job records, system capability detection, and a Next.js dashboard. The schema is portable to PostgreSQL.

Future modules are grouped by responsibility: inference, memory, storytelling, data, training, evaluation, improvement, production, image/video/voice generation, audio, subtitles, editing, quality control, and jobs. They will depend on provider protocols rather than concrete runtimes.

Security boundaries include validated input, application-owned project roots, no arbitrary command endpoints, fixed subprocess arguments, timeouts, and audit records. Phase 1 retains project files when a database record is deleted for recovery.
