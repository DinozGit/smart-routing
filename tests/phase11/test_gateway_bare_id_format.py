"""
Phase 11 — B12: `claude_gateway.id_format: "bare"` (спринт 9).

В режиме `bare` id в каталоге:

- для `model_id` с `/` — сам `model_id` (`vendor/model`, 2 сегмента, без
  префикса провайдера);
- для `model_id` без `/` (например, ollama `qwen3.8-cyber:latest`) —
  `provider/model_id` (префикс сохраняется, чтобы id оставался валидным).

Одинаковые bare id у разных провайдеров схлопываются в одну запись с
приоритетом `state.default_provider`; `total_count` считает дедуп.

`GET /v1/models/{id}` находит запись в любой форме (`bare`, `provider::model`,
`provider/model`), а роутинг bare id по-прежнему уважает выбор клиента.
"""

import router


CHAT_PATH = "/v1/chat/completions"


async def _catalog(client) -> dict:
    resp = await client.get("/v1/models")
    assert resp.status_code == 200, resp.text
    return resp.json()


# ============================================================
# Формат id
# ============================================================


async def test_bare_id_without_provider_prefix(
    client, bare_id_format, set_catalog, model_info
):
    set_catalog({"alpha::vendor/model": model_info("vendor/model")})

    payload = await _catalog(client)

    assert payload["total_count"] == 1
    entry = payload["data"][0]
    assert entry["id"] == "vendor/model"
    assert entry["canonical_slug"] == "vendor/model"
    assert entry["provider"] == "alpha"
    assert "::" not in entry["id"]
    assert not entry["id"].startswith("alpha/")
    assert entry["id"].split("/") == ["vendor", "model"]


async def test_model_id_without_slash_keeps_provider_prefix(
    client, bare_id_format, set_catalog, model_info
):
    set_catalog(
        {
            "alpha::llama3.2": model_info("llama3.2"),
            "alpha::qwen3.8-cyber:latest": model_info("qwen3.8-cyber:latest"),
        }
    )

    payload = await _catalog(client)
    ids = {entry["id"] for entry in payload["data"]}

    assert ids == {"alpha/llama3.2", "alpha/qwen3.8-cyber:latest"}
    for entry in payload["data"]:
        assert entry["id"].startswith(f"{entry['provider']}/")
        # Ровно один "/" — id остаётся 2-сегментным (provider/model_id).
        assert entry["id"].count("/") == 1


# ============================================================
# Дедупликация между провайдерами
# ============================================================


async def test_duplicate_bare_ids_collapse_with_default_priority(
    client, bare_id_format, set_catalog, model_info
):
    # default — beta; alpha вставляется первой, чтобы проверить приоритет,
    # а не порядок вставки.
    router.state.default_provider = "beta"
    set_catalog(
        {
            "alpha::vendor/shared": model_info("vendor/shared"),
            "beta::vendor/shared": model_info("vendor/shared"),
        }
    )

    payload = await _catalog(client)

    assert payload["total_count"] == 1
    assert len(payload["data"]) == 1
    entry = payload["data"][0]
    assert entry["id"] == "vendor/shared"
    assert entry["provider"] == "beta"


async def test_total_count_accounts_for_dedup(
    client, bare_id_format, set_catalog, model_info
):
    set_catalog(
        {
            "alpha::vendor/a": model_info("vendor/a"),
            "beta::vendor/a": model_info("vendor/a"),
            "beta::vendor/b": model_info("vendor/b"),
        }
    )

    payload = await _catalog(client)

    assert payload["total_count"] == len(payload["data"]) == 2
    assert {entry["id"] for entry in payload["data"]} == {
        "vendor/a",
        "vendor/b",
    }
    # default alpha у дубля vendor/a.
    by_id = {entry["id"]: entry for entry in payload["data"]}
    assert by_id["vendor/a"]["provider"] == "alpha"


# ============================================================
# Lookup: bare, provider::model, provider/model — одна запись
# ============================================================


async def test_lookup_all_forms_find_same_bare_entry(
    client, bare_id_format, set_catalog, model_info
):
    set_catalog({"alpha::vendor/model": model_info("vendor/model")})

    bare = await client.get("/v1/models/vendor/model")
    composite = await client.get("/v1/models/alpha::vendor/model")
    path = await client.get("/v1/models/alpha/vendor/model")

    for resp in (bare, composite, path):
        assert resp.status_code == 200, resp.text
        entry = resp.json()
        assert entry["id"] == "vendor/model"
        assert entry["provider"] == "alpha"


async def test_lookup_bare_id_without_slash(
    client, bare_id_format, set_catalog, model_info
):
    set_catalog(
        {"alpha::qwen3.8-cyber:latest": model_info("qwen3.8-cyber:latest")}
    )

    resp = await client.get("/v1/models/qwen3.8-cyber:latest")

    assert resp.status_code == 200, resp.text
    entry = resp.json()
    assert entry["id"] == "alpha/qwen3.8-cyber:latest"
    assert entry["provider"] == "alpha"


async def test_lookup_bare_id_colliding_with_provider_name(
    client, bare_id_format, set_catalog, model_info
):
    # Регресс: bare id "alpha/foo" у провайдера "beta", хотя "alpha" — имя
    # известного провайдера. Точное совпадение id должно выигрывать у
    # provider-hint, иначе карточка по своему же id отдаёт 404.
    set_catalog({"beta::alpha/foo": model_info("alpha/foo")})

    resp = await client.get("/v1/models/alpha/foo")

    assert resp.status_code == 200, resp.text
    entry = resp.json()
    assert entry["id"] == "alpha/foo"
    assert entry["provider"] == "beta"


# ============================================================
# Роутинг bare id
# ============================================================


async def test_routing_bare_id_respects_client_choice(
    client, bare_id_format, set_catalog, model_info, mock_provider_post, provider_urls
):
    set_catalog({"alpha::vendor/model": model_info("vendor/model")})

    resp = await client.post(
        CHAT_PATH,
        json={
            "model": "vendor/model",
            "messages": [{"role": "user", "content": "hello"}],
        },
    )

    assert resp.status_code == 200, resp.text
    assert mock_provider_post.called
    url = mock_provider_post.call_args[0][0]
    sent = mock_provider_post.call_args[1]["json"]
    assert url == provider_urls["alpha"]
    assert sent["model"] == "vendor/model"
