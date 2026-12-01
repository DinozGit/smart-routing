"""
SmartRouter — фикстуры для Phase 6 (спринт «Багфиксинг F1–F7», тесты F7).

Изоляция состояния спринта:
- state.providers — живой dict из config.yaml (router.py:203). Мутация
  ``enabled`` в одном тесте течёт в остальные и в module-level ``cfg`` →
  глубокий снапшот и восстановление на каждый тест.
- state.default_provider — НЕ восстанавливается корневым conftest.py, поэтому
  тоже снапшотится здесь.
- Каталог моделей и routing-конфиг уже изолируются корневыми фикстурами
  (tests/conftest.py::isolate_config) — здесь их повторно НЕ трогаем, чтобы
  не конфликтовать с порядком teardown.
- .env: путь берётся из ``app.paths.ENV_FILE`` в момент вызова
  (``paths.env_file()`` в set_env_key / delete_provider_key). Для F3
  фикстура mock_env_file подменяет ``app.paths.ENV_FILE`` на tmp,
  не трогая реальный .env проекта.
"""

import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import router
from app import paths

# Боевой routing.json проекта — писать в него из тестов запрещено.
PROJECT_ROUTING_FILE = Path(__file__).parent.parent.parent / "routing.json"


@pytest.fixture(autouse=True)
def phase6_state_isolation():
    """
    Снапшот state.providers / state.default_provider и их восстановление.

    Покрывает то, что НЕ восстанавливает корневой conftest.py: провайдеры
    живут в одном dict с config.yaml, поэтому выключение в одном тесте
    обязано откатываться.
    """
    orig_providers = copy.deepcopy(router.state.providers)
    orig_default = router.state.default_provider

    yield

    router.state.providers.clear()
    router.state.providers.update(orig_providers)
    router.state.default_provider = orig_default


@pytest.fixture(autouse=True)
def sprint5_config_guard(tmp_path, monkeypatch):
    """
    Страховка для тестов, вызывающих save_config() / POST /config / PUT tuning.

    Корневой conftest (isolate_config) уже подменяет state.config_file на tmp,
    но здесь путь дополнительно переводится на отдельный файл и проверяется,
    что он не указывает в боевой routing.json. Это гарантирует, что ни один
    тест фазы 6 не запишет тестовые данные в проектный конфиг.
    """
    assert (
        Path(router.state.config_file).resolve() != PROJECT_ROUTING_FILE.resolve()
    ), "Тест пишет в боевой routing.json — подмените state.config_file на tmp"

    safe_file = tmp_path / "sprint5_routing.json"
    safe_file.write_text(
        json.dumps(router.state.config, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    monkeypatch.setattr(router.state, "config_file", safe_file)
    yield


@pytest.fixture
def clean_providers():
    """
    Базовый набор провайдеров (как в config.yaml) для детерминированных тестов.

    Возвращает живой state.providers — тесты могут выключать провайдеров
    через p["enabled"] = False; autouse-фикстура phase6_state_isolation
    восстановит исходное состояние.
    """
    router.state.providers.clear()
    router.state.providers.update(
        {
            "routerai": {
                "enabled": True,
                "display_name": "RouterAI",
                "base_url": "https://routerai.ru/api/v1/chat/completions",
                "models_endpoint": "https://routerai.ru/api/v1/models",
                "api_key_env": "ROUTERAI_KEY",
                "requires_api_key": True,
                "pricing_mode": "auto",
                "default": True,
                "verify_ssl": True,
                "ca_bundle": "",
                "extra_headers": {},
            },
            "openrouter": {
                "enabled": True,
                "display_name": "OpenRouter",
                "base_url": "https://openrouter.ai/api/v1/chat/completions",
                "models_endpoint": "https://openrouter.ai/api/v1/models",
                "api_key_env": "OPENROUTER_API_KEY",
                "requires_api_key": True,
                "pricing_mode": "auto",
                "default": False,
                "verify_ssl": True,
                "ca_bundle": "",
                "extra_headers": {},
            },
            "ollama": {
                "enabled": True,
                "display_name": "Ollama (local)",
                "base_url": "http://localhost:11434/v1/chat/completions",
                "models_endpoint": "http://localhost:11434/api/tags",
                "api_key_env": "",
                "requires_api_key": False,
                "pricing_mode": "free",
                "default": False,
                "verify_ssl": True,
                "ca_bundle": "",
                "extra_headers": {},
            },
        }
    )
    router.state.default_provider = "routerai"
    return router.state.providers


@pytest.fixture
def disable_provider(clean_providers):
    """Выключает провайдера по имени (enabled=false)."""

    def _disable(name: str):
        assert name in clean_providers, f"Unknown provider: {name}"
        clean_providers[name]["enabled"] = False
        return clean_providers[name]

    return _disable


@pytest.fixture
def mock_env_file(tmp_path, monkeypatch):
    """
    Перенаправляет .env проекта в tmp-файл.

    Код читает путь через ``paths.env_file()`` → ``app.paths.ENV_FILE``
    в момент вызова (set_env_key / delete_provider_key). Подмена
    ``app.paths.ENV_FILE`` заставляет писать в tmp — реальный .env
    проекта не затрагивается.
    """
    env_file = tmp_path / ".env"
    monkeypatch.setattr(paths, "ENV_FILE", env_file)
    return env_file


@pytest.fixture
def bare_catalog():
    """
    Каталог моделей для F1/F5: модель есть ТОЛЬКО у openrouter.

    default_provider = routerai, ``allow_cross_provider_bare_id`` не задан →
    false (fail-closed).
    """
    router.state.default_provider = "routerai"
    router.state.models_by_provider = {
        "routerai": ["deepseek/deepseek-v4-flash"],
        "openrouter": ["qwen/qwen3-coder-next"],
    }
    router.state.available_models = {
        "routerai::deepseek/deepseek-v4-flash": {
            "id": "deepseek/deepseek-v4-flash",
            "provider": "routerai",
            "name": "Flash",
        },
        "openrouter::qwen/qwen3-coder-next": {
            "id": "qwen/qwen3-coder-next",
            "provider": "openrouter",
            "name": "Qwen Coder Next",
        },
    }
    return router.state.models_by_provider