from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from app.config import cfg
from app.logging_setup import logger
from app.routing import _split_config_model_key
from app.state import state

router = APIRouter()

@router.get("/v1/models")
async def list_models():
    """OpenAI-compatible model list (Phase 2 — составные ID)."""
    models_list = []
    seen = set()
    # 1. Модели из config.yaml (override) — с составным ID
    for model_name, model_cfg in cfg.get("models", {}).items():
        provider, mid = _split_config_model_key(model_name)
        composite_id = f"{provider or state.default_provider}::{mid}"
        seen.add(composite_id)
        models_list.append(
            {
                "id": composite_id,
                "object": "model",
                "created": 1700000000,
                "owned_by": model_cfg.get("provider", "SmartRouter"),
            }
        )
    # 2. Модели из кеша — с составным ID (provider + model_id)
    for m in state.get_all_available_models():
        mid = m["id"]
        prov = m.get("provider", state.default_provider)
        # F2: исключаем модели выключенных провайдеров
        if not state.is_provider_enabled(prov):
            continue
        composite_id = f"{prov}::{mid}"
        if composite_id not in seen:
            models_list.append(
                {
                    "id": composite_id,
                    "object": "model",
                    "created": 1700000000,
                    "owned_by": prov,
                }
            )
            seen.add(composite_id)
    return {"object": "list", "data": models_list}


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
