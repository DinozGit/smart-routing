"""
Phase 9 — хотфиксы спринта 8, волна 0.

B8: ``Ctrl+C`` зависает на ``shutting down``.

Проверяем конфигурацию остановки без поднятия реального сервера:

- ``_run_single_port`` передаёт ``timeout_graceful_shutdown=10`` в ``uvicorn.run``;
- ``_run_dual_port`` — тот же kwarg в ``uvicorn.run`` и в ``uvicorn.Config``
  для админского сервера в отдельном потоке;
- ``lifespan`` глотает ошибки ``aclose`` (клиенты закрываются через
  ``asyncio.wait_for(..., timeout=5)``) и не роняет shutdown.
"""

import asyncio
import sys
import threading
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from app import main as app_main
from app import runtime

GRACEFUL_TIMEOUT = 10


class TestSinglePortGracefulShutdown:
    """``_run_single_port``: graceful-таймаут в ``uvicorn.run``."""

    def test_uvicorn_run_gets_timeout(self, monkeypatch):
        run_mock = mock.Mock()
        monkeypatch.setattr(app_main.uvicorn, "run", run_mock)

        app_main._run_single_port()

        run_mock.assert_called_once()
        assert (
            run_mock.call_args.kwargs["timeout_graceful_shutdown"]
            == GRACEFUL_TIMEOUT
        )


class TestDualPortGracefulShutdown:
    """``_run_dual_port``: graceful-таймаут и в ``run``, и в ``Config``."""

    def test_uvicorn_run_and_config_get_timeout(self, monkeypatch):
        captured = {}

        class FakeThread:
            """Не поднимает реальный сервер — только запоминает target."""

            def __init__(self, target=None, daemon=None, **kwargs):
                captured["target"] = target
                captured["daemon"] = daemon
                captured["started"] = False

            def start(self):
                captured["started"] = True

        run_mock = mock.Mock()
        config_mock = mock.Mock()
        server_mock = mock.Mock()
        asyncio_run_mock = mock.Mock()

        monkeypatch.setattr(app_main.uvicorn, "run", run_mock)
        monkeypatch.setattr(app_main.uvicorn, "Config", config_mock)
        monkeypatch.setattr(app_main.uvicorn, "Server", server_mock)
        monkeypatch.setattr(threading, "Thread", FakeThread)
        # run_admin вызывает asyncio.run(...) — мокаем, чтобы не запускать loop.
        monkeypatch.setattr(asyncio, "run", asyncio_run_mock)

        app_main._run_dual_port()

        # Основной (router) сервер — graceful-таймаут.
        run_mock.assert_called_once()
        assert (
            run_mock.call_args.kwargs["timeout_graceful_shutdown"]
            == GRACEFUL_TIMEOUT
        )

        # Поток админки создан (daemon), но реальный сервер не поднимался.
        assert captured["started"] is True
        assert captured["daemon"] is True
        assert callable(captured["target"])

        # Запускаем тело потока вручную — проверяем конфиг админского сервера.
        captured["target"]()

        config_mock.assert_called_once()
        assert (
            config_mock.call_args.kwargs["timeout_graceful_shutdown"]
            == GRACEFUL_TIMEOUT
        )
        assert config_mock.call_args.kwargs["app"] is app_main.app


class TestLifespanShutdown:
    """``lifespan`` не падает, если ``aclose`` бросает исключение."""

    async def test_http_client_aclose_error_swallowed(self, monkeypatch):
        async def boom():
            raise RuntimeError("http_client.aclose упал")

        monkeypatch.setattr(runtime.http_client, "aclose", boom)
        monkeypatch.setattr(runtime, "_provider_clients", {})

        # Исключение из aclose не должно выйти наружу: shutdown завершается.
        async with app_main.lifespan(app_main.app):
            pass

    async def test_provider_client_aclose_error_swallowed(self, monkeypatch):
        class FailingClient:
            async def aclose(self):
                raise RuntimeError("провайдерский aclose упал")

        async def ok_close():
            return None

        monkeypatch.setattr(runtime.http_client, "aclose", ok_close)
        monkeypatch.setattr(
            runtime, "_provider_clients", {"test-provider": FailingClient()}
        )

        async with app_main.lifespan(app_main.app):
            pass
