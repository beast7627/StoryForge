"""Optional PEFT training subprocess. The API and worker can run without Torch."""

import json
import sys
from pathlib import Path


def main(checkpoint: str, workspace: Path, epochs: int, rank: int):
    import torch
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForCausalLM, AutoTokenizer, Trainer, TrainingArguments

    tokenizer = AutoTokenizer.from_pretrained(checkpoint, local_files_only=True)
    if tokenizer.eos_token_id is None or not tokenizer.chat_template:
        raise ValueError("Use a local instruction-tuned checkpoint with a chat template and EOS token.")
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token
    dataset = []
    for index, line in enumerate((workspace / "train.jsonl").read_text(encoding="utf-8").splitlines(), 1):
        row = json.loads(line)
        messages = [{"role": "user", "content": row["prompt"]}]
        prompt = tokenizer.apply_chat_template(messages, tokenize=True, add_generation_prompt=True)
        completion = tokenizer(row["completion"], add_special_tokens=False)["input_ids"] + [tokenizer.eos_token_id]
        if len(prompt) + len(completion) > 4096:
            raise ValueError(f"Training example {index} exceeds 4096 tokens. Shorten the prompt or reviewed answer.")
        dataset.append({"input_ids": prompt + completion, "labels": [-100] * len(prompt) + completion})

    def collate(batch):
        size = max(len(item["input_ids"]) for item in batch)
        ids, labels, attention = [], [], []
        for item in batch:
            pad = size - len(item["input_ids"])
            ids.append(item["input_ids"] + [tokenizer.pad_token_id] * pad)
            labels.append(item["labels"] + [-100] * pad)
            attention.append([1] * len(item["input_ids"]) + [0] * pad)
        return {name: torch.tensor(values) for name, values in (
            ("input_ids", ids), ("attention_mask", attention), ("labels", labels),
        )}

    bf16 = torch.cuda.is_available() and torch.cuda.is_bf16_supported()
    model = AutoModelForCausalLM.from_pretrained(
        checkpoint, local_files_only=True, use_safetensors=True,
        torch_dtype=torch.bfloat16 if bf16 else torch.float32,
    )
    model.config.use_cache = False
    model = get_peft_model(model, LoraConfig(
        task_type="CAUSAL_LM", r=rank, lora_alpha=2 * rank, lora_dropout=0.05, target_modules="all-linear",
    ))
    trainer = Trainer(
        model=model, train_dataset=dataset, data_collator=collate,
        args=TrainingArguments(
            output_dir=str(workspace / "trainer"), num_train_epochs=epochs, per_device_train_batch_size=1,
            gradient_accumulation_steps=4, learning_rate=1e-4, bf16=bf16, save_strategy="no",
            logging_steps=1, report_to=[], seed=42, dataloader_pin_memory=False, disable_tqdm=True,
            remove_unused_columns=False, label_names=["labels"],
        ),
    )
    trainer.train()
    model.save_pretrained(workspace / "adapter", safe_serialization=True)
    tokenizer.save_pretrained(workspace / "adapter")
    merged = model.merge_and_unload(safe_merge=True)
    merged.config.use_cache = True
    merged.save_pretrained(workspace / "merged", safe_serialization=True)
    tokenizer.save_pretrained(workspace / "merged")


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]))
