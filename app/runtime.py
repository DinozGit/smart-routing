from __future__ import annotations

import os
from typing import Dict

import httpx

# ============================================================
# 🔌 ТРАНСПОРТ: таймауты, ретраи, SSL-контексты провайдеров
# ============================================================
# Общий таймаут запроса + отдельный таймаут установления соединения (TLS).
# Раньше connect-таймаута не было — «висящий» TLS handshake держал слот 180с.
REQUEST_TIMEOUT = float(os.getenv("ROUTER_REQUEST_TIMEOUT", "180"))
CONNECT_TIMEOUT = float(os.getenv("ROUTER_CONNECT_TIMEOUT", "20"))

# Повторы при сетевых ошибках (TLS handshake / connect / read timeout).
# Безопасно: при этих ошибках запрос ещё НЕ дошёл до провайдера.
RETRY_ATTEMPTS = int(os.getenv("ROUTER_RETRY_ATTEMPTS", "3"))
RETRY_BACKOFF = float(os.getenv("ROUTER_RETRY_BACKOFF", "0.7"))

# Глобальный HTTP клиент для переиспользования соединений (Connection Pooling)
http_client = httpx.AsyncClient(
    timeout=httpx.Timeout(REQUEST_TIMEOUT, connect=CONNECT_TIMEOUT)
)

# Ошибки, при которых запрос можно безопасно повторить
RETRYABLE_ERRORS = (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout)

# Кэш отдельных клиентов для провайдеров с кастомными SSL-настройками
_provider_clients: Dict[str, httpx.AsyncClient] = {}
