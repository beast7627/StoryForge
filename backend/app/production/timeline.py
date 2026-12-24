import re
from pathlib import Path

from app.api.audio_subtitles import timestamp


def visual_filters(items, width, height, fps):
    """Place clips on the timeline and fill empty time with black frames."""
    filters, labels = [], []
    cursor = 0
    previous_end = 0.0
    for index, (item, _, _) in enumerate(items):
        duration = item.duration_seconds or 5
        end = item.start_seconds + duration
        if item.start_seconds < previous_end - 1e-9:
            raise ValueError("Video clips overlap. Move a clip or shorten its duration.")
        start = max(cursor, round(item.start_seconds * fps))
        frames = max(1, round(end * fps) - start)
        if item.transition not in {"cut", "fade"}:
            raise ValueError(f"Unsupported video transition: {item.transition}")
        if start > cursor:
            label = f"[gap{index}]"
            filters.append(f"color=c=black:s={width}x{height}:r={fps},trim=end_frame={start-cursor},setsar=1,format=yuv420p{label}")
            labels.append(label)
        label = f"[v{index}]"
        chain = (
            f"[{index}:v]scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps},format=yuv420p,"
            f"tpad=stop_mode=clone:stop=-1,trim=end_frame={frames},setpts=PTS-STARTPTS"
        )
        if item.transition == "fade":
            fade_frames = min(max(1, fps // 4), max(1, frames // 2))
            chain += f",fade=t=in:s=0:n={fade_frames},fade=t=out:s={frames-fade_frames}:n={fade_frames}"
        filters.append(chain + label)
        labels.append(label)
        cursor = start + frames
        previous_end = end
    filters.append("".join(labels) + f"concat=n={len(labels)}:v=1:a=0[outv]")
    return filters, cursor / fps


CUE = re.compile(r"(?m)^(?P<start>(?:\d+:)?\d{2}:\d{2}[.,]\d{3})[ \t]+-->[ \t]+(?P<end>(?:\d+:)?\d{2}:\d{2}[.,]\d{3})[^\n]*\n(?P<text>[^\n]+(?:\n(?!\s*\n)[^\n]+)*)")


def seconds(value):
    parts = value.replace(",", ".").split(":")
    return sum(float(part) * 60 ** index for index, part in enumerate(reversed(parts)))


def write_subtitles(items, duration, output: Path):
    cues = []
    for item, _, path in items:
        if path.suffix.lower() not in {".srt", ".vtt"}:
            raise ValueError(f"Unsupported subtitle format: {path.suffix}")
        matches = list(CUE.finditer(path.read_text(encoding="utf-8-sig")))
        if not matches:
            raise ValueError(f"No subtitle cues found in {path.name}")
        for match in matches:
            start = item.start_seconds + seconds(match["start"])
            end = min(duration, item.start_seconds + seconds(match["end"]))
            if item.duration_seconds:
                end = min(end, item.start_seconds + item.duration_seconds)
            if end > start:
                cues.append((start, end, match["text"]))
    if not cues:
        return False
    output.write_text("\n\n".join(
        f"{index}\n{timestamp(start)} --> {timestamp(end)}\n{text}"
        for index, (start, end, text) in enumerate(sorted(cues), 1)
    ) + "\n", encoding="utf-8")
    return True
