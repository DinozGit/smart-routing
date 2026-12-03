"""
Phase 11 — B12: `GET /v1/models` (спринт 9, §4.1).

Проверяем контракт OpenRouter-совместимого каталога: форму ответа, поля
entry, формат `id`, `display_name`, цены за токен/за 1M, `created`,
сортировку, дедупликацию, мультипровайдерность и `require_tools`.

Каталог собирается из `state.available_models` (+ `cfg["models"]` для
операторских override'ов); реальный `data/models_cache.json` не используется.
"""

from datetime import datetime, timezone

import pytest

import router


ENTRY_FIELDS = {
    "id",
    "object",
    "type",
    "canonical_slug",
    "name",
    "display_name",
    "created",
    "created_at",
    "description",
    "context_length",
    "architecture",
    "pricing",
    "pricing_1m",
    "top_provider",
    "supported_parameters",
    "capabilities",
    "owned_by",
    "provider",
}


async def _catalog(client) -> dict:
    resp = await client.get("/v1/models")
    assert resp.status_code == 200, resp.text
    return resp.json()


def _ids(payload: dict) -> list[str]:
    return [entry["id"] for entry in payload["data"]]


# ============================================================
# A1. Форма ответа
# ============================================================


async def test_list_response_shape(client, set_catalog, model_info):
    set_catalog({"alpha::vendor/model": model_info("vendor/model")})

    payload = await _catalog(client)

    assert payload["object"] == "list"
    assert payload["total_count"] == len(payload["data"])
    assert payload["links"] == {"next": None}
    assert payload["total_count"] == 1
    assert payload["data"][0]["object"] == "model"


# ============================================================
# A2. Все поля контракта
# ============================================================


async def test_entry_has_all_contract_fields(client, set_catalog, model_info):
    info = model_info(
        "vendor/vision",
        name="Vision Pro",
        description="Multimodal model",
        context_length=1048576,
        input_modalities=["text", "image"],
        output_modalities=["text"],
        supported_parameters=["tools", "tool_choice", "reasoning"],
        input_price_1m=0.14,
        output_price_1m=0.55,
        currency="RUB",
    )
    set_catalog({"alpha::vendor/vision": info})

    entry = (await _catalog(client))["data"][0]

    assert ENTRY_FIELDS <= set(entry)
    assert entry["object"] == "model"
    assert entry["type"] == "model"
    assert entry["canonical_slug"] == entry["id"]
    assert entry["name"] == "Vision Pro"
    assert entry["description"] == "Multimodal model"
    assert entry["context_length"] == 1048576
    assert entry["owned_by"] == "alpha"
    assert entry["provider"] == "alpha"

    assert set(entry["architecture"]) == {
        "modality",
        "input_modalities",
        "output_modalities",
        "tokenizer",
        "instruct_type",
    }
    assert entry["architecture"]["modality"] == "text+image->text"
    assert entry["architecture"]["input_modalities"] == ["text", "image"]
    assert entry["architecture"]["output_modalities"] == ["text"]
    assert entry["architecture"]["tokenizer"] == "Other"
    assert entry["architecture"]["instruct_type"] is None

    assert set(entry["pricing"]) == {"prompt", "completion", "currency"}
    assert set(entry["pricing_1m"]) == {"input", "output", "currency"}
    assert set(entry["top_provider"]) == {
        "context_length",
        "max_completion_tokens",
        "is_moderated",
    }
    assert entry["top_provider"]["context_length"] == 1048576
    assert entry["top_provider"]["max_completion_tokens"] is None
    assert entry["top_provider"]["is_moderated"] is False

    assert entry["supported_parameters"] == [
        "tools",
        "tool_choice",
        "reasoning",
    ]
    assert set(entry["capabilities"]) == {"tools", "images", "reasoning"}
    assert entry["capabilities"] == {
        "tools": True,
        "images": True,
        "reasoning": True,
    }


# ============================================================
# A3. Формат id: provider/model_id, без ::
# ============================================================


async def test_id_is_provider_slash_model_id(client, set_catalog, model_info):
    set_catalog(
        {
            "alpha::vendor/deepseek-v4": model_info("vendor/deepseek-v4"),
            "alpha::llama3.2": model_info("llama3.2"),
        }
    )

    payload = await _catalog(client)
    entries = {entry["id"]: entry for entry in payload["data"]}

    assert set(entries) == {"alpha/vendor/deepseek-v4", "alpha/llama3.2"}
    for entry in entries.values():
        assert "::" not in entry["id"]
        assert entry["id"].startswith(f"{entry['provider']}/")

    # model_id с "/" → три сегмента; без "/" → два.
    assert entries["alpha/vendor/deepseek-v4"]["id"].split("/") == [
        "alpha",
        "vendor",
        "deepseek-v4",
    ]
    assert entries["alpha/llama3.2"]["id"].split("/") == ["alpha", "llama3.2"]


# ============================================================
# A4. display_name = "{provider display_name} · {name}"
# ============================================================


