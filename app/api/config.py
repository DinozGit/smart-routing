from __future__ import annotations

import os

from fastapi import APIRouter, HTTPException, Request

from app.config import DEFAULT_MAX_TOKENS, ROLES_CFG
from app.logging_setup import logger
from app.routing import (
    _model_in_catalog,
    _normalize_to_composite,
    resolve_model_spec,
)
from app.state import (
    _build_fallback_chain,
    get_role_default_model,
    get_role_fallback_model,
    get_role_fallback_models,
    state,
)

router = APIRouter()

@router.get("/config")
async def get_config():
    """Возвращает текущую конфигурацию маршрутизации."""
    return state.config


@router.get("/roles")
async def get_roles():
    """Возвращает роли и их модели (default + fallback) из config.yaml."""
    roles = {}
    for role_name, role_cfg in ROLES_CFG.items():
        # Вычисляем context_limit из модели роли (models_cache.json)
        role_model = get_role_default_model(role_name)
        context_limit = None
        if role_model:
            info = state.get_model_info(role_model)
            if info:
                context_limit = info.get("context_length")
        roles[role_name] = {
            "name": role_cfg.get("name", role_name),
            "description": role_cfg.get("description", ""),
            "default_model": role_cfg.get("default_model", ""),
            "fallback_model": get_role_fallback_model(role_name) or "",
            "fallback_models": get_role_fallback_models(role_name),
            "agents": role_cfg.get("agents", []),
            "capabilities": role_cfg.get("capabilities", {}),
            "context_limit": context_limit,
        }
    return {"roles": roles}


@router.get("/roles/{name}/chain")
async def get_role_chain(name: str):
    """Эффективная цепочка fallback для роли с данными о провайдерах."""
    role_model = get_role_default_model(name) or ""
    chain_specs = _build_fallback_chain(role_model, name)
    result = []
    for spec in chain_specs:
        prov, mid = (spec.split("::", 1) if "::" in spec else (None, spec))
        info = state.get_model_info(mid, prov) if prov else None
        if not info:
            info = state.get_model_info(mid)
        result.append({
            "spec": spec,
            "provider": prov,
            "model_id": mid,
            "input_price_1m": (info or {}).get("input_price_1m", 0),
            "output_price_1m": (info or {}).get("output_price_1m", 0),
            "currency": (info or {}).get("currency", "RUB"),
            "supports_images": (info or {}).get("supports_images", False),
        })
    return {"role": name, "chain": result}


@router.get("/roles/tuning")
async def get_roles_tuning():
    """Возвращает все tuning-конфиги для ролей."""
    return state.config.get("role_tuning", {})


@router.get("/roles/{name}/tuning")
async def get_role_tuning(name: str):
    """Возвращает tuning-конфиг для конкретной роли (+ A4 поля)."""
    tuning = state.config.get("role_tuning", {})
    if name not in tuning:
        raise HTTPException(
            status_code=404, detail=f"Role '{name}' not found in tuning"
        )

    result = dict(tuning[name])
    result["context_limit"] = None
    result["max_tokens_cap"] = None
    result["max_tokens_effective"] = DEFAULT_MAX_TOKENS
    result["model"] = None
    result["provider"] = None
    result["provider_display_name"] = None

    # Составная спецификация модели роли + провайдер
    role_model = get_role_default_model(name)
    if role_model:
        spec = _normalize_to_composite(role_model, source="config")
        result["model"] = spec
        prov, _ = resolve_model_spec(spec, source="config")
        result["provider"] = prov
        p_cfg = state.providers.get(prov, {})
        result["provider_display_name"] = p_cfg.get("display_name", prov)

        info = state.get_model_info(spec)
        if info:
            context_limit = info.get("context_length")
            result["context_limit"] = context_limit
            if context_limit:
                result["max_tokens_cap"] = int(context_limit * 0.6)

    # max_tokens_effective — что реально применится, если клиент молчит
    cap = result["max_tokens_cap"]
    configured = result.get("max_tokens")
    if configured is not None:
        result["max_tokens_effective"] = (
            min(configured, cap) if cap else configured
        )
    else:
        result["max_tokens_effective"] = (
            min(cap, DEFAULT_MAX_TOKENS) if cap else DEFAULT_MAX_TOKENS
        )

    return result


