from __future__ import annotations

import os
import re
import time

from dotenv import load_dotenv
from fastapi import APIRouter, HTTPException, Request

from app import paths
from app.logging_setup import logger
from app.proxy import invalidate_provider_clients, sanitize_ascii
from app.state import get_provider_client, state

router = APIRouter()

@router.get("/providers")
async def get_providers():
    """Возвращает список провайдеров (без API-ключей)."""
    result = {}
    for name, p in state.providers.items():
        result[name] = {k: v for k, v in p.items() if k != "api_key"}
        # F2: добавляем enabled (по умолчанию true)
        result[name]["enabled"] = p.get("enabled", True)
        # Показываем только маску ключа (первые 4 + последние 4 символа)
        key_env = p.get("api_key_env", "")
        api_key = os.getenv(key_env, "")
        if api_key:
            masked = api_key[:4] + "*" * (len(api_key) - 8) + api_key[-4:]
            result[name]["api_key_masked"] = masked
        result[name]["has_api_key"] = bool(api_key)
    return {
        "providers": result,
        "active_provider": state.default_provider,
        "default_provider": state.default_provider,
    }


@router.post("/providers")
async def add_provider(request: Request):
    """Добавляет или обновляет провайдера."""
    try:
        data = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON")

    name = data.get("name", "").strip().lower()
    if not name:
        raise HTTPException(status_code=400, detail="Provider name is required")
    if not re.match(r"^[a-z][a-z0-9_]{2,30}$", name):
        raise HTTPException(
            status_code=400, detail="Invalid provider name (3-30 chars, a-z0-9_)"
        )

    provider = {
        "display_name": data.get("display_name", name),
        "base_url": data.get("base_url", ""),
        "api_key_env": data.get("api_key_env", f"{name.upper()}_API_KEY"),
        "default": data.get("default", False),
        "enabled": data.get("enabled", True),
        "models_endpoint": data.get("models_endpoint", ""),
        # SSL: verify_ssl=false — для self-signed; ca_bundle — путь к своему CA
        "verify_ssl": data.get("verify_ssl", True),
        "ca_bundle": data.get("ca_bundle", ""),
        # Новые поля Phase 1
        "requires_api_key": data.get("requires_api_key", True),
        "pricing_mode": data.get("pricing_mode", "auto"),
        "extra_headers": data.get("extra_headers", {}),
    }

    if not provider["base_url"]:
        raise HTTPException(status_code=400, detail="base_url is required")

    # F2: инвариант «default_provider всегда включён».
    # Проверяем по ИТОГОВОМУ состоянию, а не по предшествующему:
    # - провайдер, который станет default'ом (default=true), обязан быть включён;
    # - текущий default_provider тоже нельзя выключить.
    # Иначе default_provider окажется выключенным → все запросы упираются
    # в 400 "Provider 'X' is disabled".
    becomes_default = provider.get("default", False) or name == state.default_provider
    if becomes_default and not provider.get("enabled", True):
        raise HTTPException(
            status_code=400,
            detail=f"Cannot disable default provider '{name}'"
        )

    # Если провайдер уже существует — обновляем, сохраняя ключи
    old_provider = state.providers.get(name, {})
    for k in ["api_key", "api_key_masked", "has_api_key"]:
        if k in old_provider:
            del old_provider[k]

    state.providers[name] = provider

    # SSL-настройки могли измениться — сбрасываем кэш клиентов этого провайдера
    await invalidate_provider_clients(name)

    # Если default — снимаем default с остальных
    if data.get("default", False):
        for p_name in state.providers:
            state.providers[p_name]["default"] = p_name == name
        state.default_provider = name

    # Сохраняем API-ключ, если передан
    api_key_value = data.get("api_key", "")
    if api_key_value:
        await set_env_key(provider["api_key_env"], api_key_value)

    # Сохраняем config.yaml
    await state.save_config_yaml()

    logger.info(f"🔌 Провайдер '{name}' сохранён")
    return {
        "status": "ok",
        "provider": provider,
        "active": name == state.default_provider,
    }


