from fastapi import APIRouter
from app.core.config import settings
from app.inference.providers.ollama import OllamaProvider
router=APIRouter(prefix="/models",tags=["models"])

@router.get("/providers")
async def providers():
    status=await OllamaProvider().status()
    return [{"provider":status.provider,"available":status.available,"detail":status.detail,"models":status.models,"active_model":settings.ollama_model or None}]
