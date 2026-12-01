from __future__ import annotations

import asyncio
import json
import re

import httpx

# ============================================================
# 📦 ЗАВИСИМОСТИ — только «вниз» по графу импортов
# ============================================================
from app import runtime
from app.logging_setup import logger


def sanitize_ascii(value: str) -> str:
    return re.sub(r"[^\x00-\x7F]+", "", str(value))


def _sse_error(message: str, err_type: str, code: int | None) -> str:
    """
    A1b: OpenAI-совместимая SSE-ошибка (объект, а не строка).

    data: {"error": {"message": ..., "type": ..., "code": ...}}

    Клиенты (Zed/Cline/Cursor) ждут struct ResponseStreamError, а не строку.
    """
    payload = {"error": {"message": message, "type": err_type, "code": code}}
    return "data: " + json.dumps(payload) + "\n\n"


async def invalidate_provider_clients(provider_name: str):
    """Сбрасывает кэш SSL-клиентов провайдера (после смены настроек SSL)."""
    stale = [k for k in runtime._provider_clients if k.startswith(f"{provider_name}|")]
    for key in stale:
        client = runtime._provider_clients.pop(key)
        try:
            # aclose() — асинхронный сброс пула; lifespan закроет клиент при остановке
            await client.aclose()
        except Exception:
            pass
    if stale:
        logger.info(f"🔄 Сброшен кэш SSL-клиентов для провайдера '{provider_name}'")


async def post_with_retry(
    client: httpx.AsyncClient,
    url: str,
    body: dict,
    headers: dict,
    label: str = "",
    attempts: int = runtime.RETRY_ATTEMPTS,
):
    """
    POST с повторами при сетевых/SSL-ошибках.

    Повторяем только ошибки уровня соединения (TLS handshake, connect, read timeout) —
    в этих случаях запрос точно не был отправлен провайдеру, поэтому повтор безопасен.
    """
    last_exc: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            return await client.post(url, json=body, headers=headers)
        except runtime.RETRYABLE_ERRORS as e:
            last_exc = e
            if attempt >= attempts:
                raise
            delay = runtime.RETRY_BACKOFF * (2 ** (attempt - 1))
            logger.warning(
                f"🔄 Повтор {attempt}/{attempts} через {delay:.1f}s — "
                f"{type(e).__name__}: {e} → {url} {label}"
            )
            await asyncio.sleep(delay)
    raise last_exc or RuntimeError("post_with_retry: retry loop exhausted")  # pragma: no cover — недостижимо
