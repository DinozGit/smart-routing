"""
Phase 11 — B12: Anthropic-шим и новый формат id (спринт 9, §4.3.1).

Шим (`/v1/messages`) вызывает внутренний прокси in-process. Своя резолюция
модели (`_resolve_internal_model`) обязана пропускать как есть:

- `provider/vendor/model` с известным провайдером;
- bare id, найденный в каталоге;

и только иначе подставлять `claude_shim.model` (старое поведение для
`claude-*` без алиаса).

Внутренний прокси замокан через ``mock_internal`` (``MockTransport``).
"""

import router


def _body(model: str) -> dict:
    return {
        "model": model,
        "max_tokens": 128,
        "messages": [
            {"role": "user", "content": [{"type": "text", "text": "Hi"}]}
        ],
    }


async def test_provider_path_passed_through(
    client, set_catalog, model_info, mock_internal
):
    set_catalog({"beta::vendor/shim-model": model_info("vendor/shim-model")})

    resp = await client.post(
        "/v1/messages", json=_body("beta/vendor/shim-model")
    )

    assert resp.status_code == 200, resp.text
    assert mock_internal.last_body()["model"] == "beta/vendor/shim-model"


async def test_bare_catalog_id_passed_through(
    client, set_catalog, model_info, mock_internal
):
    set_catalog(
        {"alpha::vendor/client-choice": model_info("vendor/client-choice")}
    )

    resp = await client.post(
        "/v1/messages", json=_body("vendor/client-choice")
    )

    assert resp.status_code == 200, resp.text
    assert mock_internal.last_body()["model"] == "vendor/client-choice"


async def test_plain_claude_model_uses_shim_model(
    client, set_catalog, model_info, mock_internal
):
    # Алиасов нет (phase11 conftest удаляет реальный claude_shim).
    router.cfg["claude_shim"] = {"model": "alpha::shim-target"}
    set_catalog({"alpha::vendor/other": model_info("vendor/other")})

    resp = await client.post("/v1/messages", json=_body("claude-sonnet-4-5"))

    assert resp.status_code == 200, resp.text
    assert mock_internal.last_body()["model"] == "alpha::shim-target"
    # Ответ клиенту эхом возвращает запрошенную модель.
    assert resp.json()["model"] == "claude-sonnet-4-5"
