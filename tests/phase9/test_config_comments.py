"""
Phase 9 — B6: сохранение комментариев в ``config.yaml``.

Раньше ``RouterState.save_config_yaml`` переписывал ``config.yaml`` целиком
через ``yaml.dump``: стирались комментарии, пересортировывались ключи, терялись
ручные правки. Теперь ``app.config_io`` правит файл как текст — меняются только
управляемые админкой блоки (``providers`` / ``budgets`` / ``currency``), а всё
остальное (комментарии, пример override'ов в ``models:``, порядок ключей)
сохраняется байт-в-байт.

Проверяем:
- ``render_config_text`` (чистая функция): комментарии и неизменяемые блоки
  сохраняются, значения обновляются, результат — валидный YAML;
- ``budgets=None`` не трогает блок ``budgets``;
- CRLF-исходник остаётся CRLF (без одиночных LF);
- отсутствующий ``providers`` добавляется в конец;
- ``save_config_yaml`` (интеграция): комментарии на месте, providers записаны,
  файл парсится;
- отсутствующий ``config.yaml`` → валидный YAML через fallback (полный dump).
"""

import copy
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from app.config_io import render_config_text  # noqa: E402


# ---------------------------------------------------------------------------
# Тестовые данные
# ---------------------------------------------------------------------------

# Комментарии размещены ВНЕ заменяемых блоков: в api_blacklist, в примере
# override'ов внутри models: и в roles:. Внутри providers:/budgets: их нет —
# эти блоки рендерятся заново, поэтому комментарии внутри них не пережили бы.
COMMENT_RICH = "\n".join(
    [
        "# SmartRouter — ручные комментарии должны выжить",
        "api_blacklist:            # модели, которые не пускаем в прокси",
        "  - gpt-3.5",
        "  - claude-2",
        "",
        "logging:",
        "  level: INFO",
        "  max_entries: 500",
        "",
        "models:",
        "  routerai::deepseek/deepseek-v4-flash:",
        "    emoji: ⚡",
        "    provider: RouterAI",
        "    role: Worker",
        "  # Ручная цена (override) — нужна для моделей, которых НЕТ в каталоге",
        "  # провайдера: свой прокси, self-hosted, спец-условия.",
        "  # myproxy::my-private-model:",
        "  #   input_price: 12.5",
        "  #   output_price: 50.0",
        "",
        "providers:",
        "  routerai:",
        "    enabled: true",
        "    base_url: https://routerai.ru/api/v1/chat/completions",
        "    default: true",
        "  openrouter:",
        "    enabled: true",
        "    base_url: https://openrouter.ai/api/v1/chat/completions",
        "    default: false",
        "",
        "currency:",
        "  base: RUB",
        "  usd_rate: 83.0415        # 1 USD = 83.0415 ₽ (RUB за 1 USD)",
        "  auto_update:",
        "    enabled: false",
        "",
        "roles:",
        "  coordinator:",
        '    name: "🧠 Coordinator"',
        '    default_model: "deepseek/deepseek-v4-pro"',
        "  # worker roles — техзадачи",
        "  worker_default:",
        '    name: "⚡ Worker (default)"',
        '    default_model: "deepseek/deepseek-v4-flash"',
        "",
        "budgets:",
        "  enabled: false",
        "  period: monthly",
        "  providers:",
        "    routerai: 1000",
        "",
        "server:",
        "  admin_host: 127.0.0.1",
        "  admin_port: 8766",
    ]
) + "\n"

# Тот же конфиг без блока providers — проверяем, что он добавляется в конец.
SOURCE_NO_PROVIDERS = "\n".join(
    [
        "# без блока providers",
        "api_blacklist:",
        "  - gpt-3.5",
        "",
        "currency:",
        "  base: RUB",
        "  usd_rate: 83.0",
        "",
        "roles:",
        "  coordinator:",
        '    default_model: "deepseek/deepseek-v4-pro"',
        "",
        "budgets:",
        "  enabled: false",
        "  providers:",
        "    routerai: 1000",
        "",
        "server:",
        "  admin_port: 8766",
    ]
) + "\n"

NEW_PROVIDERS = {
    "routerai": {
        "enabled": True,
        "base_url": "https://routerai.ru/api/v1/chat/completions",
        "default": True,
    },
    "openrouter": {
        "enabled": False,
        "base_url": "https://openrouter.ai/api/v1/chat/completions",
        "default": False,
    },
}

NEW_BUDGETS = {
    "enabled": True,
    "period": "monthly",
    "action": "block",
    "providers": {"routerai": 2000, "openrouter": 500},
}

NEW_USD_RATE = 90.5


# ---------------------------------------------------------------------------
# Вспомогательные функции
# ---------------------------------------------------------------------------


def _count_comment_lines(text: str) -> int:
    """Число строк-комментариев (``lstrip().startswith('#')``)."""
    return sum(1 for line in text.splitlines() if line.lstrip().startswith("#"))