async def test_display_name_contains_provider(client, set_catalog, model_info):
    set_catalog(
        {
            "alpha::vendor/deepseek": model_info(
                "vendor/deepseek", name="DeepSeek: V4.1 Flash"
            ),
            "beta::vendor/deepseek": model_info(
                "vendor/deepseek", name="DeepSeek: V4.1 Flash"
            ),
        }
    )

    payload = await _catalog(client)
    by_provider = {entry["provider"]: entry for entry in payload["data"]}

    assert by_provider["alpha"]["display_name"] == (
        "Alpha AI · DeepSeek: V4.1 Flash"
    )
    assert by_provider["beta"]["display_name"] == (
        "Beta Labs · DeepSeek: V4.1 Flash"
    )


# ============================================================
# A5. pricing (за токен, строкой) и pricing_1m (числа)
# ============================================================


async def test_pricing_per_token_and_per_million(client, set_catalog, model_info):
    set_catalog(
        {
            "alpha::vendor/price": model_info(
                "vendor/price",
                input_price_1m=0.14,
                output_price_1m=0.55,
                currency="RUB",
            )
        }
    )

    entry = (await _catalog(client))["data"][0]

    assert isinstance(entry["pricing"]["prompt"], str)
    assert isinstance(entry["pricing"]["completion"], str)
    assert float(entry["pricing"]["prompt"]) == pytest.approx(0.14 / 1_000_000)
    assert float(entry["pricing"]["completion"]) == pytest.approx(0.55 / 1_000_000)
    assert entry["pricing"]["prompt"] == "0.00000014"
    assert entry["pricing"]["completion"] == "0.00000055"

    assert isinstance(entry["pricing_1m"]["input"], (int, float))
    assert isinstance(entry["pricing_1m"]["output"], (int, float))
    assert entry["pricing_1m"]["input"] == pytest.approx(0.14)
    assert entry["pricing_1m"]["output"] == pytest.approx(0.55)

    assert entry["pricing"]["currency"] == "RUB"
    assert entry["pricing_1m"]["currency"] == "RUB"


# ============================================================
# A6. created / created_at
# ============================================================


async def test_created_from_provider_entry(client, set_catalog, model_info):
    set_catalog(
        {
            "alpha::vendor/stamped": model_info(
                "vendor/stamped", created=1767225600
            )
        }
    )

    entry = (await _catalog(client))["data"][0]

    assert isinstance(entry["created"], int)
    assert entry["created"] >= 0
    assert entry["created"] == 1767225600
    assert entry["created_at"] == "2026-01-01T00:00:00Z"


async def test_created_falls_back_to_provider_last_sync(
    client, set_catalog, model_info
):
    set_catalog(
        {"alpha::vendor/no-created": model_info("vendor/no-created", created=0)}
    )
    router.state.provider_last_sync = {"alpha": 1700000000}

    entry = (await _catalog(client))["data"][0]

    expected_iso = datetime.fromtimestamp(
        1700000000, tz=timezone.utc
    ).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert entry["created"] == 1700000000
    assert entry["created_at"] == expected_iso


async def test_created_zero_and_null_created_at_without_sync(
    client, set_catalog, model_info
):
    set_catalog(
        {"alpha::vendor/no-date": model_info("vendor/no-date", created=0)}
    )

    entry = (await _catalog(client))["data"][0]

    assert entry["created"] == 0
    assert entry["created_at"] is None


# ============================================================
# A7. Сортировка по display_name
# ============================================================


async def test_entries_sorted_by_display_name(client, set_catalog, model_info):
    set_catalog(
        {
            "alpha::vendor/zeta": model_info("vendor/zeta", name="Zeta"),
            "alpha::vendor/alpha": model_info("vendor/alpha", name="Alpha"),
            "alpha::vendor/mu": model_info("vendor/mu", name="Mu"),
        }
    )

    payload = await _catalog(client)
    display_names = [entry["display_name"] for entry in payload["data"]]

    assert display_names == sorted(display_names)
    assert display_names == [
        "Alpha AI · Alpha",
        "Alpha AI · Mu",
        "Alpha AI · Zeta",
    ]


# ============================================================
# A8. Дубли по provider::model схлопываются
# ============================================================


async def test_duplicate_cache_keys_collapse(client, model_info):
    info = model_info("vendor/dup")
    info["provider"] = "alpha"
    router.state.available_models = {
        "alpha::vendor/dup": dict(info),
        "vendor/dup": dict(info),
    }
    router.state.models_by_provider = {"alpha": ["vendor/dup"]}
    router.state.provider_last_sync = {}

    payload = await _catalog(client)

    assert payload["total_count"] == 1
    assert _ids(payload) == ["alpha/vendor/dup"]


