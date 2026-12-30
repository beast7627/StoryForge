import asyncio
import json
import re
from dataclasses import dataclass
from pathlib import Path
import wave

from app.core.config import settings
from app.production.metadata import parse_provenance
from app.production.process import run_job_process
from app.voice_generation.providers.piper import PiperProvider

EXTENSIONS = {".wav", ".flac", ".mp3", ".ogg", ".m4a"}
MOSS_PROMPTS = {
    "roar": ("An original deep creature roar with a short breath and a falling growl. Isolated sound, no speech or music.", 4),
    "rain": ("Steady soft rain falling on leaves, distant and even. Natural outdoor ambience, no speech or music.", 12),
    "wind": ("Soft wind moving through grass, steady outdoor ambience. No speech or music.", 12),
}


@dataclass(frozen=True)
class Cue:
    path: Path
    start: float
    duration: float
    gain: float = 1
    kind: str = "manual"
    loop: bool = False
    source: str = ""


def library_files(tag):
    if not settings.audio_library:
        return []
    root = Path(settings.audio_library).expanduser().resolve()
    folder = root / tag
    if not folder.is_dir() or folder.resolve() != folder:
        return []
    return sorted(path for path in folder.iterdir() if path.is_file() and path.resolve() == path
                  and path.suffix.casefold() in EXTENSIONS)


def moss_configured():
    return (settings.moss_device in {"cpu", "cuda"} and bool(settings.moss_python and settings.moss_checkpoint)
            and Path(settings.moss_python).expanduser().is_file()
            and Path(settings.moss_checkpoint).expanduser().is_dir())


def build_moss_sounds(db, job, work, tags, warnings):
    if not tags or not moss_configured():
        return {}
    requests = []
    for tag in sorted(tags):
        prompt, seconds = MOSS_PROMPTS[tag]
        requests.append({"prompt": prompt, "seconds": seconds, "output": str(work / f"{tag}.wav")})
    request_path = work / "moss.json"
    request_path.write_text(json.dumps(requests), encoding="utf-8")
    runner = Path(__file__).with_name("moss_runner.py")
    try:
        ok = run_job_process([
            str(Path(settings.moss_python).expanduser().resolve()), str(runner),
            str(Path(settings.moss_checkpoint).expanduser().resolve()), settings.moss_device, str(request_path),
        ], db, job, 1800, tool="MOSS")
        if not ok:
            raise asyncio.CancelledError
    except (OSError, RuntimeError, TimeoutError):
        warnings.append("MOSS generation failed; local audio was used where available.")
    return {tag: work / f"{tag}.wav" for tag in tags
            if (work / f"{tag}.wav").is_file() and (work / f"{tag}.wav").stat().st_size > 44}


