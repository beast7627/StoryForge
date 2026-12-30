import asyncio
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

import httpx

from app.core.config import settings
from app.database.connection import SessionLocal
from app.database.models import Job, JobStatus, PromptTrainingExample, ScenePlanTrainingExample
from app.production.scene_training import plan_metrics

TRAIN_JOB = "trainer.lora.train"
COMPARE_JOB = "trainer.lora.compare"
TRAINING_MODULES = ("torch", "transformers", "peft", "accelerate", "safetensors")


def readiness():
    missing = [name for name in TRAINING_MODULES if importlib.util.find_spec(name) is None]
    checkpoint = Path(settings.lora_checkpoint).expanduser() if settings.lora_checkpoint else None
    issues = []
    if not checkpoint or not (checkpoint / "config.json").is_file():
        issues.append("Set STORYFORGE_LORA_CHECKPOINT to the local base checkpoint directory.")
    if not settings.ollama_model.strip():
        issues.append("Set STORYFORGE_OLLAMA_MODEL to the matching base Ollama model.")
    if not shutil.which("ollama"):
        issues.append("Put the Ollama CLI on the worker's PATH.")
    if missing:
        issues.append("Install backend/requirements-lora.txt in the worker environment. Missing: " + ", ".join(missing))
    return issues


def training_record(example):
    if isinstance(example, ScenePlanTrainingExample):
        return {"prompt": example.prompt, "completion": example.approved_plan}
    return {
        "prompt": "Improve this production prompt for the brief.\nBrief: " + example.context
        + "\nInitial prompt:\n" + example.generated,
        "completion": example.approved,
    }