def _top_keys(text: str) -> list[str]:
    """Top-level ключи (колонка 0, не комментарий)."""
    keys = []
    for line in text.splitlines():
        if line and not line[0].isspace() and not line.startswith("#"):
            keys.append(line.split(":", 1)[0])
    return keys


def _block_lines(text: str, key: str) -> list[str]:
    """Строки блока ``key:`` до следующего top-level ключа (включительно с хвостом)."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(key + ":"))
    end = len(lines)
    for i in range(start + 1, len(lines)):
        line = lines[i]
        if line and not line[0].isspace() and not line.startswith("#"):
            end = i
            break
    return lines[start:end]


# ---------------------------------------------------------------------------
# Unit-тесты render_config_text
# ---------------------------------------------------------------------------


class TestRenderPreservesComments:
    """Комментарии и неизменяемые блоки сохраняются, значения обновляются."""

    def test_comment_lines_count_unchanged(self):
        result = render_config_text(
            COMMENT_RICH, NEW_PROVIDERS, NEW_BUDGETS, {"base": "RUB", "usd_rate": NEW_USD_RATE}
        )

        # Число строк-комментариев не изменилось.
        assert _count_comment_lines(result) == _count_comment_lines(COMMENT_RICH)
        # И суммарное число '#' тоже (включая inline-комментарии) — они не потеряны.
        assert result.count("#") == COMMENT_RICH.count("#")

    def test_known_comments_still_present(self):
        result = render_config_text(
            COMMENT_RICH, NEW_PROVIDERS, NEW_BUDGETS, {"base": "RUB", "usd_rate": NEW_USD_RATE}
        )

        assert "# SmartRouter — ручные комментарии должны выжить" in result
        assert "# модели, которые не пускаем в прокси" in result
        assert "# myproxy::my-private-model:" in result
        assert "#   input_price: 12.5" in result
        assert "# worker roles — техзадачи" in result

    def test_values_updated(self):
        result = render_config_text(
            COMMENT_RICH, NEW_PROVIDERS, NEW_BUDGETS, {"base": "RUB", "usd_rate": NEW_USD_RATE}
        )
        loaded = yaml.safe_load(result)

        assert loaded["providers"] == NEW_PROVIDERS
        assert loaded["budgets"] == NEW_BUDGETS
        assert loaded["currency"]["usd_rate"] == NEW_USD_RATE
        assert loaded["currency"]["base"] == "RUB"

    def test_inline_currency_comment_updated(self):
        result = render_config_text(
            COMMENT_RICH, NEW_PROVIDERS, NEW_BUDGETS, {"base": "RUB", "usd_rate": NEW_USD_RATE}
        )

        # Число в комментарии-курсе обновлено, старое значение не осталось.
        assert "1 USD = 90.5" in result
        assert "83.0415" not in result
        # Комментарий-курс по-прежнему на месте (строка usd_rate).
        assert "₽" in result

    def test_result_is_valid_yaml(self):
        result = render_config_text(
            COMMENT_RICH, NEW_PROVIDERS, NEW_BUDGETS, {"base": "RUB", "usd_rate": NEW_USD_RATE}
        )
        # Не падает и возвращает dict.
        assert isinstance(yaml.safe_load(result), dict)

    def test_models_and_roles_unchanged(self):
        result = render_config_text(
            COMMENT_RICH, NEW_PROVIDERS, NEW_BUDGETS, {"base": "RUB", "usd_rate": NEW_USD_RATE}
        )

        # Блоки models: и roles: не затронуты — байт-в-байт.
        assert _block_lines(result, "models") == _block_lines(COMMENT_RICH, "models")
        assert _block_lines(result, "roles") == _block_lines(COMMENT_RICH, "roles")

        # И семантически тоже.
        orig_loaded = yaml.safe_load(COMMENT_RICH)
        new_loaded = yaml.safe_load(result)
        assert new_loaded["models"] == orig_loaded["models"]
        assert new_loaded["roles"] == orig_loaded["roles"]


class TestRenderBudgetsNone:
    """``budgets=None`` → блок ``budgets`` не трогается."""

    def test_budgets_block_untouched(self):
        result = render_config_text(
            COMMENT_RICH, NEW_PROVIDERS, None, {"base": "RUB", "usd_rate": NEW_USD_RATE}
        )

        assert _block_lines(result, "budgets") == _block_lines(COMMENT_RICH, "budgets")
        # Старое значение сохранилось.
        assert yaml.safe_load(result)["budgets"]["providers"]["routerai"] == 1000

    def test_providers_still_replaced(self):
        result = render_config_text(
            COMMENT_RICH, NEW_PROVIDERS, None, {"base": "RUB", "usd_rate": NEW_USD_RATE}
        )
        assert yaml.safe_load(result)["providers"] == NEW_PROVIDERS


class TestRenderCRLF:
    """CRLF-исходник → результат без одиночных LF."""

    def test_crlf_preserved(self):
        crlf_source = COMMENT_RICH.replace("\n", "\r\n")
        assert "\r\n" in crlf_source

        result = render_config_text(
            crlf_source, NEW_PROVIDERS, NEW_BUDGETS, {"base": "RUB", "usd_rate": NEW_USD_RATE}
        )

        assert "\r\n" in result
        # Одиночных LF (не входящих в CRLF) быть не должно.
        assert "\n" not in result.replace("\r\n", "")

    def test_crlf_result_parses(self):
        crlf_source = COMMENT_RICH.replace("\n", "\r\n")
        result = render_config_text(
            crlf_source, NEW_PROVIDERS, NEW_BUDGETS, {"base": "RUB", "usd_rate": NEW_USD_RATE}
        )
        loaded = yaml.safe_load(result)
        assert loaded["providers"] == NEW_PROVIDERS
        assert loaded["currency"]["usd_rate"] == NEW_USD_RATE


class TestRenderMissingProviders:
    """Отсутствующий блок ``providers`` добавляется в конец."""

    def test_providers_appended_at_end(self):
        result = render_config_text(
            SOURCE_NO_PROVIDERS, NEW_PROVIDERS, NEW_BUDGETS, {"base": "RUB", "usd_rate": NEW_USD_RATE}
        )

        assert "providers" in _top_keys(result)
        # Добавлен именно в конец файла.
        assert _top_keys(result)[-1] == "providers"
        # Парсится и содержит новые providers.
        assert yaml.safe_load(result)["providers"] == NEW_PROVIDERS

    def test_appended_once(self):
        result = render_config_text(
            SOURCE_NO_PROVIDERS, NEW_PROVIDERS, NEW_BUDGETS, {"base": "RUB", "usd_rate": NEW_USD_RATE}
        )
        assert _top_keys(result).count("providers") == 1


# ---------------------------------------------------------------------------
# Интеграция через RouterState.save_config_yaml
# ---------------------------------------------------------------------------


@pytest.fixture
def restore_global_state():
    """
    Восстанавливает глобальные ``state.providers`` и ``cfg['currency']`` /
    ``cfg['budgets']`` после теста — они общие для всего процесса.
    """
    import router
    from app.config import cfg

    orig_providers = router.state.providers
    orig_currency = copy.deepcopy(cfg.get("currency", {}))
    orig_budgets = copy.deepcopy(cfg.get("budgets"))

    yield

    router.state.providers = orig_providers

    currency = cfg.get("currency")
    if isinstance(currency, dict):
        currency.clear()
        currency.update(orig_currency)

    budgets = cfg.get("budgets")
    if isinstance(budgets, dict) and isinstance(orig_budgets, dict):
        budgets.clear()
        budgets.update(orig_budgets)


class TestSaveConfigYamlIntegration:
    """``save_config_yaml``: точечная запись сохраняет комментарии."""

    async def test_save_preserves_comments_and_writes_providers(
        self, tmp_path, monkeypatch, restore_global_state
    ):
        from app import paths
        from app.config import cfg
        import router

        config_path = tmp_path / "config.yaml"
        config_path.write_text(COMMENT_RICH, encoding="utf-8")
        monkeypatch.setattr(paths, "CONFIG_FILE", config_path)

        router.state.providers = copy.deepcopy(NEW_PROVIDERS)
        cfg["currency"]["usd_rate"] = NEW_USD_RATE

        await router.state.save_config_yaml()

        result = config_path.read_text(encoding="utf-8")

        # Комментарии на месте.
        assert _count_comment_lines(result) == _count_comment_lines(COMMENT_RICH)
        assert "# myproxy::my-private-model:" in result
        assert "# worker roles — техзадачи" in result

        # providers записаны, usd_rate обновлён, файл парсится.
        loaded = yaml.safe_load(result)
        assert loaded["providers"] == NEW_PROVIDERS
        assert loaded["currency"]["usd_rate"] == NEW_USD_RATE
        assert "1 USD = 90.5" in result


class TestSaveConfigYamlMissingFile:
    """Fallback: ``paths.CONFIG_FILE`` не существует → валидный YAML, без падения."""

    async def test_missing_file_creates_valid_yaml(
        self, tmp_path, monkeypatch, restore_global_state
    ):
        from app import paths
        import router

        missing = tmp_path / "does_not_exist.yaml"
        assert not missing.exists()
        monkeypatch.setattr(paths, "CONFIG_FILE", missing)

        router.state.providers = {"myproxy": {"enabled": True, "default": False}}

        # Не должно бросать исключение.
        await router.state.save_config_yaml()

        assert missing.exists()
        loaded = yaml.safe_load(missing.read_text(encoding="utf-8"))
        assert isinstance(loaded, dict)
        assert loaded["providers"] == {"myproxy": {"enabled": True, "default": False}}
