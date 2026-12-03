"""
Phase 11 — B12: роутинг `POST /v1/chat/completions` (спринт 9, §4.3).

Проверяем приоритеты `smart_route_model` / `resolve_model_spec`:

1. `provider::model_id` — явный провайдер (старый формат);
2. `provider/vendor/model` — явный провайдер (только если остаток есть
   в каталоге провайдера);
3. `[AGENT:name]` — приоритетнее каталога;
4. bare id, найденный в каталоге, — уважаем выбор клиента;
5. неизвестный bare id → coordinator.

Запрос к провайдеру замокан (`mock_provider_post`), сеть не используется.
"""

import router


CHAT_PATH = "/v1/chat/completions"


def _body(model: str, text: str = "hello") -> dict:
    return {"model": model, "messages": [{"role": "user", "content": text}]}


async def _post(client, mock, body: dict) -> tuple[str, dict]:
    resp = await client.post(CHAT_PATH, json=body)
    assert resp.status_code == 200, resp.text
    assert mock.called, "провайдер не вызывался"
    url = mock.call_args[0][0]
    sent_body = mock.call_args[1]["json"]
    return url, sent_body


async def test_explicit_provider_path_form(
    client, set_catalog, model_info, mock_provider_post, provider_urls
):
    set_catalog({"beta::vendor/pathmodel": model_info("vendor/pathmodel")})

    url, sent = await _post(
        client, mock_provider_post, _body("beta/vendor/pathmodel")
    )

    assert url == provider_urls["beta"]
    assert sent["model"] == "vendor/pathmodel"


async def test_bare_id_found_in_catalog_is_respected(
    client, set_catalog, model_info, mock_provider_post, provider_urls
):
    set_catalog(
        {"alpha::vendor/client-choice": model_info("vendor/client-choice")}
    )
    coordinator = router.state.config["role_models"]["coordinator"]

    url, sent = await _post(
        client, mock_provider_post, _body("vendor/client-choice")
    )

    assert sent["model"] == "vendor/client-choice"
    assert sent["model"] != coordinator
    assert url == provider_urls["alpha"]


async def test_agent_tag_has_priority_over_catalog(
    client, set_catalog, model_info, mock_provider_post, provider_urls
):
    set_catalog(
        {"alpha::vendor/client-choice": model_info("vendor/client-choice")}
    )
    worker = router.state.config["role_models"]["worker_default"]

    url, sent = await _post(
        client,
        mock_provider_post,
        _body("vendor/client-choice", text="[AGENT:api] hello"),
    )

    assert sent["model"] == worker
    assert sent["model"] != "vendor/client-choice"
    assert url == provider_urls["alpha"]


async def test_unknown_bare_id_falls_back_to_coordinator(
    client, set_catalog, model_info, mock_provider_post, provider_urls
):
    set_catalog({"alpha::vendor/known": model_info("vendor/known")})
    coordinator = router.state.config["role_models"]["coordinator"]

    url, sent = await _post(
        client, mock_provider_post, _body("totally-unknown-model-xyz")
    )

    assert sent["model"] == coordinator
    assert url == provider_urls["alpha"]


async def test_legacy_composite_id_still_works(
    client, set_catalog, model_info, mock_provider_post, provider_urls
):
    set_catalog({"alpha::vendor/legacy": model_info("vendor/legacy")})

    url, sent = await _post(
        client, mock_provider_post, _body("alpha::vendor/legacy")
    )

    assert url == provider_urls["alpha"]
    assert sent["model"] == "vendor/legacy"


# ---------------------------------------------------------------------------
# Регресс-тесты §4.3: path-форма сверяется с каталогом, а bare id выбирает
# только enabled-кандидатов (default → единственный → первый enabled).
# ---------------------------------------------------------------------------


async def test_path_form_not_in_catalog_should_not_override_agent_tag(
    client, set_catalog, model_info, mock_provider_post
):
    set_catalog({"alpha::vendor/known": model_info("vendor/known")})
    worker = router.state.config["role_models"]["worker_default"]

    resp = await client.post(
        CHAT_PATH,
        json=_body("alpha/vendor/not-in-catalog", text="[AGENT:api] hello"),
    )

    assert resp.status_code == 200
    sent = mock_provider_post.call_args[1]["json"]
    # Контракт: остатка нет в каталоге → шаг 2 не срабатывает → тег агента.
    assert sent["model"] == worker


async def test_bare_id_multiple_providers_picks_first_enabled(
    client, set_catalog, model_info, mock_provider_post, provider_urls
):
    # default alpha модель НЕ содержит; beta — enabled; gamma — disabled.
    set_catalog(
        {
            "beta::vendor/multi": model_info("vendor/multi"),
            "gamma::vendor/multi": model_info("vendor/multi"),
        }
    )

    resp = await client.post(CHAT_PATH, json=_body("vendor/multi"))

    assert resp.status_code == 200
    url = mock_provider_post.call_args[0][0]
    assert url == provider_urls["beta"]