def prepare_audio(db, job, project, visual_items, audio_items, duration, preset, work):
    warnings = []
    cues = []
    voiced = set()
    voice_ends = {}
    for item, asset, path in audio_items:
        info = parse_provenance(asset.provenance)
        track = info.get("track_type")
        voice = asset.provider == "piper" or track in {"narration", "dialogue"}
        if voice:
            scene_id = info.get("scene_id")
            voiced.add((scene_id, track or "narration"))
            length = item.duration_seconds or duration
            if path.suffix.casefold() == ".wav":
                try:
                    with wave.open(str(path), "rb") as audio:
                        length = min(length, audio.getnframes() / audio.getframerate())
                except (OSError, EOFError, wave.Error):
                    pass
            if isinstance(scene_id, str):
                voice_ends[scene_id] = max(voice_ends.get(scene_id, 0), item.start_seconds + length)
        cues.append(Cue(path, item.start_seconds, item.duration_seconds or duration,
                        kind="voice" if voice else "manual", source=f"asset:{asset.id}"))
    if preset == "manual":
        return cues, warnings

    scenes = {}
    effect_requests = []
    text = []
    for item, asset, _ in visual_items:
        shot = asset.shot
        if shot is None:
            continue
        scene = shot.scene
        end = item.start_seconds + (item.duration_seconds or 5)
        start, previous_end, _ = scenes.get(scene.id, (item.start_seconds, end, scene))
        scenes[scene.id] = min(start, item.start_seconds), max(end, previous_end), scene
        shot_text = f"{shot.description} {shot.visual_prompt}".casefold()
        text.append(f"{scene.description} {shot_text}".casefold())
        if preset == "battle" and len(effect_requests) < 60:
            for pattern, tag, gain in (
                (r"\b(?:roar|growl)\w*", "roar", .42),
                (r"\b(?:impact|punch|hit|clash|slam|kick|crash)\w*", "impact", .34),
                (r"\b(?:debris|rubble|shatter|crumble)\w*", "debris", .24),
                (r"\b(?:footstep|stomp|walk|step)\w*", "steps", .22),
            ):
                if re.search(pattern, shot_text):
                    effect_requests.append((tag, item.start_seconds + min(.15, (end - item.start_seconds) / 4), gain))
                    break

    if preset in {"calm", "battle"}:
        ambience = "rain" if preset == "calm" and any(re.search(r"\brain\w*", words) for words in text) else "wind"
        tags = {"roar" for tag, _, _ in effect_requests if tag == "roar"}
        if not library_files(ambience):
            tags.add(ambience)
        generated = build_moss_sounds(db, job, work, tags, warnings)
        missing = set()

        def add(tag, start, seconds, gain, loop=False):
            choices = library_files(tag)
            path = generated.get(tag) or (choices[len(cues) % len(choices)] if choices else None)
            if path is None:
                missing.add(tag)
                return
            source = "MOSS-SoundEffect-v2.0" if tag in generated else f"local:{tag}/{path.name}"
            cues.append(Cue(path, start, seconds, gain, "bed" if loop else "effect", loop, source))

        add(ambience, 0, duration, .20, True)
        music_tag = f"music-{preset}"
        if library_files(music_tag):
            add(music_tag, 0, duration, .16, True)
        for tag, start, gain in effect_requests:
            if start < duration:
                add(tag, start, min(4 if tag == "roar" else 2, duration - start), gain)
        if missing:
            warnings.append("No audio available for: " + ", ".join(sorted(missing)) + ".")

    piper = PiperProvider(settings.piper_model)
    for start, end, scene in scenes.values():
        pending = [(kind, line.strip()) for kind, line, enabled in (
            ("narration", scene.narration, project.narration_enabled),
            ("dialogue", scene.dialogue, project.dialogue_enabled),
        ) if enabled and line.strip() and (scene.id, kind) not in voiced]
        if not pending:
            continue
        start = max(start, voice_ends.get(scene.id, start))
        if start >= min(end, duration) - .1:
            warnings.append(f"Scene {scene.position} has no time left for additional speech.")
            continue
        if not piper.status()["available"]:
            detail = "Piper is unavailable; some scene speech was skipped."
            if detail not in warnings:
                warnings.append(detail)
            continue
        # Play the missing speech in order within the scene's timeline window.
        output = work / f"speech-{scene.id}.wav"

        async def cancelled():
            db.refresh(job, ["cancel_requested"])
            return job.cancel_requested

        try:
            asyncio.run(piper.synthesize("\n".join(line for _, line in pending), output, cancelled))
        except (OSError, RuntimeError, TimeoutError):
            warnings.append(f"Could not generate speech for scene {scene.position}.")
        else:
            cues.append(Cue(output, start, min(end, duration) - start, .9, "voice", source="Piper"))
    return cues, warnings


def audio_filters(cues, input_offset, duration, automatic):
    filters = []
    groups = {"voice": [], "bed": [], "other": []}
    for index, cue in enumerate(cues):
        label = f"[a{index}]"
        seconds = max(.001, cue.duration)
        chain = f"atrim=duration={seconds},asetpts=PTS-STARTPTS,volume={cue.gain}"
        if cue.loop:
            fade = min(0.3, seconds / 4)
            chain += f",afade=t=in:d={fade},afade=t=out:st={seconds-fade}:d={fade}"
        filters.append(f"[{input_offset+index}:a]{chain},adelay={int(cue.start*1000)}:all=1{label}")
        groups[cue.kind if cue.kind in ("voice", "bed") else "other"].append(label)

    def mix(labels, target):
        filters.append("".join(labels) + (f"amix=inputs={len(labels)}:duration=longest:normalize=0"
                       if len(labels) > 1 else "anull") + target)

    if not cues:
        return filters
    final = groups["other"]
    if groups["voice"] and groups["bed"] and automatic:
        mix(groups["voice"], "[voice]")
        mix(groups["bed"], "[bed]")
        filters.append(f"[voice]apad=whole_dur={duration},asplit=2[voiceout][sidechain]")
        filters.append("[bed][sidechain]sidechaincompress=threshold=0.03:ratio=6:attack=15:release=300[ducked]")
        final += ["[voiceout]", "[ducked]"]
    else:
        final += groups["voice"] + groups["bed"]
    mix(final, "[premix]" if automatic else "[outa]")
    if automatic:
        filters.append(f"[premix]alimiter=limit=0.9:level=0:latency=1,apad=whole_dur={duration}[outa]")
    return filters