async def set_env_key(key_env: str, value: str):
    """Записывает/обновляет API-ключ в .env файл (атомарно)."""
    env_file = paths.env_file()
    if env_file.exists():
        content = env_file.read_text(encoding="utf-8")
        if f"{key_env}=" in content:
            # Заменяем существующий ключ
            lines = []
            replaced = False
            for line in content.splitlines():
                if line.startswith(f"{key_env}="):
                    lines.append(f"{key_env}={value}")
                    replaced = True
                else:
                    lines.append(line)
            if not replaced:
                lines.append(f"{key_env}={value}")
            state._atomic_write(env_file, "\n".join(lines) + "\n")
        else:
            with open(env_file, "a", encoding="utf-8") as f:
                f.write(f"\n{key_env}={value}\n")
    else:
        state._atomic_write(env_file, f"{key_env}={value}\n")
    # Обновляем в runtime
    load_dotenv(paths.env_file(), override=True)
    logger.info(f"🔑 API-ключ {key_env} обновлён в .env")


@router.delete("/providers/{name}")
async def delete_provider(name: str):
    """Удаляет провайдера."""
    if name not in state.providers:
        raise HTTPException(status_code=404, detail=f"Provider '{name}' not found")
    if len(state.providers) <= 1:
        raise HTTPException(status_code=400, detail="Cannot delete the last provider")

    # F2: новый default выбираем ТОЛЬКО среди включённых провайдеров.
    # Раньше брался первый ключ словаря — он мог быть выключенным, и тогда
    # default_provider становился выключенным → все запросы упирались в
    # 400 "Provider 'X' is disabled". Если включённых не осталось — отказ
    # (удалять последнего включённого провайдера нельзя).
    next_default = None
    if name == state.default_provider:
        candidates = [
            p
            for p in state.providers
            if p != name and state.is_provider_enabled(p)
        ]
        if not candidates:
            raise HTTPException(
                status_code=400,
                detail="Cannot delete the last enabled provider"
            )
        next_default = candidates[0]

    del state.providers[name]
    await invalidate_provider_clients(name)

    # Если удалили активного — назначаем первого ВКЛЮЧЁННОГО
    if next_default is not None:
        state.default_provider = next_default
        state.providers[state.default_provider]["default"] = True

    await state.save_config_yaml()
    logger.info(f"\U0001f50c Провайдер '{name}' удалён")
    return {"status": "ok", "active_provider": state.default_provider, "default_provider": state.default_provider}


@router.delete("/providers/{name}/key")
async def delete_provider_key(name: str):
    """Удаляет API-ключ провайдера из .env и os.environ (F3)."""
    if name not in state.providers:
        raise HTTPException(status_code=404, detail=f"Provider '{name}' not found")

    api_key_env = state.providers[name].get("api_key_env", "")
    if not api_key_env:
        raise HTTPException(
            status_code=400,
            detail=f"Provider '{name}' does not use an API key"
        )

    # 1. Удаляем строку KEY= из .env (атомарно)
    key_removed = False
    env_file = paths.env_file()
    if env_file.exists():
        content = env_file.read_text(encoding="utf-8")
        new_lines = []
        for line in content.splitlines():
            if line.startswith(f"{api_key_env}="):
                key_removed = True
                # пропускаем эту строку
            else:
                new_lines.append(line)
        if key_removed:
            state._atomic_write(env_file, "\n".join(new_lines) + "\n")

    # 2. Удаляем из os.environ текущего процесса
    env_cleared = os.environ.pop(api_key_env, None) is not None

    logger.info(
        f"\U0001f511 API-ключ {api_key_env} удалён "
        f"(key_removed={key_removed}, env_cleared={env_cleared})"
    )
    return {
        "status": "ok",
        "provider": name,
        "api_key_env": api_key_env,
        "key_removed": key_removed,
        "env_cleared": env_cleared,
    }


