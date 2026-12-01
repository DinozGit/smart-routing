from __future__ import annotations

import re
from typing import Any, Dict, Tuple

# ============================================================
# 📦 ЗАВИСИМОСТИ — только «вниз» по графу импортов
# ============================================================
from app.config import get_role_for_agent
from app.logging_setup import logger
from app.state import get_role_default_model, state


def _model_in_catalog(spec: str) -> bool:
    """Проверяет наличие модели (составной или голой) в каталоге."""
    if "::" in spec:
        prov, mid = spec.split("::", 1)
        if f"{prov}::{mid}" in state.available_models:
            return True
        return mid in state.models_by_provider.get(prov, [])
    if spec in state.available_models:
        return True
    for ids in state.models_by_provider.values():
        if spec in ids:
            return True
    return False


def _split_config_model_key(key: str) -> tuple[str | None, str]:
    """
    Разделяет ключ из config.yaml models: на (provider, model_id).

    - "deepseek/deepseek-v4-flash" → (None, "deepseek/deepseek-v4-flash")
    - "routerai::deepseek/deepseek-v4-flash" → ("routerai", "deepseek/deepseek-v4-flash")
    - "a::b::c" → ("a", "b::c")
    """
    if "::" in key:
        provider, model_id = key.split("::", 1)
        return provider, model_id
    return None, key


# ============================================================
# 🧠 ПРЕДКОМПИЛИРОВАННЫЕ РЕГУЛЯРНЫЕ ВЫРАЖЕНИЯ (ОПТИМИЗАЦИЯ)
# ============================================================
# Паттерн для явного тега агента в user-сообщении: [AGENT:name]
AGENT_TAG_PATTERN = re.compile(r"\[AGENT:(\w+)\]", re.IGNORECASE)


# ============================================================
# 🧠 УМНАЯ МАРШРУТИЗАЦИЯ
# ============================================================


def resolve_model_spec(spec: str, source: str = "client") -> tuple[str, str]:
    """
    Разбирает спецификацию модели и возвращает (provider, model_id).

    spec может быть:
    - "provider::model_id" — составной ключ
    - "model_id" — голый ID, ищется в каталоге

    source — контекст вызова:
    - "client": голый ID не пересекает провайдеров (ищется только в default_provider)
    - "config": поиск по всем провайдерам (операторский конфиг)

    Если провайдер не указан или не найден — используется default_provider.
    """
    if "::" in spec:
        parts = spec.split("::", 1)
        prov = parts[0]
        model_id = parts[1]
        if prov not in state.providers:
            logger.warning(
                f"\u26a0\ufe0f Неизвестный провайдер '{prov}' в спецификации "
                f"'{spec}', используется default '{state.default_provider}'"
            )
            return state.default_provider, model_id
        # F5: явное указание провайдера
        logger.info(
            f"\U0001f4cd Модель '{model_id}' \u2192 провайдер '{prov}' (источник: явное указание)"
        )
        return prov, model_id

    # Голый model_id — поиск в каталоге
    if not state.models_by_provider:
        # Каталог ещё не загружен
        return state.default_provider, spec

    if source == "client":
        allow_cross = state.config.get("allow_cross_provider_bare_id", False)
        if not allow_cross:
            # Ищем только в каталоге default_provider
            default_provider = state.default_provider
            default_ids = state.models_by_provider.get(default_provider, [])
            if spec in default_ids:
                # F5: найден в каталоге default_provider
                logger.info(
                    f"\U0001f4cd Модель '{spec}' \u2192 провайдер '{default_provider}' (источник: каталог)"
                )
                return default_provider, spec

            # Ищем у других провайдеров
            candidates = []
            for prov, ids in state.models_by_provider.items():
                if prov != default_provider and spec in ids:
                    candidates.append(prov)

            if candidates:
                # F5: голый ID доступен только у других провайдеров
                logger.info(
                    f"\U0001f512 Голый ID '{spec}' доступен только у провайдеров {candidates} "
                    f"\u2014 используется default '{default_provider}' "
                    f"(routing.allow_cross_provider_bare_id=false)"
                )
            else:
                logger.warning(
                    f"\u26a0\ufe0f Модель '{spec}' не найдена в каталоге, "
                    f"используется default '{default_provider}'"
                )
            return default_provider, spec

        # allow_cross_provider_bare_id == true: старое поведение (поиск по всем)
        candidates = []
        for prov, ids in state.models_by_provider.items():
            if spec in ids:
                candidates.append(prov)

        if len(candidates) == 1:
            logger.info(
                f"\U0001f4cd Модель '{spec}' \u2192 провайдер '{candidates[0]}' (источник: каталог)"
            )
            return candidates[0], spec
        elif len(candidates) > 1:
            logger.warning(
                f"\u26a0\ufe0f Модель '{spec}' у нескольких провайдеров: {candidates}, "
                f"используется default '{state.default_provider}'"
            )
        else:
            logger.warning(
                f"\u26a0\ufe0f Модель '{spec}' не найдена в каталоге, "
                f"используется default '{state.default_provider}'"
            )
        return state.default_provider, spec

    # source == "config": старое поведение (поиск по всем провайдерам)
    candidates = []
    for prov, ids in state.models_by_provider.items():
        if spec in ids:
            candidates.append(prov)

    if len(candidates) == 1:
        return candidates[0], spec
    elif len(candidates) > 1:
        logger.warning(
            f"\u26a0\ufe0f Модель '{spec}' у нескольких провайдеров: {candidates}, "
            f"используется default '{state.default_provider}'"
        )
    else:
        logger.warning(
            f"\u26a0\ufe0f Модель '{spec}' не найдена в каталоге, "
            f"используется default '{state.default_provider}'"
        )
    return state.default_provider, spec


