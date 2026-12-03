from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from app.config import cfg
from app.logging_setup import logger
from app.routing import _split_config_model_key
from app.state import state

router = APIRouter()


# ============================================================
# 🗂️ GATEWAY-КАТАЛОГ (/v1/models, OpenRouter-совместимый)
# ============================================================


def _iso_utc(ts) -> str | None:
    """Unix-время → ISO-8601 UTC (например, 2026-01-01T00:00:00Z) или None."""
    try:
        value = float(ts)
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    try:
        return datetime.fromtimestamp(value, tz=timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
    except (OverflowError, OSError, ValueError):
        return None


def _per_token(price_1m) -> str:
    """Цена за 1M токенов → цена за 1 токен строкой (без экспоненты)."""
    try:
        value = float(price_1m) / 1_000_000
    except (TypeError, ValueError):
        return "0"
    if value == 0:
        return "0"
    return f"{value:.12f}".rstrip("0").rstrip(".") or "0"


def _as_float(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _provider_display_name(provider: str) -> str:
    p_cfg = state.providers.get(provider, {})
    return p_cfg.get("display_name") or provider


def _base_currency() -> str:
    return cfg.get("currency", {}).get("base", "RUB")


def _require_tools() -> bool:
    """`claude_gateway.require_tools` (default true)."""
    gateway = cfg.get("claude_gateway") or {}
    if not isinstance(gateway, dict):
        return True
    return bool(gateway.get("require_tools", True))


def _tools_allowed(info: dict) -> bool:
    """
    require_tools: из кэша исключаем только записи с непустым
    `supported_parameters`, где нет `tools`. Пустой/отсутствующий список
    считаем «неизвестно» и включаем (BC и старые фикстуры).
    """
    if not _require_tools():
        return True
    supported = info.get("supported_parameters") or []
    if not supported:
        return True
    return "tools" in supported


_ID_FORMATS = ("bare", "provider/vendor/model")
_DEFAULT_ID_FORMAT = "provider/vendor/model"


def _id_format() -> str:
    """Формат id в каталоге (`claude_gateway.id_format`, default provider/vendor/model)."""
    gateway = cfg.get("claude_gateway") or {}
    value = gateway.get("id_format", _DEFAULT_ID_FORMAT) if isinstance(gateway, dict) else _DEFAULT_ID_FORMAT
    if value not in _ID_FORMATS:
        logger.warning(
            f"⚠️ Неизвестный claude_gateway.id_format '{value}', "
            f"используется '{_DEFAULT_ID_FORMAT}'"
        )
        return _DEFAULT_ID_FORMAT
    return value


def _build_entry(
    provider: str,
    model_id: str,
    info: dict | None,
    model_cfg: dict | None = None,
    id_format: str = _DEFAULT_ID_FORMAT,
) -> dict:
    """Собирает запись каталога в схеме OpenRouter (спринт 9, §4.1)."""
    info = info or {}
    model_cfg = model_cfg or {}

    name = info.get("name") or model_cfg.get("name") or model_id
    description = info.get("description", "")
    context_length = info.get("context_length", 0) or 0

    input_mods = info.get("input_modalities") or ["text"]
    output_mods = info.get("output_modalities") or ["text"]
    supported = info.get("supported_parameters") or []

    if info:
        input_price = _as_float(info.get("input_price_1m", 0.0))
        output_price = _as_float(info.get("output_price_1m", 0.0))
        currency = info.get("currency") or model_cfg.get("currency") or _base_currency()
    else:
        input_price = _as_float(model_cfg.get("input_price", 0.0))
        output_price = _as_float(model_cfg.get("output_price", 0.0))
        currency = model_cfg.get("currency") or _base_currency()

    created = info.get("created") or 0
    if not created:
        created = state.provider_last_sync.get(provider) or 0
    created = int(created or 0)

    # bare: id = model_id, но model_id без "/" (например, ollama
    # "qwen3.8-cyber:latest") оставляем 2-сегментным: provider/model_id.
    if id_format == "bare" and "/" in model_id:
        entry_id = model_id
    else:
        entry_id = f"{provider}/{model_id}"
    return {
        "id": entry_id,
        "object": "model",
        "type": "model",
        "canonical_slug": entry_id,
        "name": name,
        "display_name": f"{_provider_display_name(provider)} · {name}",
        "created": created,
        "created_at": _iso_utc(created),
        "description": description,
        "context_length": context_length,
        "architecture": {
            "modality": f"{'+'.join(input_mods)}->{'+'.join(output_mods)}",
            "input_modalities": input_mods,
            "output_modalities": output_mods,
            "tokenizer": "Other",
            "instruct_type": None,
        },
        "pricing": {
            "prompt": _per_token(input_price),
            "completion": _per_token(output_price),
            "currency": currency,
        },
        "pricing_1m": {
            "input": input_price,
            "output": output_price,
            "currency": currency,
        },
        "top_provider": {
            "context_length": context_length,
            "max_completion_tokens": None,
            "is_moderated": False,
        },
        "supported_parameters": supported,
        "capabilities": {
            "tools": "tools" in supported,
            "images": "image" in input_mods or bool(info.get("supports_images")),
            "reasoning": "reasoning" in supported,
        },
        "owned_by": provider,
        "provider": provider,
    }


def _catalog_entries() -> list[dict]:
    """Собирает каталог: кэш провайдеров + `config.yaml:models`."""
    id_format = _id_format()
    entries: dict[str, dict] = {}

    def _dedup_key(provider: str, model_id: str, entry: dict) -> str:
        # bare: дедуп по итоговому id (один bare id — одна запись);
        # path-форма: как раньше — по composite-ключу.
        if id_format == "bare":
            return entry["id"]
        return f"{provider}::{model_id}"

    # 1. Кэш провайдеров — ключи "provider::model_id"
    for key, info in state.available_models.items():
        if "::" in key:
            provider = key.split("::", 1)[0]
        else:
            provider = info.get("provider") or state.default_provider
        if not state.is_provider_enabled(provider):
            continue
        if not _tools_allowed(info):
            continue
        model_id = info.get("id") or (
            key.split("::", 1)[1] if "::" in key else key
        )
        entry = _build_entry(provider, model_id, info, id_format=id_format)
        dedup_key = _dedup_key(provider, model_id, entry)
        existing = entries.get(dedup_key)
        if existing is None:
            entries[dedup_key] = entry
        elif (
            provider == state.default_provider
            and existing.get("provider") != state.default_provider
        ):
            # Дубль между провайдерами — предпочитаем default_provider.
            entries[dedup_key] = entry

    if not state.available_models:
        logger.warning(
            "📭 Каталог моделей пуст — выполните Sync (/models/sync). "
            "Показываю только модели из config.yaml"
        )

    # 2. config.yaml:models — операторский override, включаем всегда
    for key, model_cfg in cfg.get("models", {}).items():
        provider, model_id = _split_config_model_key(key)
        provider = provider or state.default_provider
        if not state.is_provider_enabled(provider):
            continue
        composite = f"{provider}::{model_id}"
        info = state.available_models.get(composite)
        entry = _build_entry(
            provider, model_id, info, model_cfg, id_format=id_format
        )
        # config.yaml перекрывает кэш
        entries[_dedup_key(provider, model_id, entry)] = entry

    return sorted(entries.values(), key=lambda e: e["display_name"])


def _find_entry(
    entries: list[dict], requested: str, id_format: str = _DEFAULT_ID_FORMAT
) -> dict | None:
    """
    Ищет запись каталога по id в любой форме (в любом режиме):
    bare, `provider/vendor/model`, `provider::vendor/model`.

    При неоднозначности предпочитает `state.default_provider`.
    """
    requested = (requested or "").strip()
    if not requested:
        return None

    # 1. Точное совпадение id — раньше provider hint. Чинит bare id,
    #    совпадающий с именем провайдера ("alpha/foo" у провайдера "beta").
    exact = [entry for entry in entries if entry["id"] == requested]
    if exact:
        if len(exact) > 1:
            for entry in exact:
                if entry["provider"] == state.default_provider:
                    return entry
        return exact[0]

    def _matches(entry: dict) -> bool:
        provider = entry["provider"]
        entry_id = entry["id"]
        if "::" in requested:
            rp, rm = requested.split("::", 1)
            return rp == provider and (
                entry_id == rm or entry_id == f"{provider}/{rm}"
            )
        if "/" in requested:
            first, rest = requested.split("/", 1)
            if first in state.providers:
                return first == provider and (
                    entry_id == rest or entry_id == f"{provider}/{rest}"
                )
            return entry_id == requested or entry_id == f"{provider}/{requested}"
        return entry_id == requested or entry_id == f"{provider}/{requested}"

    # 2. Прежняя логика с provider hint (`provider::model`, `provider/model`, bare).
    matches = [entry for entry in entries if _matches(entry)]
    if not matches:
        return None
    # 3. При неоднозначности — приоритет default_provider.
    if len(matches) > 1:
        for entry in matches:
            if entry["provider"] == state.default_provider:
                return entry
    return matches[0]


@router.get("/v1/models")
async def list_models():
    """OpenRouter-совместимый каталог моделей (спринт 9, B12)."""
    data = _catalog_entries()
    return {
        "object": "list",
        "data": data,
        "total_count": len(data),
        "links": {"next": None},
    }


@router.get("/v1/models/{model_id:path}")
async def get_model(model_id: str):
    """Карточка модели по id (спринт 9, B12)."""
    entry = _find_entry(_catalog_entries(), model_id, _id_format())
    if entry is None:
        return JSONResponse(
            status_code=404,
            content={
                "error": {
                    "message": "Model not found",
                    "type": "invalid_request_error",
                    "code": "model_not_found",
                }
            },
        )
    return entry


@router.get("/models/available")
async def get_available_models(refresh: bool = Query(False)):
    if refresh:
        try:
            await state.sync_models_from_provider()
        except Exception as e:
            logger.error(f"Ошибка синка при refresh: {e}")

    # Группировка по провайдерам
    providers_dict = {}
    for p_name, model_ids in state.models_by_provider.items():
        enabled = state.is_provider_enabled(p_name)
        if enabled:
            models_list = []
            for mid in model_ids:
                key = f"{p_name}::{mid}"
                if key in state.available_models:
                    models_list.append(state.available_models[key])
        else:
            models_list = []
        providers_dict[p_name] = {
            "enabled": enabled,
            "last_sync": state.provider_last_sync.get(p_name),
            "count": len(models_list),
            "models": models_list,
        }

    # Плоский список (BC)
    flat = sorted(
        state.available_models.values(),
        key=lambda m: m.get("name", m["id"]),
    )

    return {
        "providers": providers_dict,
        "models": flat,
        "last_sync": state._models_last_sync,
    }


@router.post("/models/sync")
async def sync_models(request: Request):
    body = {}
    try:
        raw = await request.body()
        if raw:
            body = await request.json()
    except Exception:
        pass

    provider = body.get("provider") if isinstance(body, dict) else None

    # F2: проверка enabled для конкретного провайдера
    if provider and provider in state.providers:
        if not state.is_provider_enabled(provider):
            raise HTTPException(
                status_code=409,
                detail=f"Provider '{provider}' is disabled"
            )

    try:
        result = await state.sync_models_from_provider(provider)
        # BC: результат может не содержать status/results
        payload = {"status": result.get("status", "ok"), **result}
        if payload["status"] == "error":
            raise HTTPException(status_code=502, detail=payload)
        return payload
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Sync failed: {e}")