async def test_config_and_cache_duplicate_collapse(client, set_catalog, model_info):
    set_catalog({"alpha::vendor/dup2": model_info("vendor/dup2")})
    router.cfg["models"] = {
        "alpha::vendor/dup2": {
            "name": "Dup Two",
            "input_price": 1.0,
            "output_price": 2.0,
            "currency": "RUB",
        }
    }

    payload = await _catalog(client)

    assert payload["total_count"] == 1
    assert _ids(payload) == ["alpha/vendor/dup2"]


# ============================================================
# A9. Один bare id у двух провайдеров → две записи
# ============================================================


async def test_same_bare_id_two_providers_two_entries(
    client, set_catalog, model_info
):
    set_catalog(
        {
            "alpha::vendor/shared": model_info("vendor/shared"),
            "beta::vendor/shared": model_info("vendor/shared"),
        }
    )

    payload = await _catalog(client)

    assert payload["total_count"] == 2
    assert set(_ids(payload)) == {
        "alpha/vendor/shared",
        "beta/vendor/shared",
    }


# ============================================================
# A10. Провайдер с enabled: false не попадает
# ============================================================


async def test_disabled_provider_excluded(client, set_catalog, model_info):
    set_catalog(
        {
            "alpha::vendor/on": model_info("vendor/on"),
            "gamma::vendor/off": model_info("vendor/off"),
        }
    )

    payload = await _catalog(client)

    assert all(entry["provider"] != "gamma" for entry in payload["data"])
    assert _ids(payload) == ["alpha/vendor/on"]


# ============================================================
# B. require_tools
# ============================================================


async def test_require_tools_excludes_model_without_tools(
    client, set_catalog, model_info
):
    set_catalog(
        {
            "alpha::vendor/with-tools": model_info("vendor/with-tools"),
            "alpha::vendor/no-tools": model_info(
                "vendor/no-tools", supported_parameters=["temperature"]
            ),
        }
    )

    payload = await _catalog(client)

    ids = set(_ids(payload))
    assert "alpha/vendor/no-tools" not in ids
    assert "alpha/vendor/with-tools" in ids


async def test_require_tools_includes_model_with_tools(
    client, set_catalog, model_info
):
    set_catalog(
        {
            "alpha::vendor/tools": model_info(
                "vendor/tools", supported_parameters=["tools"]
            )
        }
    )

    assert _ids(await _catalog(client)) == ["alpha/vendor/tools"]


async def test_require_tools_includes_empty_supported_parameters(
    client, set_catalog, model_info
):
    set_catalog(
        {
            "alpha::vendor/empty": model_info(
                "vendor/empty", supported_parameters=[]
            )
        }
    )

    assert _ids(await _catalog(client)) == ["alpha/vendor/empty"]


async def test_require_tools_includes_missing_supported_parameters(
    client, set_catalog, model_info
):
    info = model_info("vendor/missing")
    info.pop("supported_parameters")
    set_catalog({"alpha::vendor/missing": info})

    assert _ids(await _catalog(client)) == ["alpha/vendor/missing"]


async def test_config_model_included_always(client, set_catalog, model_info):
    # В кэше у модели нет tools → она отфильтровалась бы, но config.yaml —
    # операторский override, включаем всегда (и обогащаем из кэша).
    set_catalog(
        {
            "alpha::vendor/op-model": model_info(
                "vendor/op-model", supported_parameters=["temperature"]
            )
        }
    )
    router.cfg["models"] = {
        "alpha::vendor/op-model": {
            "name": "Op Model",
            "input_price": 1.0,
            "output_price": 2.0,
            "currency": "RUB",
        }
    }

    payload = await _catalog(client)

    assert _ids(payload) == ["alpha/vendor/op-model"]
    assert payload["data"][0]["capabilities"]["tools"] is False


async def test_config_model_included_without_cache(
    client, model_info
):
    router.state.available_models = {}
    router.state.models_by_provider = {}
    router.state.provider_last_sync = {}
    router.cfg["models"] = {
        "alpha::vendor/op-only": {
            "name": "Op Only",
            "input_price": 3.0,
            "output_price": 4.0,
            "currency": "RUB",
        }
    }

    payload = await _catalog(client)

    assert _ids(payload) == ["alpha/vendor/op-only"]
    entry = payload["data"][0]
    assert entry["name"] == "Op Only"
    assert entry["pricing_1m"]["input"] == pytest.approx(3.0)
    assert entry["pricing_1m"]["output"] == pytest.approx(4.0)
    assert entry["created"] == 0
    assert entry["created_at"] is None


async def test_require_tools_false_includes_all(client, set_catalog, model_info):
    router.cfg["claude_gateway"] = {"require_tools": False}
    set_catalog(
        {
            "alpha::vendor/no-tools": model_info(
                "vendor/no-tools", supported_parameters=["temperature"]
            ),
            "alpha::vendor/tools": model_info(
                "vendor/tools", supported_parameters=["tools"]
            ),
        }
    )

    payload = await _catalog(client)

    assert set(_ids(payload)) == {
        "alpha/vendor/no-tools",
        "alpha/vendor/tools",
    }
