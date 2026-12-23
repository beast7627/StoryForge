import asyncio
from collections.abc import Awaitable,Callable
from pathlib import Path
import httpx
from app.video_generation.providers.base import VideoGenerationProvider
class ComfyUIVideoProvider(VideoGenerationProvider):
    def __init__(self,base_url:str):self.base_url=base_url.rstrip("/")
    async def available(self)->bool:
        try:
            async with httpx.AsyncClient(timeout=2) as client:return (await client.get(f"{self.base_url}/system_stats")).is_success
        except httpx.HTTPError:return False
    async def generate(self,workflow:dict,output:Path,should_cancel:Callable[[],Awaitable[bool]]|None=None)->dict:
        async with httpx.AsyncClient(timeout=30) as client:
            response=await client.post(f"{self.base_url}/prompt",json={"prompt":workflow});response.raise_for_status();prompt_id=response.json()["prompt_id"]
            for _ in range(1800):
                if should_cancel and await should_cancel():
                    try:await client.post(f"{self.base_url}/interrupt")
                    finally:raise asyncio.CancelledError("Video generation cancelled")
                await asyncio.sleep(1);history=await client.get(f"{self.base_url}/history/{prompt_id}");history.raise_for_status();entry=history.json().get(prompt_id)
                if not entry:continue
                for node in entry.get("outputs",{}).values():
                    candidates=node.get("videos",[])+node.get("gifs",[])+node.get("images",[])
                    for item in candidates:
                        filename=item.get("filename","");extension=Path(filename).suffix.lower()
                        if extension not in {".mp4",".webm",".mov",".gif"}:continue
                        media=await client.get(f"{self.base_url}/view",params={"filename":filename,"subfolder":item.get("subfolder",""),"type":item.get("type","output")});media.raise_for_status();output=output.with_suffix(extension);output.parent.mkdir(parents=True,exist_ok=True);output.write_bytes(media.content);return {"prompt_id":prompt_id,"source":item,"output":str(output)}
                raise RuntimeError("ComfyUI completed without a supported video output")
        raise TimeoutError("ComfyUI video generation timed out")
