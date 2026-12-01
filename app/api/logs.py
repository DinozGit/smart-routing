from __future__ import annotations

from fastapi import APIRouter, Query

from app.logging_setup import log_buffer

router = APIRouter()

@router.get("/logs")
async def get_logs(level: str = Query(None), limit: int = Query(50)):
    """Возвращает логи из кольцевого буфера."""
    logs = list(log_buffer)
    if level:
        logs = [l for l in logs if l["level"] == level.upper()]
    return logs[-limit:]