@router.post("/providers/{name}/test")
async def test_provider(name: str, request: Request):
    """
    F10: серверная проверка провайдера (Test connection).

    Проверка идёт сервер-к-серверу — CORS не существует. Тело опционально:
    - {} → проверять сохранённый ключ (из api_key_env)
    - {"api_key": "..."} → проверить ещё не сохранённый ключ
      (ключ из тела НЕ сохраняется в .env).

    Ответ всегда 200 с диагностикой; 404 — только если провайдера нет.
    """
    if name not in state.providers:
        raise HTTPException(status_code=404, detail=f"Provider '{name}' not found")

    provider = state.providers[name]
    endpoint = provider.get("models_endpoint", "")

    # Тело опционально — пустое/битое трактуем как {}.
    body: dict = {}
    try:
        raw = await request.body()
        if raw:
            parsed = await request.json()
            if isinstance(parsed, dict):
                body = parsed
    except Exception:
        body = {}

    # Ключ: из тела приоритетнее сохранённого (проверяем ещё не сохранённый).
    body_key = body.get("api_key") if isinstance(body, dict) else None
    key_env = provider.get("api_key_env", "")
    api_key = body_key or os.getenv(key_env, "")

    def _finish(
        status: str,
        reachable: bool,
        auth_ok: bool | None,
        http_status: int | None,
        models_count: int | None,
        latency_ms: int,
        error: str | None,
    ) -> dict:
        """Единая точка: один INFO-лог на вызов + ответ контракта F10."""
        logger.info(
            f"\U0001f9ea Тест провайдера '{name}': {status} "
            f"(HTTP {http_status}, {latency_ms}ms)"
        )
        return {
            "status": status,
            "provider": name,
            "reachable": reachable,
            "auth_ok": auth_ok,
            "http_status": http_status,
            "models_count": models_count,
            "latency_ms": latency_ms,
            "url": endpoint,
            "error": error,
        }

    # 1. models_endpoint не настроен
    if not endpoint:
        return _finish(
            "error", False, None, None, None, 0, "models_endpoint не настроен"
        )

    # 2. Ключ требуется, но его нет ни в .env, ни в теле — без исходящего запроса
    if provider.get("requires_api_key", True) and not api_key:
        return _finish(
            "error", False, False, None, None, 0,
            f"Missing API key: {key_env}",
        )

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {sanitize_ascii(api_key)}"
    extra = provider.get("extra_headers", {})
    if extra and isinstance(extra, dict):
        headers.update(extra)

    # 3. Исходящий запрос к models_endpoint (таймаут 10с, SSL из конфига)
    client = get_provider_client(name)
    started = time.monotonic()
    try:
        resp = await client.get(endpoint, timeout=10.0, headers=headers)
    except Exception as e:
        latency_ms = int((time.monotonic() - started) * 1000)
        return _finish(
            "error", False, None, None, None, latency_ms,
            f"{type(e).__name__}: {e}",
        )
    latency_ms = int((time.monotonic() - started) * 1000)
    http_status = resp.status_code

    # 4. Успех (2xx) — извлекаем models_count
    if 200 <= http_status < 300:
        models_count: int | None = None
        try:
            data = resp.json()
            # Так же, как в синке: data["data"] → data["models"] → сам массив
            if isinstance(data, dict):
                if isinstance(data.get("data"), list):
                    models_count = len(data["data"])
                elif isinstance(data.get("models"), list):
                    models_count = len(data["models"])
            elif isinstance(data, list):
                models_count = len(data)
        except Exception:
            models_count = None
        return _finish("ok", True, True, http_status, models_count, latency_ms, None)

    # 5. 401/403 — неверный или отозванный ключ
    if http_status in (401, 403):
        return _finish(
            "error", True, False, http_status, None, latency_ms,
            f"HTTP {http_status} — неверный или отозванный ключ",
        )

    # 6. Иной не-2xx
    snippet = (resp.text or "")[:160]
    return _finish(
        "error", True, None, http_status, None, latency_ms,
        f"HTTP {http_status}: {snippet}",
    )
