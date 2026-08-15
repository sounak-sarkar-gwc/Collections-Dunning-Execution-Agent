from __future__ import annotations

from fastapi import APIRouter, Depends

from app.config import Settings, get_settings

router = APIRouter(tags=["health"])


@router.get("/health")
def health(settings: Settings = Depends(get_settings)) -> dict:
    return {
        "status": "ok",
        "groq_narration_enabled": settings.groq_enabled,
        "stage1_max_days": settings.stage1_max_days,
        "stage2_max_days": settings.stage2_max_days,
        "stage3_max_days": settings.stage3_max_days,
    }
