from fastapi import APIRouter

from app.services.system_monitor import system_snapshot

router = APIRouter(prefix="/system", tags=["system"])


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "healthy", "service": "storyforge-api"}


@router.get("/hardware")
def hardware() -> dict:
    return system_snapshot()

