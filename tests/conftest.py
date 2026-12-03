"""
SmartRouter — общие фикстуры для тестов.
"""

import copy
import json
import sys
from pathlib import Path

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

# Добавляем корень проекта в sys.path, чтобы router мог импортироваться
sys.path.insert(0, str(Path(__file__).parent.parent))


@pytest.fixture(autouse=True, scope="function")
def isolate_api_keys(monkeypatch):
    """
    Убирает из окружения API-ключи провайдеров.

    Нужно, чтобы тесты не зависели от локального `.env` разработчика:
    `router.py` вызывает `load_dotenv()` на импорте, поэтому реальный ключ
    попадает в `os.environ` и прокси перестаёт отвечать 502 «Missing API key».
    В CI `.env` нет, и без этой фикстуры часть тестов падала бы.

    Тесты, которым нужен ключ, подставляют его сами через `monkeypatch.setenv`.
    """
    for env_name in ("ROUTERAI_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(env_name, raising=False)


@pytest.fixture(autouse=True, scope="function")
def fresh_http_client():
    """
    Пересоздаёт глобальный httpx.AsyncClient перед каждым тестом.
    Решает проблему 'Event loop is closed' на Windows при совместном
    запуске тестов с моками и без.

    Патчим именно ``app.runtime``: ``router.http_client`` — это ``__getattr__``
    фасада (PEP 562), а присваивание ``router.http_client`` создало бы атрибут
    на фасаде и навсегда перекрыло бы ``__getattr__``, разойдясь с кодом.
    """
    from app import runtime

    runtime.http_client = httpx.AsyncClient(timeout=180.0)
    yield
    # Не закрываем — event loop уже может быть закрыт,
    # сборщик мусора разберётся


@pytest.fixture(autouse=True, scope="function")
def isolate_config(tmp_path, monkeypatch):
    """
    Изолирует routing.json, models_cache.json и config.yaml от продакшен-файлов.

    Подменяет state.config_file и state.models_cache_file на временные, а
    ``app.paths.CONFIG_FILE`` — на tmp-копию, чтобы тесты не портили реальные
    файлы (``save_config_yaml`` читает путь из ``app.paths`` в момент вызова).
    """
    import router
    from app import paths as app_paths

    # config.yaml: эндпоинты (PUT /budgets, POST /providers, PUT /currency)
    # вызывают save_config_yaml → _write_config_yaml, который пишет
    # app.paths.CONFIG_FILE. Без подмены pytest переписывает боевой файл.
    real_config_yaml = app_paths.CONFIG_FILE
    tmp_config_yaml = tmp_path / "config.yaml"
    try:
        tmp_config_yaml.write_bytes(real_config_yaml.read_bytes())
    except OSError:
        tmp_config_yaml.write_text(
            "currency:\n  base: RUB\n  usd_rate: 90.0\n", encoding="utf-8"
        )
    monkeypatch.setattr(app_paths, "CONFIG_FILE", tmp_config_yaml)

    # Сохраняем оригиналы
    orig_config_file = router.state.config_file
    orig_models_cache_file = router.state.models_cache_file
    orig_config = dict(router.state.config)
    orig_available_models = dict(router.state.available_models)
    orig_usage_file = getattr(router.state, "usage_file", None)
    orig_usage = copy.deepcopy(getattr(router.state, "usage", {}))
    orig_claude_gateway = copy.deepcopy(router.cfg.get("claude_gateway"))

    # Берём модели из ROLES_CFG напрямую (НЕ через get_role_default_model —
    # она уже читает из state.config, который ещё не подменён)
    from router import ROLES_CFG as _ROLES_CFG

    coord_cfg = _ROLES_CFG.get("coordinator", {})
    worker_cfg = _ROLES_CFG.get("worker_default", {})
    img_cfg = _ROLES_CFG.get("worker_img", {})
    coord_model = coord_cfg.get("default_model") or "deepseek/deepseek-v4-pro"
    worker_model = worker_cfg.get("default_model") or "deepseek/deepseek-v4-flash"
    img_model = img_cfg.get("default_model") or "qwen/qwen3-coder-next"

    # Создаём временный routing.json с role_models
    tmp_routing = tmp_path / "routing.json"
    routing_data = {
        "role_models": {
            "coordinator": coord_model,
            "worker_default": worker_model,
            "worker_img": img_model,
        },
        "agent_to_worker_mapping": {
            "database": "auto",
            "tests": "auto",
            "bot": "auto",
            "api": "auto",
            "services": "auto",
            "devops": "auto",
            "frontend": "auto",
            "mobile": "auto",
            "design": "auto",
        },
        "default_worker": worker_model,
        "enable_auto_routing": True,
    }
    tmp_routing.write_text(
        json.dumps(routing_data, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    # Создаём пустой models_cache.json
    tmp_models = tmp_path / "models_cache.json"
    tmp_models.write_text(
        json.dumps({"models": [], "last_sync": None, "provider": "routerai"}),
        encoding="utf-8",
    )

    # Подменяем пути и перезагружаем
    router.state.config_file = tmp_routing
    router.state.models_cache_file = tmp_models
    # usage.json — в tmp: log_usage пишет файл, реальный не трогаем
    router.state.usage_file = tmp_path / "usage.json"
    router.state.config = dict(routing_data)
    router.state.available_models = {}
    router.state.models_by_provider = {}
    router.state.provider_last_sync = {}

    # claude_gateway — детерминированный дефолт: тесты не зависят от
    # config.yaml (там id_format может быть "bare").
    router.cfg["claude_gateway"] = {
        "require_tools": True,
        "id_format": "provider/vendor/model",
        "hide_degraded": False,
    }

    yield

    # Восстанавливаем
    router.state.config_file = orig_config_file
    router.state.models_cache_file = orig_models_cache_file
    router.state.config = orig_config
    router.state.available_models = orig_available_models
    if orig_usage_file is not None:
        router.state.usage_file = orig_usage_file
    router.state.usage = orig_usage
    if orig_claude_gateway is None:
        router.cfg.pop("claude_gateway", None)
    else:
        router.cfg["claude_gateway"] = orig_claude_gateway
    # models_by_provider и provider_last_sync не восстанавливаем — 
    # следующий тест начнёт с чистого листа
    router.state.models_by_provider = {}
    router.state.provider_last_sync = {}


@pytest.fixture(scope="session")
def app():
    """Импортируем FastAPI-приложение router'а (один раз на сессию)."""
    from router import app as router_app

    return router_app


@pytest.fixture(scope="function")
async def client(app):
    """
    ASGI-клиент без запуска отдельного порта.
    scope=function — чтобы не конфликтовать с event loop между тестами.
    """
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport, base_url="http://test", timeout=30.0
    ) as ac:
        yield ac


@pytest.fixture
def sample_coordinator_prompt() -> str:
    return (
        "You are the Zed coding agent running inside the Zed editor.\n"
        "You have AGENTS.md with multi-agent configuration.\n"
        "SYSTEM_CONTEXT.md is the single source of truth.\n"
        "Coordinator (главный агент в этом чате).\n"
        "Декомпозиция фаз на подзадачи, распределение между spawn_agent.\n"
        "Деплой на VPS через SSH (ключ в ~/.ssh/authorized_keys).\n"
        "Your job is to synthesize results, code review.\n"
    )


@pytest.fixture
def sample_bot_prompt() -> str:
    return (
        "You are a Telegram Bot.\n"
        "Files: bot/handlers/*.py, bot/keyboards.py\n"
        "Responsibility: aiogram handlers, FSM states, inline keyboards, bot commands.\n"
        "Write scope: bot/handlers/*.py, bot/keyboards.py\n"
        "Read scope: services/*.py, database/crud.py, config.py"
    )


@pytest.fixture
def sample_messages(sample_coordinator_prompt) -> list:
    """Типовой запрос от Coordinator'а."""
    return [
        {"role": "system", "content": sample_coordinator_prompt},
        {"role": "user", "content": "Сделай код-ревью текущих изменений"},
    ]


@pytest.fixture
def v2_cache(tmp_path):
    """
    Создаёт models_cache.json в формате v2 и подменяет state.
    Возвращает (tmp_path, reload_fn), где reload_fn перезагружает кеш.
    """
    import router

    cache_file = tmp_path / "models_cache.json"
    cache_data = {
        "version": 2,
        "providers": {
            "routerai": {
                "last_sync": 1789642911.0,
                "models": {
                    "deepseek/deepseek-v4-pro": {
                        "id": "deepseek/deepseek-v4-pro",
                        "provider": "routerai",
                        "name": "DeepSeek V4 Pro",
                        "context_length": 1048576,
                        "input_price_1m": 61.9626,
                        "output_price_1m": 123.9251,
                        "currency": "RUB",
                        "price_source": "api",
                        "supports_images": False,
                        "input_modalities": ["text"],
                        "output_modalities": ["text"],
                        "supported_parameters": ["temperature", "tools"],
                        "pricing_units": {"prompt": "token", "completion": "token"},
                    },
                    "deepseek/deepseek-v4-flash": {
                        "id": "deepseek/deepseek-v4-flash",
                        "provider": "routerai",
                        "name": "DeepSeek V4 Flash",
                        "context_length": 65536,
                        "input_price_1m": 5.0,
                        "output_price_1m": 10.0,
                        "currency": "RUB",
                        "price_source": "api",
                        "supports_images": False,
                        "input_modalities": ["text"],
                        "output_modalities": ["text"],
                        "supported_parameters": ["temperature"],
                        "pricing_units": {"prompt": "token", "completion": "token"},
                    },
                },
            },
            "openrouter": {
                "last_sync": 1789642912.0,
                "models": {
                    "deepseek/deepseek-chat": {
                        "id": "deepseek/deepseek-chat",
                        "provider": "openrouter",
                        "name": "DeepSeek Chat",
                        "context_length": 32768,
                        "input_price_1m": 2.5,
                        "output_price_1m": 10.0,
                        "currency": "USD",
                        "price_source": "api",
                        "supports_images": False,
                        "input_modalities": ["text"],
                        "output_modalities": ["text"],
                        "supported_parameters": ["temperature"],
                        "pricing_units": None,
                    },
                },
            },
        },
    }
    cache_file.write_text(
        json.dumps(cache_data, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    # Подменяем файл и перезагружаем
    old_file = router.state.models_cache_file
    router.state.models_cache_file = cache_file
    router.state._load_models_cache()
    router.state.models_cache_file = old_file

    yield cache_file
