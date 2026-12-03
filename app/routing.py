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


def _split_provider_path(spec: str) -> tuple[str, str] | None:
    """
    Разбирает path-форму id из gateway-каталога: "provider/vendor/model".

    Path-форма считается явным провайдером, если первый сегмент — известный
    провайдер **и** остаток есть в каталоге этого провайдера. Если каталог
    провайдера пуст (холодный старт) — считаем явным (проверить нельзя).
    Пример: "routerai/anthropic/claude-opus-4.1" →
    ("routerai", "anthropic/claude-opus-4.1").
    """
    if "/" not in spec:
        return None
    provider, rest = spec.split("/", 1)
    if provider not in state.providers:
        return None
    catalog = state.models_by_provider.get(provider) or []
    if catalog and rest not in catalog:
        return None
    return provider, rest


def _pick_provider_for_bare_id(model_id: str) -> str:
    """
    Детерминированно выбирает провайдера для bare id, найденного в каталоге.

    Кандидаты — только enabled-провайдеры, у которых модель есть.
    Приоритет: default_provider → единственный кандидат → первый enabled
    в порядке state.providers. Нет кандидатов → default_provider.
    """
    candidates = [
        prov
        for prov, ids in state.models_by_provider.items()
        if model_id in ids and state.is_provider_enabled(prov)
    ]
    if not candidates:
        return state.default_provider
    if state.default_provider in candidates:
        return state.default_provider
    if len(candidates) == 1:
        return candidates[0]
    for prov in state.providers:
        if prov in candidates:
            return prov
    return state.default_provider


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
    - "provider/vendor/model" — path-форма gateway-каталога
    - "model_id" — голый ID, ищется в каталоге

    source — контекст вызова:
    - "client": голый ID, найденный в каталоге, резолвится детерминированно
      (default → единственный провайдер → default с warning); не найденный —
      не пересекает провайдеров без allow_cross_provider_bare_id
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
            f"\U0001f4cd Модель '{model_id}' \u2192 провайдер '{prov}' (источник: явный)"
        )
        return prov, model_id

    # D4: path-форма gateway-каталога — "provider/vendor/model"
    path_form = _split_provider_path(spec)
    if path_form:
        prov, model_id = path_form
        logger.info(
            f"\U0001f4cd Модель '{model_id}' \u2192 провайдер '{prov}' (источник: явный)"
        )
        return prov, model_id

    # Голый model_id — поиск в каталоге
    if not state.models_by_provider:
        # Каталог ещё не загружен
        return state.default_provider, spec

    # D4: голый id, найденный в каталоге, — уважаем выбор клиента.
    if _model_in_catalog(spec):
        prov = _pick_provider_for_bare_id(spec)
        logger.info(
            f"\U0001f4cd Модель '{spec}' \u2192 провайдер '{prov}' (источник: каталог)"
        )
        return prov, spec

    # Не найден — прежняя логика (allow_cross_provider_bare_id).
    if source == "client" and not state.config.get(
        "allow_cross_provider_bare_id", False
    ):
        logger.warning(
            f"\u26a0\ufe0f Модель '{spec}' не найдена в каталоге, "
            f"используется default '{state.default_provider}'"
        )
        return state.default_provider, spec

    # allow_cross_provider_bare_id == true или source == "config": поиск по всем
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

    Приоритет D4: явный выбор провайдера → [AGENT:tag] → каталог → flash/qwen → coordinator.
    """
    # 0. Явная составная спецификация от клиента ("provider::model") — точное указание.
    #    Уважаем её: модель и провайдер как есть, ролевые настройки не применяются.
    if "::" in requested_model:
        prov = requested_model.split("::", 1)[0]
        if prov in state.providers:
            return requested_model, "", "Явная спецификация провайдера"

    # 0.5. Явная path-форма gateway-каталога ("provider/vendor/model").
    path_form = _split_provider_path(requested_model)
    if path_form:
        prov, model_id = path_form
        return f"{prov}::{model_id}", "", "Явная спецификация провайдера"

    messages = body.get("messages", [])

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

    # 1. Agent tag [AGENT:name] — приоритетнее каталога
    if last_user_msg:
        tag_match = AGENT_TAG_PATTERN.search(last_user_msg)
        if tag_match:
            agent = tag_match.group(1).lower()
            result = _resolve_or_fallback(agent, f"Agent tag: {agent}")
            if result:
                return result

    # 2. Голый id, найденный в каталоге — уважаем выбор клиента (role="").
    if requested_model and _model_in_catalog(requested_model):
        spec = _normalize_to_composite(requested_model, source="client")
        logger.info(f"\U0001f3af Выбор клиента: {requested_model}")
        return spec, "", "Выбор клиента"

    # 3. Явная модель — если уже содержит flash или qwen, резолвим в составной вид
    if any(m in requested_model.lower() for m in ["flash", "qwen"]):
        spec = _normalize_to_composite(requested_model, source="client")
        return spec, "", "Без изменений (уже дешевая)"

    if not messages:
        coord_model = (
            state.config.get("role_models", {}).get("coordinator")
            or get_role_default_model("coordinator")
            or requested_model
        )
        spec = _normalize_to_composite(coord_model, source="config")
        return spec, "coordinator", "Нет сообщений -> coordinator"

    if not last_user_msg:
        coord_model = (
            state.config.get("role_models", {}).get("coordinator")
            or get_role_default_model("coordinator")
            or requested_model
        )
        spec = _normalize_to_composite(coord_model)
        return spec, "coordinator", "Пустой user prompt -> coordinator"

    # 4. Default — ничего не распознано → Coordinator
    coord_model = (
        state.config.get("role_models", {}).get("coordinator")
        or get_role_default_model("coordinator")
        or state.config.get("default_worker", requested_model)
    )
    spec = _normalize_to_composite(coord_model)
    return spec, "coordinator", "Unknown \u2192 coordinator default"
