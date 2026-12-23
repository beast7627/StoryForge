import asyncio,shutil
from pathlib import Path
class PiperProvider:
    def __init__(self,model:str):self.executable=shutil.which("piper");self.model=model
    def status(self)->dict:return {"provider":"piper","available":bool(self.executable and self.model and Path(self.model).is_file()),"executable":self.executable,"model":self.model or None}
    async def synthesize(self,text:str,output:Path,should_cancel=None)->None:
        if not self.status()["available"]:raise RuntimeError("Piper executable or STORYFORGE_PIPER_MODEL is unavailable")
        output.parent.mkdir(parents=True,exist_ok=True);process=await asyncio.create_subprocess_exec(self.executable,"--model",self.model,"--output_file",str(output),stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
        assert process.stdin;process.stdin.write(text.encode("utf-8"));await process.stdin.drain();process.stdin.close()
        while process.returncode is None:
            if should_cancel and await should_cancel():process.terminate();await process.wait();raise asyncio.CancelledError("Speech generation cancelled")
            try:await asyncio.wait_for(process.wait(),timeout=.5)
            except asyncio.TimeoutError:pass
        _,stderr=await process.communicate()
        if process.returncode:raise RuntimeError(stderr.decode(errors="replace")[-2000:])
        if not output.is_file() or output.stat().st_size==0:raise RuntimeError("Piper produced no audio")
