# ruff: noqa: I001
# Порядок импортов намеренный: config грузит .env раньше, чем runtime читает env.
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

# ============================================================
# 📦 ЗАВИСИМОСТИ — только «вниз» по графу импортов
# ============================================================
# Порядок импорта задаёт порядок побочных эффектов:
# пути (mkdir) → логирование → .env + config.yaml → транспорт → state → api.
from app import paths
from app.logging_setup import logger
from app.config import cfg
from app import runtime
from app.state import state
from app.api import (
    admin,
    anthropic,
    chat,
    config as config_api,
    logs,
    models,
    money,
    providers,
)


# ============================================================
# 🚀 FASTAPI ПРИЛОЖЕНИЕ
# ============================================================

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Современный способ задать startup/shutdown (заменяет @app.on_event)."""
    yield
    # shutdown: закрываем HTTP-клиенты и сохраняем usage
    state._save_usage()
    # Закрытие клиентов ограничено по времени: зависший сокет не должен
    # блокировать Ctrl+C (B8).
    try:
        await asyncio.wait_for(runtime.http_client.aclose(), timeout=5)
    except Exception as e:
        logger.warning(f"⚠️ shutdown: aclose не завершился за 5 с: {e}")
    for _client in list(runtime._provider_clients.values()):
        try:
            await asyncio.wait_for(_client.aclose(), timeout=5)
        except Exception as e:
            logger.warning(f"⚠️ shutdown: aclose провайдера не завершился за 5 с: {e}")
    runtime._provider_clients.clear()


app = FastAPI(title="SmartRouter", lifespan=lifespan)

# Mount static files for admin UI
app.mount("/static", StaticFiles(directory=str(paths.STATIC_DIR)), name="static")

# Подключаем маршруты из app/api/*
app.include_router(admin.router)
app.include_router(models.router)
app.include_router(money.router)
app.include_router(logs.router)
app.include_router(config_api.router)
app.include_router(providers.router)
app.include_router(chat.router)
app.include_router(anthropic.router)


# ============================================================
# 🚀 ЗАПУСК СЕРВЕРА
# ============================================================
SERVER_CFG = cfg.get("server", {})
ROUTER_PORT = int(SERVER_CFG.get("router_port", 8765))
ADMIN_PORT = int(SERVER_CFG.get("admin_port", 8766))
ADMIN_HOST = str(SERVER_CFG.get("admin_host", "127.0.0.1"))
SINGLE_PORT = bool(SERVER_CFG.get("single_port", True))


def _run_single_port():
    """Single-port mode: everything on router_port (default)."""
    logger.info(
        f"🚀 SmartRouter запущен на http://{ADMIN_HOST}:{ROUTER_PORT} "
        f"(single-port: router + admin)"
    )
    # Передаём объект app, а не строку "router:app" — иначе uvicorn
    # импортирует модуль второй раз (двойной state и дубли логов).
    uvicorn.run(
        app,
        host=ADMIN_HOST,
        port=ROUTER_PORT,
        reload=False,
        timeout_graceful_shutdown=10,
    )


def _run_dual_port():
    """Dual-port mode: router on router_port, admin on admin_port."""
    import asyncio
    import threading

    def run_admin():
        """Runs admin server in a separate thread."""
        admin_config = uvicorn.Config(
            app=app,
            host=ADMIN_HOST,
            port=ADMIN_PORT,
            reload=False,
            log_level="warning",
            timeout_graceful_shutdown=10,
        )
        admin_server = uvicorn.Server(admin_config)
        asyncio.run(admin_server.serve())

    admin_thread = threading.Thread(target=run_admin, daemon=True)
    admin_thread.start()
    logger.info(
        f"🚀 SmartRouter: router on http://{ADMIN_HOST}:{ROUTER_PORT}, "
        f"admin on http://{ADMIN_HOST}:{ADMIN_PORT}"
    )
    uvicorn.run(
        app,
        host=ADMIN_HOST,
        port=ROUTER_PORT,
        reload=False,
        timeout_graceful_shutdown=10,
    )


def run():
    """Точка входа: запуск сервера в single- или dual-port режиме."""
    if SINGLE_PORT:
        _run_single_port()
    else:
        _run_dual_port()
