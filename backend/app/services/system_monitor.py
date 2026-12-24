import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import psutil


def _command_version(command: str, args: list[str]) -> dict[str, Any]:
    executable = shutil.which(command)
    if not executable:
        return {"available": False, "path": None, "version": None}
    try:
        result = subprocess.run([executable, *args], capture_output=True, text=True, timeout=3, check=False)
        lines = (result.stdout or result.stderr).splitlines()
        return {"available": result.returncode == 0, "path": executable, "version": lines[0][:300] if lines else None}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"available": True, "path": executable, "version": None, "error": str(exc)}


def system_snapshot(path: Path | None = None) -> dict[str, Any]:
    memory = psutil.virtual_memory()
    disk = psutil.disk_usage(str((path or Path.cwd()).resolve().anchor))
    cuda = _command_version("nvidia-smi", ["--query-gpu=name,memory.total,memory.used", "--format=csv,noheader"])
    return {
        "platform": platform.platform(),
        "python_version": sys.version.split()[0],
        "cpu": {"model": platform.processor() or "Unavailable", "logical_cores": os.cpu_count(), "usage_percent": psutil.cpu_percent(interval=0.1)},
        "memory": {"total_bytes": memory.total, "available_bytes": memory.available, "usage_percent": memory.percent},
        "disk": {"total_bytes": disk.total, "free_bytes": disk.free, "usage_percent": disk.percent},
        "gpu": {"available": cuda["available"], "details": cuda.get("version"), "detection": "nvidia-smi"},
        "tools": {
            "ffmpeg": _command_version("ffmpeg", ["-version"]),
            "ollama": _command_version("ollama", ["--version"]),
            "git": _command_version("git", ["--version"]),
        },
    }

