"""Run with the isolated OpenMOSS MOSS-SoundEffect v2 Python environment."""
import json
import sys
from pathlib import Path


def main():
    import torch
    from moss_soundeffect_v2 import MossSoundEffectPipeline

    checkpoint, device, request_file = sys.argv[1:]
    options = json.loads(Path(request_file).read_text(encoding="utf-8"))
    pipeline = MossSoundEffectPipeline.from_pretrained(
        checkpoint, device=device, torch_dtype=torch.bfloat16 if device == "cuda" else torch.float32,
    )
    for cue in options:
        audio = pipeline(prompt=cue["prompt"], seconds=cue["seconds"], num_inference_steps=100)
        output = Path(cue["output"])
        partial = output.with_suffix(".partial.wav")
        pipeline.save_audio(audio, str(partial))
        partial.replace(output)


if __name__ == "__main__":
    main()
