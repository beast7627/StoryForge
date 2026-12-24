import asyncio
import shutil
import tempfile
from pathlib import Path


class PiperProvider:
    def __init__(self, model: str):
        self.executable = shutil.which("piper")
        self.model = model

    def status(self) -> dict:
        return {
            "provider": "piper",
            "available": bool(self.executable and self.model and Path(self.model).is_file()),
            "executable": self.executable,
            "model": self.model or None,
        }

    async def synthesize(self, text: str, output: Path, should_cancel=None) -> None:
        if not self.status()["available"]:
            raise RuntimeError("Piper executable or STORYFORGE_PIPER_MODEL is unavailable")
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=output.parent) as folder, tempfile.TemporaryFile() as stderr:
            partial = Path(folder) / output.name
            process = await asyncio.create_subprocess_exec(
                self.executable, "--model", self.model, "--output_file", str(partial),
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL, stderr=stderr,
            )
            communicate = asyncio.create_task(process.communicate(text.encode("utf-8")))
            try:
                async with asyncio.timeout(600):
                    while not communicate.done():
                        if should_cancel and await should_cancel():
                            raise asyncio.CancelledError("Speech generation cancelled")
                        await asyncio.wait({communicate}, timeout=0.25)
                    await communicate
                    if should_cancel and await should_cancel():
                        raise asyncio.CancelledError("Speech generation cancelled")
            except TimeoutError as exc:
                raise TimeoutError("Piper speech generation timed out") from exc
            finally:
                if process.returncode is None:
                    process.kill()
                await asyncio.gather(communicate, return_exceptions=True)
                await process.wait()
            if process.returncode:
                stderr.seek(max(0, stderr.tell() - 2000))
                raise RuntimeError(stderr.read().decode(errors="replace") or "Piper speech generation failed")
            if not partial.is_file() or partial.stat().st_size == 0:
                raise RuntimeError("Piper produced no audio")
            partial.replace(output)
