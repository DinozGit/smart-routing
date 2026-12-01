# ruff: noqa: F401, I001
# Фасад намеренно реэкспортирует имена из app.* (F401) и держит порядок
# импортов: config должен загрузить .env раньше, чем runtime прочитает env (I001).
from __future__ import annotations

# asyncio импортируется намеренно: тесты патчат router.asyncio.sleep
# (общий модуль asyncio — патч влияет на ретраи в app/api/chat.py).
import asyncio

from app.main import (
    app,
    run,
    SERVER_CFG,
    ROUTER_PORT,
    ADMIN_PORT,
    ADMIN_HOST,
    SINGLE_PORT,
    _run_single_port,
    _run_dual_port,
)
from app import runtime
from app.config import (
    AGENT_TO_ROLE,
    BLACKLIST,
    DEFAULT_MAX_TOKENS,
    PRICES,
    ROLES_CFG,
    cfg,
    get_role_for_agent,
)
from app.state import (
    RouterState,
    state,
    get_role_default_model,
    get_role_fallback_model,
    get_role_fallback_models,
    _build_fallback_chain,
    get_provider_client,
)
from app.routing import (
    _model_in_catalog,
    _normalize_to_composite,
    _split_config_model_key,
    resolve_model_spec,
    smart_route_model,
)
from app.usage import _to_base_factor, log_usage
from app.proxy import (
    _sse_error,
    invalidate_provider_clients,
    post_with_retry,
    sanitize_ascii,
)
from app.logging_setup import log_buffer, logger
from app.paths import env_file
from app.api.admin import ADMIN_HTML_FILE

# Транспортные константы — реэкспорт по значению для обратной совместимости
# (тесты читают router.RETRY_ATTEMPTS и т.п.). Код использует runtime.*.
RETRY_ATTEMPTS = runtime.RETRY_ATTEMPTS
RETRY_BACKOFF = runtime.RETRY_BACKOFF
RETRYABLE_ERRORS = runtime.RETRYABLE_ERRORS
REQUEST_TIMEOUT = runtime.REQUEST_TIMEOUT
CONNECT_TIMEOUT = runtime.CONNECT_TIMEOUT


def __getattr__(name):
    if name == "http_client":
        return runtime.http_client
    if name == "_provider_clients":
        return runtime._provider_clients
    raise AttributeError(name)


if __name__ == "__main__":
    run()
