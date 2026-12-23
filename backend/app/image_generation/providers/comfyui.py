import asyncio
from collections.abc import Awaitable,Callable
from pathlib import Path
import httpx

class ComfyUIProvider:
    def __init__(self,base_url:str):self.base_url=base_url.rstrip("/")
    async def available(self)->bool:
        try:
            async with httpx.AsyncClient(timeout=2) as c:return (await c.get(f"{self.base_url}/system_stats")).is_success
        except httpx.HTTPError:return False
    async def generate(self,workflow:dict,output:Path,should_cancel:Callable[[],Awaitable[bool]]|None=None)->dict:
        async with httpx.AsyncClient(timeout=30) as c:
            queued=await c.post(f"{self.base_url}/prompt",json={"prompt":workflow});queued.raise_for_status();prompt_id=queued.json()["prompt_id"]
            for _ in range(600):
                if should_cancel and await should_cancel():
                    try:await c.post(f"{self.base_url}/interrupt")
                    finally:raise asyncio.CancelledError("Image generation cancelled")
                await asyncio.sleep(1);history=await c.get(f"{self.base_url}/history/{prompt_id}");history.raise_for_status();entry=history.json().get(prompt_id)
                if not entry:continue
                for node in entry.get("outputs",{}).values():
                    images=node.get("images",[])
                    if images:
                        image=images[0];view=await c.get(f"{self.base_url}/view",params={"filename":image["filename"],"subfolder":image.get("subfolder",""),"type":image.get("type","output")});view.raise_for_status();output.parent.mkdir(parents=True,exist_ok=True);output.write_bytes(view.content);return {"prompt_id":prompt_id,"source":image}
                raise RuntimeError("ComfyUI completed without an image output")
        raise TimeoutError("ComfyUI image generation timed out")
