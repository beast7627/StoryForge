import json
from types import SimpleNamespace

import pytest

from app.api import lora as lora_api
from app.core.config import settings
from app.database.connection import SessionLocal
from app.database.models import Job
from app.jobs.worker import dispatch
from app.production import lora


def profile_with_examples(client, topics):
    profile = client.post("/api/v1/trainer/profiles", json={
        "name": "Training", "guidelines": "Open with a clear question.",
    }).raise_for_status().json()
    for topic in topics:
        client.post(f"/api/v1/trainer/versions/{profile['active_version_id']}/examples", json={
            "topic": topic, "approved_prompt": f"Ask a question about {topic.strip()}.",
        }).raise_for_status()
    return profile["id"]


def test_split_groups_topics_and_removes_duplicate_examples():
    def example(key, topic, completion="Approved"):
        return SimpleNamespace(id=key, context=json.dumps({"topic": topic}), generated="Draft", approved=completion)

    examples = [example("one", " ECLIPSE "), example("duplicate", "eclipse"),
                example("edited", "eclipse", "Edited"), example("two", "Rain"), example("three", "Cloud")]
    train, evaluation = lora.split_examples(examples)
    assert "duplicate" not in train + evaluation
    assert not ({"one", "edited"} & set(train) and {"one", "edited"} & set(evaluation))
    assert lora.split_examples(examples) == (train, evaluation)
    with pytest.raises(ValueError, match="three different topics"):
        lora.split_examples(examples[:3])


def test_lora_queue_checks_checkpoint_confirmation_and_setup(client, monkeypatch):
    profile = profile_with_examples(client, ["One", "Two", "Three"])
    endpoint = "/api/v1/trainer/lora/runs"
    assert client.post(endpoint, json={"profile_id": profile, "confirm_matching_checkpoint": False}).status_code == 422
    monkeypatch.setattr(lora_api, "readiness", lambda: ["Missing training dependencies"])
    assert client.post(endpoint, json={"profile_id": profile, "confirm_matching_checkpoint": True}).status_code == 503


def test_lora_worker_imports_and_compares_before_candidate_use(client, monkeypatch, tmp_path):
    profile = profile_with_examples(client, ["Eclipse", "Rain", "Cloud"])
    other = profile_with_examples(client, ["Unrelated profile"])
    checkpoint = tmp_path / "checkpoint"
    monkeypatch.setattr(settings, "lora_checkpoint", str(checkpoint))
    monkeypatch.setattr(settings, "lora_artifacts_root", tmp_path / "runs")
    monkeypatch.setattr(settings, "ollama_model", "base:test")
    monkeypatch.setattr(lora_api, "readiness", lambda: [])
    monkeypatch.setattr(lora, "readiness", lambda: [])
    train_calls = []
    model_calls = []

    async def show(model):
        assert model == "base:test"
        return {"template": "{{ .Prompt }}", "modelfile": "FROM local-base-digest", "parameters": 'stop "STOP"'}

    def process(args, cwd, db, job, log_name, **kwargs):
        train_calls.append(log_name)
        if log_name == "train.log":
            adapter = cwd / "adapter"
            adapter.mkdir()
            (adapter / "adapter_model.safetensors").write_bytes(b"adapter fixture")
        else:
            assert "FROM ./merged" in (cwd / "Modelfile").read_text()
            assert kwargs["env"]["OLLAMA_HOST"] == settings.ollama_url

    async def generate(model, prompt):
        model_calls.append((model, prompt))
        return {"text": "Ask a question." if model == "base:test" else "Ask a clear question about the topic.", "truncated": False}

    monkeypatch.setattr(lora, "run_process", process)
    monkeypatch.setattr(lora, "ollama_show", show)
    monkeypatch.setattr(lora, "generate_prompt", generate)
    monkeypatch.setattr(lora_api, "generate_prompt", generate)
    endpoint = "/api/v1/trainer/lora/runs"
    run = client.post(endpoint, json={"profile_id": profile, "confirm_matching_checkpoint": True}).raise_for_status().json()
    key = run["id"]
    assert run["training_count"] == 2 and run["held_out_count"] == 1
    assert client.get(endpoint, params={"profile_id": other}).json() == []
    assert client.post(f"{endpoint}/{key}/compare").status_code == 409

    def run_job(job_id):
        with SessionLocal() as db:
            job = db.get(Job, job_id)
            kind, payload = job.job_type, json.loads(job.payload)
        dispatch(job_id, kind, payload)

    run_job(key)
    assert train_calls == ["train.log", "import.log"]
    dataset = (lora.workspace_for(key) / "train.jsonl").read_text(encoding="utf-8")
    assert "Unrelated profile" not in dataset
    assert len(dataset.splitlines()) == 2
    request = {"brief": "New script", "initial_prompt": "Write a prompt.", "reviewed_comparison": True}
    assert client.post(f"{endpoint}/{key}/refine", json=request).status_code == 409
    comparison = client.post(f"{endpoint}/{key}/compare").raise_for_status().json()
    run_job(comparison["id"])
    cases = client.get(f"{endpoint}/{key}/comparison").raise_for_status().json()
    assert len(cases) == 1 and cases[0]["topic"] not in dataset
    assert model_calls[0][1] == model_calls[1][1]
    assert [model for model, _ in model_calls] == ["base:test", run["candidate"]]
    assert client.post(f"{endpoint}/{key}/refine", json={**request, "reviewed_comparison": False}).status_code == 409
    assert client.post(f"{endpoint}/{key}/refine", json=request).raise_for_status().json()["text"]
    assert settings.ollama_model == "base:test"


def test_real_peft_training_with_tiny_local_checkpoint(tmp_path, monkeypatch):
    pytest.importorskip("torch")
    pytest.importorskip("peft")
    from tokenizers import Tokenizer
    from tokenizers.models import WordLevel
    from tokenizers.pre_tokenizers import Whitespace
    from transformers import GPT2Config, GPT2LMHeadModel, PreTrainedTokenizerFast

    from app.production.lora_runner import main

    monkeypatch.setenv("ACCELERATE_USE_CPU", "true")
    checkpoint = tmp_path / "checkpoint"
    workspace = tmp_path / "run"
    workspace.mkdir()
    vocab = {"[UNK]": 0, "[EOS]": 1, "[PAD]": 2, "user": 3, "assistant": 4,
             "quick": 5, "prompt": 6, "approved": 7}
    encoder = Tokenizer(WordLevel(vocab, unk_token="[UNK]"))
    encoder.pre_tokenizer = Whitespace()
    tokenizer = PreTrainedTokenizerFast(
        tokenizer_object=encoder, unk_token="[UNK]", eos_token="[EOS]", pad_token="[PAD]",
        chat_template="{% for m in messages %}{{ m.role }} {{ m.content }} {% endfor %}{% if add_generation_prompt %}assistant {% endif %}",
    )
    tokenizer.save_pretrained(checkpoint)
    GPT2LMHeadModel(GPT2Config(vocab_size=len(vocab), n_layer=1, n_head=1, n_embd=16,
                              n_positions=64, eos_token_id=1, pad_token_id=2)).save_pretrained(checkpoint)
    (workspace / "train.jsonl").write_text(
        json.dumps({"prompt": "quick prompt", "completion": "approved prompt"}) + "\n", encoding="utf-8",
    )
    main(str(checkpoint), workspace, epochs=1, rank=4)
    assert (workspace / "adapter" / "adapter_model.safetensors").is_file()
    assert (workspace / "merged" / "model.safetensors").is_file()