@router.put("/roles/{name}/tuning")
async def update_role_tuning(name: str, request: Request):
    """Сохраняет tuning-конфиг для роли."""
    try:
        data = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON body")

    tuning = state.config.get("role_tuning", {})
    if name not in tuning:
        raise HTTPException(
            status_code=404, detail=f"Role '{name}' not found in tuning"
        )

    # Валидируем и обновляем разрешённые поля
    allowed = {
        "temperature",
        "top_p",
        "presence_penalty",
        "frequency_penalty",
        "system_prompt_prefix",
        "max_tokens",
    }

    # A4: max_tokens — None (авто) или целое > 0. Не обрезаем по cap при сохранении.
    if "max_tokens" in data:
        mt = data["max_tokens"]
        if mt is not None and (
            not isinstance(mt, int) or isinstance(mt, bool) or mt <= 0
        ):
            raise HTTPException(
                status_code=400,
                detail="max_tokens must be a positive integer or null",
            )

    for key in allowed:
        if key in data:
            tuning[name][key] = data[key]

    state.config["role_tuning"] = tuning
    await state.save_config(state.config)
    logger.info(f"🎚️ Tuning updated for role '{name}'")
    return {"status": "ok", "tuning": tuning[name]}


@router.post("/config")
async def update_config(request: Request):
    try:
        new_config = await request.json()

        # A2: валидация role_fallbacks — только предупреждения, без блокировки.
        warnings: list[str] = []
        role_fallbacks = (
            new_config.get("role_fallbacks")
            if isinstance(new_config, dict)
            else None
        )
        if isinstance(role_fallbacks, dict):
            for role, value in role_fallbacks.items():
                if isinstance(value, str):
                    models = [value] if value.strip() else []
                elif isinstance(value, list):
                    models = [
                        x for x in value if isinstance(x, str) and x.strip()
                    ]
                else:
                    models = []
                for m in models:
                    try:
                        if not _model_in_catalog(m):
                            warnings.append(
                                f"role_fallbacks.{role}: модель '{m}' "
                                f"не найдена в каталоге"
                            )
                            continue
                        # Дубликат primary
                        primary = (
                            state.config.get("role_models", {}).get(role)
                            or get_role_default_model(role)
                        )
                        if m == primary:
                            warnings.append(
                                f"role_fallbacks.{role}: модель '{m}' "
                                f"дублирует primary"
                            )
                        # Провайдер выключен / нет ключа
                        if "::" in m:
                            prov, _ = m.split("::", 1)
                            if prov not in state.providers:
                                continue
                            if not state.is_provider_enabled(prov):
                                warnings.append(
                                    f"role_fallbacks.{role}: провайдер '{prov}' выключен"
                                )
                            key_env = state.get_provider_key_env(prov)
                            if not os.getenv(key_env, ""):
                                warnings.append(
                                    f"role_fallbacks.{role}: нет ключа для '{prov}'"
                                )
                        # Для worker_img — проверка vision
                        if role == "worker_img":
                            mid = m.split("::", 1)[1] if "::" in m else m
                            info = state.get_model_info(mid)
                            if info and not info.get("supports_images", False):
                                warnings.append(
                                    f"role_fallbacks.{role}: '{m}' не поддерживает изображения"
                                )
                    except Exception as e:
                        warnings.append(f"role_fallbacks.{role}: проверка не удалась: {e}")

        await state.save_config(new_config)
        return {"status": "ok", "config": state.config, "warnings": warnings}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))
