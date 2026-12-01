from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from app import paths

router = APIRouter()

ADMIN_HTML_FILE = paths.STATIC_DIR / "admin.html"

@router.get("/", include_in_schema=False)
async def root():
    """Корень → редирект на админку (иначе 404 при заходе на порт)."""
    return RedirectResponse(url="/admin")


@router.get("/admin")
async def admin_page():
    """Веб-страница админки: логи + управление агентами."""
    if ADMIN_HTML_FILE.exists():
        return FileResponse(ADMIN_HTML_FILE, media_type="text/html")
    return HTMLResponse("<h1>admin.html not found</h1>")
