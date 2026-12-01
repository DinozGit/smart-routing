"""
Phase 4 — тесты инвалидации SSL-клиентов и post_with_retry исчерпание попыток.

Проверяем:
- B1: invalidate_provider_clients закрывает старый клиент (aclose), удаляет из кэша,
  не трогает других провайдеров, no-op на пустом/неизвестном.
- B2: post_with_retry после RETRY_ATTEMPTS сетевых ошибок пробрасывает последнее
  исключение, число вызовов == RETRY_ATTEMPTS.
"""

import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import router


# ============================================================
# Фикстуры
# ============================================================


@pytest.fixture(autouse=True)
def clean_provider_clients():
    """Очищает кэш SSL-клиентов перед и после каждого теста."""
    router._provider_clients.clear()
    yield
    router._provider_clients.clear()


@pytest.fixture(autouse=True)
def fake_api_key(monkeypatch):
    """Подменяет ROUTERAI_KEY, чтобы не было 502."""
    monkeypatch.setenv("ROUTERAI_KEY", "fake-test-key-123")


@pytest.fixture(autouse=True)
def fake_sleep():
    """Подменяет asyncio.sleep на мок, чтобы тесты были быстрыми."""
    with patch.object(router.asyncio, "sleep", AsyncMock()):
        yield


@pytest.fixture
def save_providers():
    """Сохраняет и восстанавливает state.providers."""
    original = dict(router.state.providers)
    yield
    router.state.providers.clear()
    router.state.providers.update(original)


# ============================================================
# B1. invalidate_provider_clients
# ============================================================


class TestInvalidateProviderClients:
    """Тесты инвалидации кэша провайдерских клиентов."""

    async def test_invalidate_calls_aclose_once_and_removes_from_cache(self, save_providers):
        """После await invalidate_provider_clients('p') старый клиент получил aclose() 1 раз и удалён из _provider_clients."""
        router.state.providers["test_provider"] = {"verify_ssl": False}

        with patch("ssl.create_default_context", return_value=MagicMock()):
            # Создаём клиент через get_provider_client (он попадёт в кэш)
            client1 = router.get_provider_client("test_provider")
            # Подменяем aclose на AsyncMock для проверки вызова
            client1.aclose = AsyncMock()

            # Получаем ключ кэша
            cache_key = f"test_provider|None|False"
            assert cache_key in router._provider_clients

            # Инвалидируем
            await router.invalidate_provider_clients("test_provider")

            # Проверяем: aclose вызван ровно 1 раз
            client1.aclose.assert_awaited_once()

            # Ключ удалён из кэша
            assert cache_key not in router._provider_clients

    async def test_invalidate_other_provider_not_touched(self, save_providers):
        """Клиент другого провайдера (ключ с другим префиксом) НЕ закрыт и остался в кэше."""
        router.state.providers["provider_a"] = {"verify_ssl": False}
        router.state.providers["provider_b"] = {"verify_ssl": False}

        with patch("ssl.create_default_context", return_value=MagicMock()):
            client_a = router.get_provider_client("provider_a")
            client_b = router.get_provider_client("provider_b")

            client_a.aclose = AsyncMock()
            client_b.aclose = AsyncMock()

            # Инвалидируем только provider_a
            await router.invalidate_provider_clients("provider_a")

            # provider_a: aclose вызван, удалён из кэша
            client_a.aclose.assert_awaited_once()
            assert "provider_a|None|False" not in router._provider_clients

            # provider_b: НЕ закрыт, остался в кэше
            client_b.aclose.assert_not_awaited()
            assert "provider_b|None|False" in router._provider_clients
            assert router._provider_clients["provider_b|None|False"] is client_b

    async def test_invalidate_empty_cache_noop(self, save_providers):
        """Пустой кэш / неизвестный провайдер → no-op без исключений."""
        # Кэш пуст, провайдера нет
        await router.invalidate_provider_clients("unknown_provider")

        # Не должно быть исключений, кэш остался пустым
        assert router._provider_clients == {}

    async def test_invalidate_unknown_provider_noop(self, save_providers):
        """Неизвестный провайдер (есть в кэше другой) → no-op без исключений."""
        router.state.providers["other_provider"] = {"verify_ssl": False}

        with patch("ssl.create_default_context", return_value=MagicMock()):
            client = router.get_provider_client("other_provider")
            client.aclose = AsyncMock()

            await router.invalidate_provider_clients("unknown_provider")

            # Другой клиент не затронут
            client.aclose.assert_not_awaited()
            assert "other_provider|None|False" in router._provider_clients


# ============================================================
# B2. post_with_retry — исчерпание попыток
# ============================================================


class TestPostWithRetryExhaustion:
    """Тесты post_with_retry при исчерпании всех попыток."""

    async def test_retry_exhaustion_raises_last_error_and_calls_attempts_times(self):
        """
        post_with_retry при RETRY_ATTEMPTS сетевых ошибках (ConnectError)
        пробрасывает последнее исключение, число вызовов == RETRY_ATTEMPTS.
        """
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        error = httpx.ConnectError("connection refused")
        mock_client.post = AsyncMock(side_effect=error)

        with pytest.raises(httpx.ConnectError, match="connection refused") as exc_info:
            await router.post_with_retry(mock_client, "http://test", {}, {})

        # Проброшено последнее исключение
        assert exc_info.value is error

        # Число вызовов == RETRY_ATTEMPTS
        assert mock_client.post.call_count == router.RETRY_ATTEMPTS

    async def test_retry_exhaustion_different_errors_last_one_raised(self):
        """
        Если ошибки разные — пробрасывается последняя.
        """
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        errors = [
            httpx.ConnectError("first"),
            httpx.ConnectTimeout("second"),
            httpx.ReadTimeout("third"),
        ]
        mock_client.post = AsyncMock(side_effect=errors)

        with pytest.raises(httpx.ReadTimeout, match="third") as exc_info:
            await router.post_with_retry(mock_client, "http://test", {}, {})

        assert exc_info.value is errors[-1]
        assert mock_client.post.call_count == router.RETRY_ATTEMPTS

    async def test_retry_exhaustion_sleep_called_correct_times(self):
        """
        asyncio.sleep вызывается RETRY_ATTEMPTS - 1 раз (между попытками).
        """
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        mock_client.post = AsyncMock(side_effect=httpx.ConnectError("fail"))

        mock_sleep = AsyncMock()
        with patch.object(router.asyncio, "sleep", mock_sleep):
            with pytest.raises(httpx.ConnectError):
                await router.post_with_retry(mock_client, "http://test", {}, {})

        # RETRY_ATTEMPTS попыток → RETRY_ATTEMPTS - 1 задержек
        assert mock_sleep.call_count == router.RETRY_ATTEMPTS - 1

    async def test_custom_attempts_param(self):
        """
        attempts=N → ровно N вызовов, N-1 задержек.
        """
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        mock_client.post = AsyncMock(side_effect=httpx.ConnectError("fail"))

        custom_attempts = 5
        mock_sleep = AsyncMock()
        with patch.object(router.asyncio, "sleep", mock_sleep):
            with pytest.raises(httpx.ConnectError):
                await router.post_with_retry(
                    mock_client, "http://test", {}, {}, attempts=custom_attempts
                )

        assert mock_client.post.call_count == custom_attempts
        assert mock_sleep.call_count == custom_attempts - 1