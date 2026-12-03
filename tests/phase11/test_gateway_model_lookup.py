"""
Phase 11 — B12: `GET /v1/models/{model_id:path}` (спринт 9, §4.2).

Карточка модели принимает три формы id:
`provider/vendor/model`, `provider::vendor/model` и bare `vendor/model`
(с предпочтением `state.default_provider` при нескольких провайдерах).
Неизвестный id → 404 в OpenAI-формате.
"""


async def _get(client, model_id: str):
    return await client.get(f"/v1/models/{model_id}")


async def test_lookup_provider_path_form(client, set_catalog, model_info):
    set_catalog({"alpha::vendor/model": model_info("vendor/model")})

    resp = await _get(client, "alpha/vendor/model")

    assert resp.status_code == 200, resp.text
    entry = resp.json()
    assert entry["id"] == "alpha/vendor/model"
    assert entry["provider"] == "alpha"


async def test_lookup_composite_form(client, set_catalog, model_info):
    set_catalog({"alpha::vendor/model": model_info("vendor/model")})

    resp = await _get(client, "alpha::vendor/model")

    assert resp.status_code == 200, resp.text
    assert resp.json()["id"] == "alpha/vendor/model"


async def test_lookup_bare_id_prefers_default_provider(
    client, set_catalog, model_info
):
    set_catalog(
        {
            "alpha::vendor/shared": model_info("vendor/shared"),
            "beta::vendor/shared": model_info("vendor/shared"),
        }
    )

    resp = await _get(client, "vendor/shared")

    assert resp.status_code == 200, resp.text
    entry = resp.json()
    assert entry["provider"] == "alpha"
    assert entry["id"] == "alpha/vendor/shared"


async def test_lookup_bare_id_unique_provider(client, set_catalog, model_info):
    set_catalog({"beta::vendor/beta-only": model_info("vendor/beta-only")})

    resp = await _get(client, "vendor/beta-only")

    assert resp.status_code == 200, resp.text
    entry = resp.json()
    assert entry["provider"] == "beta"
    assert entry["id"] == "beta/vendor/beta-only"


async def test_lookup_unknown_model_returns_404(client, set_catalog, model_info):
    set_catalog({"alpha::vendor/model": model_info("vendor/model")})

    resp = await _get(client, "vendor/does-not-exist")

    assert resp.status_code == 404
    assert resp.json() == {
        "error": {
            "message": "Model not found",
            "type": "invalid_request_error",
            "code": "model_not_found",
        }
    }