def _normalize_to_composite(model_id: str, source: str = "client") -> str:
    """Нормализует model_id в составную спецификацию provider::model_id."""
    if "::" in model_id:
        return model_id
    provider, _ = resolve_model_spec(model_id, source=source)
    return f"{provider}::{model_id}"


def smart_route_model(
    requested_model: str, body: Dict[str, Any]
) -> Tuple[str, str, str]:
    """
    Умная маршрутизация запроса.
    Возвращает (spec, role, reason):
      - spec: составная спецификация "provider::model_id"
      - role: имя роли (coordinator / worker_default / worker_img) или ""
      - reason: человекочитаемое объяснение
    """
    # 0. Явная составная спецификация от клиента ("provider::model") — точное указание.
    #    Уважаем её: модель и провайдер как есть, ролевые настройки не применяются.
    if "::" in requested_model:
        prov = requested_model.split("::", 1)[0]
        if prov in state.providers:
            return requested_model, "", "Явная спецификация провайдера"

    # 1. Явная модель — если уже содержит flash или qwen, резолвим в составной вид
    if any(m in requested_model.lower() for m in ["flash", "qwen"]):
        spec = _normalize_to_composite(requested_model, source="client")
        return spec, "", "Без изменений (уже дешевая)"

    messages = body.get("messages", [])
    if not messages:
        coord_model = (
            state.config.get("role_models", {}).get("coordinator")
            or get_role_default_model("coordinator")
            or requested_model
        )
        spec = _normalize_to_composite(coord_model, source="config")
        return spec, "coordinator", "Нет сообщений -> coordinator"

    # Ищем системный промпт и последнее сообщение пользователя
    system_prompt = ""
    last_user_msg = ""

    for msg in reversed(messages):
        role = msg.get("role")
        content = msg.get("content", "")
        # content может быть массивом (multimodal) — извлекаем текст
        if isinstance(content, list):
            text_parts = []
            for part in content:
                if isinstance(part, dict) and part.get("type") == "text":
                    text_parts.append(part.get("text", ""))
            content = " ".join(text_parts)
        if isinstance(content, str):
            if role == "user" and not last_user_msg:
                last_user_msg = content
            elif role == "system" and not system_prompt:
                system_prompt = content

    mechanism = ""
    last_identified_agent = ""

    def _resolve_or_fallback(agent: str, mech: str) -> tuple | None:
        nonlocal last_identified_agent
        last_identified_agent = agent
        mapping = state.config.get("agent_to_worker_mapping", {})
        model = mapping.get(agent)
        if model and model != "auto":
            role = get_role_for_agent(agent) or ""
            spec = _normalize_to_composite(model, source="config")
            return (spec, role, f"{mech}: {agent}")
        role = get_role_for_agent(agent)
        if role:
            model = state.config.get("role_models", {}).get(
                role
            ) or get_role_default_model(role)
            if model:
                spec = _normalize_to_composite(model, source="config")
                return (spec, role, f"{mech}: {agent} (auto -> {role} default)")
        return None

    # 1.5 Agent tag [AGENT:name] — НАИВЫСШИЙ ПРИОРИТЕТ
    if last_user_msg:
        tag_match = AGENT_TAG_PATTERN.search(last_user_msg)
        if tag_match:
            agent = tag_match.group(1).lower()
            result = _resolve_or_fallback(agent, f"Agent tag: {agent}")
            if result:
                return result

    if not last_user_msg:
        coord_model = (
            state.config.get("role_models", {}).get("coordinator")
            or get_role_default_model("coordinator")
            or requested_model
        )
        spec = _normalize_to_composite(coord_model)
        return spec, "coordinator", "Пустой user prompt -> coordinator"

    # 8. Default — ничего не распознано → Coordinator
    coord_model = (
        state.config.get("role_models", {}).get("coordinator")
        or get_role_default_model("coordinator")
        or state.config.get("default_worker", requested_model)
    )
    spec = _normalize_to_composite(coord_model)
    return spec, "coordinator", "Unknown \u2192 coordinator default"
