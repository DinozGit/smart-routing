from __future__ import annotations

import asyncio
import json
import os

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from app import proxy as proxy_module
from app import runtime
from app.config import BLACKLIST, DEFAULT_MAX_TOKENS, cfg
from app.logging_setup import logger
from app.proxy import _sse_error, sanitize_ascii
from app.routing import resolve_model_spec, smart_route_model
from app.state import _build_fallback_chain, get_provider_client, state
from app.usage import log_usage

router = APIRouter()

@router.post("/v1/chat/completions")
async def proxy(request: Request):
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON body")

    original_model = body.get("model", "")

    if any(b in original_model.lower() for b in BLACKLIST):
        raise HTTPException(status_code=400, detail=f"Устаревшее API: {original_model}")

    # Умная маршрутизация — возвращает составную спецификацию
    spec, role, reason = smart_route_model(original_model, body)
    provider, model_id = resolve_model_spec(spec, source="client")

    # F2: проверка disabled-провайдера
    if not state.is_provider_enabled(provider):
        raise HTTPException(
            status_code=400,
            detail=f"Provider '{provider}' is disabled"
        )

    body["model"] = model_id  # ← БЕЗ префикса "provider::"

    if spec != original_model and "::" not in original_model:
        state.stats["routed_count"] += 1
        logger.info(f"\U0001f504 Маршрутизация: {original_model} -> {spec} ({reason})")
    else:
        state.stats["not_routed_count"] += 1

    # ============================================================
    # \ud83c\udfa1\ufe0f Применение Fine Tuning для роли
    # ============================================================
    if role:
        tuning = state.config.get("role_tuning", {}).get(role, {})

        # 1. Default-параметры: только если Zed/клиент их НЕ указал
        for param in ["temperature", "top_p", "presence_penalty", "frequency_penalty"]:
            if param not in body and tuning.get(param) is not None:
                body[param] = tuning[param]

        # 2. max_tokens на роль (A4): применяется всегда при непустом role
        model_info = state.get_model_info(spec)
        context_limit = model_info.get("context_length") if model_info else None
        cap = int(context_limit * 0.6) if context_limit else None
        configured = tuning.get("max_tokens")
        if configured is not None:
            effective = min(configured, cap) if cap else configured
        else:
            effective = min(cap, DEFAULT_MAX_TOKENS) if cap else DEFAULT_MAX_TOKENS

        client_max = body.get("max_tokens")
        if client_max is not None:
            effective = min(client_max, cap) if cap else client_max
            if cap is not None and client_max > cap:
                logger.info(
                    f"\U0001f6e1\ufe0f max_tokens: {client_max} \u2192 {effective} "
                    f"(role={role}, cap={cap})"
                )
        else:
            logger.debug(
                f"\U0001f6e1\ufe0f max_tokens: {effective} (role={role}, cap={cap})"
            )
        body["max_tokens"] = effective

        # 3. System prompt prefix
        prefix = tuning.get("system_prompt_prefix", "")
        if prefix and isinstance(prefix, str) and prefix.strip():
            messages = body.get("messages", [])
            if messages and messages[0].get("role") == "system":
                messages[0]["content"] = prefix + "\n\n" + messages[0]["content"]
            elif messages:
                messages.insert(0, {"role": "system", "content": prefix})
            body["messages"] = messages

    def _build_provider_headers(prov: str) -> dict:
        """Строит заголовки для запроса к провайдеру."""
        p_cfg = state.providers.get(prov, {})
        hdrs = {"Content-Type": "application/json"}
        key_env = p_cfg.get("api_key_env", "")
        api_key = os.getenv(key_env, "")
        if api_key:
            hdrs["Authorization"] = f"Bearer {sanitize_ascii(api_key)}"
        # extra_headers провайдера
        extra = p_cfg.get("extra_headers", {})
        if extra and isinstance(extra, dict):
            hdrs.update(extra)
        return hdrs

    def _check_provider_key(prov: str) -> str | None:
        """Проверяет наличие API-ключа. Возвращает ошибку или None."""
        p_cfg = state.providers.get(prov, {})
        if not p_cfg.get("requires_api_key", True):
            return None  # Ollama — без ключа
        key_env = p_cfg.get("api_key_env", "")
        api_key = os.getenv(key_env, "")
        if not api_key:
            return f"Missing API key: {key_env}"
        return None

    def _check_provider_url(prov: str) -> str | None:
        """Проверяет наличие base_url у провайдера. Возвращает ошибку или None."""
        url = state.get_provider_url(prov)
        if not url:
            return f"base_url не настроен для провайдера '{prov}'"
        return None


    def _budget_block_reason(prov: str) -> str | None:
        """Проверяет бюджет провайдера. Возвращает причину блокировки или None."""
        budgets = cfg.get("budgets", {})
        if not budgets.get("enabled", False):
            return None
        if budgets.get("action", "warn") != "block":
            return None
        limit = (budgets.get("providers") or {}).get(prov)
        if limit is None:
            return None
        spent = state.stats.get("by_provider", {}).get(prov, {}).get("cost", 0.0)
        if spent >= float(limit):
            return f"Provider '{prov}' budget exceeded"
        return None

    is_stream = body.get("stream", False)

    # A2: единая цепочка для streaming и non-streaming
    chain = _build_fallback_chain(spec, role)

    if is_stream:
        async def stream_generator():
            # sent_any — генератор-уровень: был ли отправлен хоть один чанк.
            # Пока False — разрешён переход к следующей записи цепочки.
            sent_any = False
            for i, chain_spec in enumerate(chain):
                is_last = i == len(chain) - 1
                chain_provider, chain_model_id = resolve_model_spec(
                    chain_spec, source="config"
                )

                # Проверки (как в non-streaming)
                key_error = _check_provider_key(chain_provider)
                if key_error:
                    if is_last:
                        yield _sse_error(
                            key_error, "invalid_request_error", 502
                        )
                        return
                    logger.warning(
                        f"\u26a0\ufe0f Stream fallback skip (no key): {chain_spec}"
                    )
                    continue

                if not state.is_provider_enabled(chain_provider):
                    if is_last:
                        yield _sse_error(
                            f"Provider '{chain_provider}' is disabled",
                            "invalid_request_error",
                            400,
                        )
                        return
                    logger.warning(
                        f"\u26a0\ufe0f Stream fallback skip (provider disabled): {chain_spec}"
                    )
                    continue

                url_error = _check_provider_url(chain_provider)
                if url_error:
                    if is_last:
                        yield _sse_error(
                            url_error, "invalid_request_error", 502
                        )
                        return
                    logger.warning(
                        f"\u26a0\ufe0f Stream fallback skip (no url): {chain_spec}"
                    )
                    continue

                budget_error = _budget_block_reason(chain_provider)
                if budget_error:
                    state.stats["budget_blocks"] = (
                        state.stats.get("budget_blocks", 0) + 1
                    )
                    if is_last:
                        yield _sse_error(
                            budget_error, "payment_required", 402
                        )
                        return
                    logger.warning(
                        f"⚠️ Stream fallback skip (budget): {chain_spec}"
                    )
                    continue

                target_url = state.get_provider_url(chain_provider)
                headers = _build_provider_headers(chain_provider)
                client = get_provider_client(chain_provider)
                body["model"] = chain_model_id

                attempt = 0
                while True:
                    try:
                        async with client.stream(
                            "POST", target_url, json=body, headers=headers
                        ) as resp:
                            if resp.status_code != 200:
                                error_text = await resp.aread()
                                logger.error(
                                    f"Провайдер вернул {resp.status_code}: "
                                    f"{error_text.decode('utf-8', errors='ignore')} \u2192 {target_url}"
                                )
                                # До первого байта можно перейти к следующей записи
                                if not sent_any and not is_last:
                                    logger.info(
                                        f"\u26a0\ufe0f Stream fallback: {chain_spec} "
                                        f"\u2192 {chain[i + 1]} (HTTP {resp.status_code})"
                                    )
                                    break
                                yield _sse_error(
                                    f"Provider error {resp.status_code}",
                                    "provider_error",
                                    resp.status_code,
                                )
                                return

                            usage_found = False
                            async for chunk in resp.aiter_lines():
                                if chunk.startswith("data: "):
                                    try:
                                        data = json.loads(chunk[6:])
                                        if "usage" in data and data["usage"]:
                                            usage = data["usage"]
                                            log_usage(
                                                chain_spec,
                                                usage.get("prompt_tokens", 0),
                                                usage.get("completion_tokens", 0),
                                            )
                                            usage_found = True
                                    except json.JSONDecodeError:
                                        pass

                                if chunk:
                                    sent_any = True
                                    yield chunk + "\n\n"

                            if not usage_found:
                                log_usage(chain_spec, 0, 0)
                            if i > 0:
                                logger.info(
                                    f"\u2705 Stream fallback successful: {chain_spec}"
                                )
                            return
                    except runtime.RETRYABLE_ERRORS as e:
                        attempt += 1
                        if not sent_any and attempt < runtime.RETRY_ATTEMPTS:
                            delay = runtime.RETRY_BACKOFF * (2 ** (attempt - 1))
                            logger.warning(
                                f"\U0001f504 Streaming: \u043f\u043e\u0432\u0442\u043e\u0440 {attempt}/{runtime.RETRY_ATTEMPTS} \u0447\u0435\u0440\u0435\u0437 "
                                f"{delay:.1f}s \u2014 {type(e).__name__}: {e} \u2192 {target_url}"
                            )
                            await asyncio.sleep(delay)
                            continue
                        # Повторы исчерпаны
                        if not sent_any and not is_last:
                            logger.info(
                                f"\u26a0\ufe0f Stream fallback: {chain_spec} "
                                f"\u2192 {chain[i + 1]} ({type(e).__name__})"
                            )
                            break
                        logger.error(
                            f"\u041e\u0448\u0438\u0431\u043a\u0430 streaming ({type(e).__name__}): {e} \u2192 {target_url}"
                        )
                        yield _sse_error(
                            f"{type(e).__name__}: {e}",
                            "provider_error",
                            None,
                        )
                        return
                    except Exception as e:
                        # До первого байта — переходим к следующей записи
                        if not sent_any and not is_last:
                            logger.info(
                                f"\u26a0\ufe0f Stream fallback: {chain_spec} "
                                f"\u2192 {chain[i + 1]} ({type(e).__name__})"
                            )
                            break
                        logger.error(
                            f"\u041e\u0448\u0438\u0431\u043a\u0430 streaming ({type(e).__name__}): {e} \u2192 {target_url}"
                        )
                        yield _sse_error(
                            f"{type(e).__name__}: {e}",
                            "provider_error",
                            None,
                        )
                        return

        return StreamingResponse(stream_generator(), media_type="text/event-stream")
    else:
        # Non-streaming with fallback chain (per-provider); chain построен выше (A2)
        last_error: Exception | None = None
        for i, chain_spec in enumerate(chain):
            is_last = i == len(chain) - 1
            chain_provider, chain_model_id = resolve_model_spec(chain_spec, source="config")

            key_error = _check_provider_key(chain_provider)
            if key_error:
                if is_last:
                    raise HTTPException(status_code=502, detail=key_error)
                logger.warning(f"\u26a0\ufe0f Fallback skip (no key): {chain_spec}")
                continue

            # F2: пропускаем выключенного провайдера в fallback
            if not state.is_provider_enabled(chain_provider):
                if is_last:
                    raise HTTPException(
                        status_code=502,
                        detail=f"Provider '{chain_provider}' is disabled"
                    )
                logger.warning(
                    f"\u26a0\ufe0f Fallback skip (provider disabled): {chain_spec}"
                )
                continue

            url_error = _check_provider_url(chain_provider)
            if url_error:
                if is_last:
                    raise HTTPException(status_code=502, detail=url_error)
                logger.warning(f"⚠️ Fallback skip (no url): {chain_spec}")
                continue

            budget_error = _budget_block_reason(chain_provider)
            if budget_error:
                state.stats["budget_blocks"] = (
                    state.stats.get("budget_blocks", 0) + 1
                )
                if is_last:
                    raise HTTPException(status_code=402, detail=budget_error)
                logger.warning(f"⚠️ Fallback skip (budget): {chain_spec}")
                continue

            target_url = state.get_provider_url(chain_provider)
            headers = _build_provider_headers(chain_provider)
            client = get_provider_client(chain_provider)

            try:
                body["model"] = chain_model_id
                resp = await proxy_module.post_with_retry(
                    client, target_url, body, headers, label=f"(model={chain_spec})"
                )
                resp.raise_for_status()
                result = resp.json()

                usage = result.get("usage", {})
                log_usage(
                    chain_spec,
                    usage.get("prompt_tokens", 0),
                    usage.get("completion_tokens", 0),
                )
                if i > 0:
                    logger.info(f"\u2705 Fallback successful: {chain_spec}")
                return JSONResponse(result)
            except httpx.HTTPStatusError as e:
                last_error = e
                if e.response.status_code < 500:
                    logger.error(f"HTTP {e.response.status_code}: {e}")
                    raise HTTPException(
                        status_code=e.response.status_code,
                        detail=f"Provider error: {e.response.status_code}",
                    )
                if not is_last:
                    state.stats["fallback_count"] = (
                        state.stats.get("fallback_count", 0) + 1
                    )
                    logger.warning(
                        f"\u26a0\ufe0f Fallback: {chain_spec} \u2192 {chain[i + 1]} "
                        f"(HTTP {e.response.status_code})"
                    )
                else:
                    logger.error(
                        f"\u274c All models failed. Last: {chain_spec} "
                        f"({e.response.status_code})"
                    )
            except httpx.TimeoutException as e:
                last_error = e
                if not is_last:
                    state.stats["fallback_count"] = (
                        state.stats.get("fallback_count", 0) + 1
                    )
                    logger.warning(
                        f"\u26a0\ufe0f Fallback (timeout): {chain_spec} \u2192 {chain[i + 1]}"
                    )
                else:
                    logger.error(f"\u274c Timeout on last model: {chain_spec}")
            except httpx.HTTPError as e:
                last_error = e
                if not is_last:
                    state.stats["fallback_count"] = (
                        state.stats.get("fallback_count", 0) + 1
                    )
                    logger.warning(
                        f"\u26a0\ufe0f Fallback (HTTP error): {chain_spec} \u2192 {chain[i + 1]}"
                    )
                else:
                    logger.error(f"\u274c HTTP error on last model: {chain_spec}: {e}")

        # All models in chain failed
        if isinstance(last_error, httpx.TimeoutException):
            raise HTTPException(
                status_code=504, detail="Gateway Timeout (all models failed)"
            )
        raise HTTPException(status_code=502, detail="Bad Gateway (all models failed)")
