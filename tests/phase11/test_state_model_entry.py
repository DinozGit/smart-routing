"""
Phase 11 — B12: `RouterState._parse_model_entry` (спринт 9, §4.1).

`created` из ответа провайдера должен сохраняться в записи каталога:
каталог `/v1/models` берёт его оттуда (иначе — `provider_last_sync` → 0).
"""

import router


def _provider_model(**overrides) -> dict:
    model = {
        "id": "vendor/stamped",
        "name": "Stamped Model",
        "description": "desc",
        "context_length": 4096,
        "created": 1767225600,
        "architecture": {
            "input_modalities": ["text"],
            "output_modalities": ["text"],
        },
        "pricing": {"prompt": "0.00000014", "completion": "0.00000055"},
        "supported_parameters": ["tools"],
    }
    model.update(overrides)
    return model


def test_parse_model_entry_preserves_created():
    parsed = router.state._parse_model_entry(
        _provider_model(), "alpha", "auto", False
    )

    assert parsed is not None
    assert parsed["created"] == 1767225600


def test_parse_model_entry_created_zero_when_absent():
    model = _provider_model()
    model.pop("created")

    parsed = router.state._parse_model_entry(model, "alpha", "auto", False)

    assert parsed is not None
    assert parsed["created"] == 0