def split_examples(examples):
    """Keep every correction for the same normalized topic in the same split."""
    groups = {}
    seen = set()
    for example in examples:
        context = json.loads(example.context)
        topic = " ".join(context["topic"].casefold().split())
        key = (topic, example.generated.strip(), example.approved.strip())
        if key in seen:
            continue
        seen.add(key)
        groups.setdefault(topic, []).append(example.id)
    if len(groups) < 3:
        raise ValueError("Approve prompt examples for at least three different topics in this profile.")
    topics = sorted(groups, key=lambda value: hashlib.sha256(value.encode()).hexdigest())
    held_out = set(topics[:max(1, min(5, len(topics) // 5))])
    train = [key for topic in topics if topic not in held_out for key in groups[topic]]
    evaluation = [groups[topic][0] for topic in topics if topic in held_out]
    return train, evaluation


def workspace_for(job_id):
    return settings.lora_artifacts_root.resolve() / job_id


def candidate_name(job_id, task="prompt"):
    name = "scene-planner" if task == "scene_plan" else "prompt"
    return f"storyforge-{name}-{job_id}:candidate"


def example_model(payload):
    return ScenePlanTrainingExample if payload.get("task") == "scene_plan" else PromptTrainingExample


def run_process(args, cwd, db, job, log_name, *, env=None, timeout=14400):
    path = cwd / log_name
    with path.open("wb") as log:
        with subprocess.Popen(args, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log) as child:
            deadline = time.monotonic() + timeout
            try:
                while child.poll() is None:
                    check_cancelled(db, job)
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"{log_name} timed out")
                    time.sleep(.5)
                check_cancelled(db, job)
                if child.returncode:
                    log.flush()
                    with path.open("rb") as reader:
                        reader.seek(max(0, path.stat().st_size - 1500))
                        detail = reader.read().decode(errors="replace")
                    raise RuntimeError(f"{log_name} failed: {detail}")
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()


def check_cancelled(db, job):
    db.refresh(job, ["cancel_requested"])
    if job.cancel_requested:
        raise asyncio.CancelledError


def update_job(db, job, progress, message):
    job.progress = progress
    job.message = message
    db.commit()


async def ollama_show(model):
    async with httpx.AsyncClient(timeout=30) as client:
        reply = await client.post(settings.ollama_url.rstrip("/") + "/api/show", json={"model": model})
        reply.raise_for_status()
        return reply.json()


async def generate_prompt(model, prompt):
    async with httpx.AsyncClient(timeout=300) as client:
        response = await client.post(settings.ollama_url.rstrip("/") + "/api/generate", json={
            "model": model, "prompt": prompt, "stream": False,
            "options": {"temperature": 0, "seed": 42, "num_ctx": 8192, "num_predict": 2048},
        })
        response.raise_for_status()
        body = response.json()
        output = body.get("response", "").strip()
        if not output:
            raise RuntimeError(f"{model} returned an empty result")
        return {"text": output, "truncated": body.get("done_reason") == "length"}


def overlap_score(output, reference):
    actual = Counter(re.findall(r"\w+", output.casefold()))
    target = Counter(re.findall(r"\w+", reference.casefold()))
    total = actual.total() + target.total()
    return round(2 * (actual & target).total() / total, 3) if total else 0.0


def train_candidate(job_id, payload):
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        check_cancelled(db, job)
        issues = readiness()
        if issues:
            raise RuntimeError(" ".join(issues))
        base = payload["base_model"]
        checkpoint = Path(payload["checkpoint"]).resolve()
        base_info = asyncio.run(ollama_show(base))
        template = base_info.get("template")
        if not isinstance(template, str) or not template.strip() or '"""' in template:
            raise RuntimeError("The configured base Ollama model did not provide an importable prompt template.")
        if not base_info.get("modelfile"):
            raise RuntimeError("Ollama did not report the base model identity. Update Ollama before training.")
        workspace = workspace_for(job_id)
        workspace.mkdir(parents=True, exist_ok=True)
        with (workspace / "train.jsonl").open("w", encoding="utf-8") as records:
            for example_id in payload["train_ids"]:
                example = db.get(example_model(payload), example_id)
                if not example:
                    raise RuntimeError("An approved training example is no longer available.")
                records.write(json.dumps(training_record(example), ensure_ascii=False) + "\n")
        update_job(db, job, 10, "Training LoRA adapter and preparing merged weights")
        runner = Path(__file__).with_name("lora_runner.py").resolve()
        run_process([sys.executable, str(runner), str(checkpoint), str(workspace),
                     str(payload["epochs"]), str(payload["rank"])], workspace, db, job, "train.log")
        if not (workspace / "adapter" / "adapter_model.safetensors").is_file():
            raise RuntimeError("The trainer did not produce a LoRA adapter.")
        update_job(db, job, 80, "Importing the candidate into Ollama")
        stops = [line.strip() for line in (base_info.get("parameters") or "").splitlines()
                 if line.strip().startswith("stop ")]
        modifiers = "".join(f"PARAMETER {line}\n" for line in stops)
        (workspace / "Modelfile").write_text(f'FROM ./merged\nTEMPLATE """{template}"""\n' + modifiers, encoding="utf-8")
        run_process([shutil.which("ollama") or "ollama", "create", candidate_name(job_id, payload.get("task")), "-f", "Modelfile"],
                    workspace, db, job, "import.log", env={**os.environ, "OLLAMA_HOST": settings.ollama_url}, timeout=3600)
        (workspace / "base.identity").write_text(
            hashlib.sha256(base_info["modelfile"].encode()).hexdigest(), encoding="ascii",
        )
        job.status = JobStatus.COMPLETED
        update_job(db, job, 100, "Adapter trained and candidate imported. Run a held-out comparison before using it.")


async def compare_candidate(job_id, training_id):
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        training = db.get(Job, training_id)
        if not training or training.job_type != TRAIN_JOB or training.status != JobStatus.COMPLETED:
            raise RuntimeError("A completed training run is required.")
        payload = json.loads(training.payload)
        current = await ollama_show(payload["base_model"])
        original = workspace_for(training_id) / "base.identity"
        fingerprint = hashlib.sha256((current.get("modelfile") or "").encode()).hexdigest()
        if not original.is_file() or fingerprint != original.read_text(encoding="ascii"):
            raise RuntimeError("The original base model has changed or is missing. Restore it before comparing.")
        cases = []
        for example_id in payload["evaluation_ids"]:
            check_cancelled(db, job)
            example = db.get(example_model(payload), example_id)
            if not example:
                raise RuntimeError("An approved evaluation example is no longer available.")
            record = training_record(example)
            base = await generate_prompt(payload["base_model"], record["prompt"])
            check_cancelled(db, job)
            candidate = await generate_prompt(candidate_name(training_id, payload.get("task")), record["prompt"])
            check_cancelled(db, job)
            case = {"approved": record["completion"], "base": base, "candidate": candidate}
            if isinstance(example, ScenePlanTrainingExample):
                for result in (base, candidate):
                    result.update(plan_metrics(result["text"], example.target_seconds))
                case.update(topic=example.title, target_seconds=example.target_seconds, input=record["prompt"])
            else:
                for result in (base, candidate):
                    result["reference_overlap"] = overlap_score(result["text"], record["completion"])
                case["topic"] = json.loads(example.context)["topic"]
            cases.append(case)
            update_job(db, job, 90 * len(cases) / len(payload["evaluation_ids"]), "Comparing held-out examples")
        path = workspace_for(training_id) / f"comparison-{job_id}.json"
        path.write_text(json.dumps(cases, ensure_ascii=False), encoding="utf-8")
        job.status = JobStatus.COMPLETED
        update_job(db, job, 100, "Comparison ready for review")


def execute_lora(job_id, kind, payload):
    try:
        if kind == TRAIN_JOB:
            train_candidate(job_id, payload)
        else:
            asyncio.run(compare_candidate(job_id, payload["training_id"]))
    except (Exception, asyncio.CancelledError) as exc:
        with SessionLocal() as db:
            job = db.get(Job, job_id)
            if job:
                cancelled = job.cancel_requested or isinstance(exc, asyncio.CancelledError)
                job.status = JobStatus.CANCELLED if cancelled else JobStatus.FAILED
                job.message = "Cancelled by user" if cancelled else str(exc)[:2000]
                db.commit()
