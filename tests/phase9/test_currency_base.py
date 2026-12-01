"""
Phase 9 — B3: переключение базовой валюты (display-only + нативные корзины).

Контракт (решение D1, см. ``docs/SPRINT8_PLAN.md`` §3 «Волна 1»):

- ``base`` меняет ``cfg["currency"]["base"]`` и ``state.stats["currency"]``,
  но **не пересчитывает** историю задним числом: нативные суммы живут в
  ``by_currency`` (в валюте записи), ``usd_equivalent`` — канонический учёт.
- ``GET /stats`` / ``GET /budgets`` / ``/health`` отдают суммы в текущей базе.
- При смене базы лимиты бюджетов конвертируются, чтобы реальный потолок трат
  не «прыгал» (RUB ↔ USD, округление до копеек).

Покрываем:
1. ``PUT /currency`` — переключение базы, конвертация/round-trip лимитов,
   валидация (``EUR``, ``usd_rate: 0``, пустое тело).
2. Display-суммы: рублёвая часть при смене курса не трогается, долларовая
   пересчитывается; смена базы RUB→USD→RUB возвращает исходный итог;
   ``usd_equivalent`` инвариантен.
3. ``GET /budgets`` — limit/spent/remaining/percent в текущей базе.
4. Миграция старого ``usage.json`` (без ``by_currency`` / ``usd``).
5. ``/health`` — ``cost`` в текущей базе, ``currency`` == base.
"""

import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import router
from app import paths
from app.config import cfg
from app.state import state


# ---------------------------------------------------------------------------
# Тестовые данные
# ---------------------------------------------------------------------------

TOKENS = 1_000_000
RUB_PRICE_1M = 1000.0  # ₽ за 1M токенов
USD_PRICE_1M = 2.0     # $ за 1M токенов

RUB_MODEL = "testprov::rub-model"
USD_MODEL = "testprov::usd-model"

PRICED_MODELS = {
    RUB_MODEL: {
        "input": RUB_PRICE_1M,
        "output": 0.0,
        "provider": "Test",
        "emoji": "",
        "role": "Worker",
        "currency": "RUB",
    },
    USD_MODEL: {
        "input": USD_PRICE_1M,
        "output": 0.0,
        "provider": "Test",
        "emoji": "",
        "role": "Worker",
        "currency": "USD",
    },
}


# ---------------------------------------------------------------------------
# Вспомогательные функции
# ---------------------------------------------------------------------------


def _fresh_stats(started_at: float = 0.0) -> dict:
    """Чистый снимок ``state.stats`` (как в ``RouterState.__init__``)."""
    return {
        "requests": 0,
        "total_input": 0,
        "total_output": 0,
        "total_cost": 0.0,
        "currency": "RUB",
        "usd_rate": 90.0,
        "by_currency": {},
        "usd_equivalent": 0.0,
        "by_provider": {},
        "by_model": {},
        "routed_count": 0,
        "not_routed_count": 0,
        "fallback_count": 0,
        "budget_blocks": 0,
        "started_at": started_at,
    }


def _fresh_usage() -> dict:
    """Чистый ``state.usage`` (как в ``RouterState._load_usage``)."""
    return {
        "period": state._current_period(),
        "base_currency": "RUB",
        "providers": {},
        "total_cost": 0.0,
        "total_cost_usd": 0.0,
        "by_currency": {},
    }


def _log_rub_and_usd() -> None:
    """Пишет в учёт 1M токенов RUB-модели (1000 ₽) и USD-модели (2 $)."""
    router.log_usage(RUB_MODEL, TOKENS, 0)
    router.log_usage(USD_MODEL, TOKENS, 0)


# ---------------------------------------------------------------------------
# Изоляция
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def currency_isolation(tmp_path, monkeypatch):
    """
    Изолирует глобальное состояние на время теста.

    ``PUT /currency`` пишет ``config.yaml`` через ``paths.CONFIG_FILE`` —
    направляем в tmp. ``log_usage`` пишет ``usage.json`` — тоже в tmp.
    ``state.stats`` / ``state.providers`` / ``cfg["currency"]`` / ``cfg["budgets"]``
    — глобальные: снапшот до теста, чистый базис внутри, восстановление после.
    """
    # config.yaml → tmp (валидный YAML: currency/budgets/providers)
    tmp_cfg = tmp_path / "config.yaml"
    tmp_cfg.write_text(
        "currency:\n"
        "  base: RUB\n"
        "  usd_rate: 90.0\n"
        "budgets:\n"
        "  enabled: false\n"
        "  period: monthly\n"
        "  action: warn\n"
        "  providers: {}\n"
        "providers: {}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(paths, "CONFIG_FILE", tmp_cfg)
    monkeypatch.setattr(state, "usage_file", tmp_path / "usage.json")

    orig_currency = copy.deepcopy(cfg.get("currency"))
    orig_budgets = copy.deepcopy(cfg.get("budgets"))
    orig_stats = copy.deepcopy(state.stats)
    orig_usage = copy.deepcopy(getattr(state, "usage", {}))
    orig_providers = copy.deepcopy(state.providers)
    orig_source = getattr(state, "currency_source", None)
    orig_updated = getattr(state, "currency_updated_at", None)
    orig_started = state.stats.get("started_at", 0.0)

    # Чистый базис: RUB / курс 90 / пустые бюджеты и расходы.
    cfg["currency"] = {"base": "RUB", "usd_rate": 90.0}
    cfg["budgets"] = {
        "enabled": False,
        "period": "monthly",
        "action": "warn",
        "providers": {},
    }
    state.stats.clear()
    state.stats.update(_fresh_stats(orig_started))
    state.usage = _fresh_usage()
    state._usage_dirty = False
    state._last_usage_flush = 0.0
    state.currency_source = "manual"
    state.currency_updated_at = None

    yield

    cfg["currency"] = orig_currency
    cfg["budgets"] = orig_budgets
    state.stats.clear()
    state.stats.update(orig_stats)
    state.usage = orig_usage
    state.providers.clear()
    state.providers.update(orig_providers)
    state.currency_source = orig_source
    state.currency_updated_at = orig_updated


@pytest.fixture
def priced_models():
    """Добавляет тестовые цены в ``PRICES`` (RUB-модель и USD-модель)."""
    for key, value in PRICED_MODELS.items():
        router.PRICES[key] = dict(value)
    yield
    for key in PRICED_MODELS:
        router.PRICES.pop(key, None)


# ---------------------------------------------------------------------------
# 1. PUT /currency {base}
# ---------------------------------------------------------------------------


class TestPutCurrencyBase:
    """Переключение базы, конвертация лимитов, валидация."""

    async def test_rub_to_usd_converts_budgets(self, client):
        cfg["currency"] = {"base": "RUB", "usd_rate": 90.0}
        cfg["budgets"]["providers"] = {"routerai": 900.0, "openrouter": 180.0}

        resp = await client.put("/currency", json={"base": "USD"})

        assert resp.status_code == 200
        data = resp.json()
        assert data["base"] == "USD"
        assert data["budgets_converted"] is True
        # Лимиты поделены на usd_rate.
        assert cfg["budgets"]["providers"]["routerai"] == pytest.approx(10.0)
        assert cfg["budgets"]["providers"]["openrouter"] == pytest.approx(2.0)

    async def test_base_roundtrip_restores_limits(self, client):
        cfg["currency"] = {"base": "RUB", "usd_rate": 90.0}
        cfg["budgets"]["providers"] = {"routerai": 900.0, "openrouter": 180.0}

        await client.put("/currency", json={"base": "USD"})
        resp = await client.put("/currency", json={"base": "RUB"})

        assert resp.status_code == 200
        assert resp.json()["base"] == "RUB"
        # Обратно к исходным — с точностью до копеек.
        assert cfg["budgets"]["providers"]["routerai"] == pytest.approx(900.0, abs=0.01)
        assert cfg["budgets"]["providers"]["openrouter"] == pytest.approx(180.0, abs=0.01)

    async def test_conversion_keeps_precision(self, client):
        cfg["currency"] = {"base": "RUB", "usd_rate": 90.0}
        cfg["budgets"]["providers"] = {"routerai": 1000.0}

        await client.put("/currency", json={"base": "USD"})

        # 1000 / 90 = 11.111111… → 11.111111 (6 знаков, а не 2).
        assert cfg["budgets"]["providers"]["routerai"] == pytest.approx(11.111111)

    async def test_budget_roundtrip_is_lossless(self, client):
        cfg["currency"] = {"base": "RUB", "usd_rate": 83.0415}
        cfg["budgets"]["providers"] = {"routerai": 300.0}

        await client.put("/currency", json={"base": "USD"})
        await client.put("/currency", json={"base": "RUB"})

        # Регресс: при округлении до 2 знаков round-trip терял 0.22 ₽
        # (300 → 3.61 → 299.78). С 6 знаками лимит возвращается к 300.
        assert cfg["budgets"]["providers"]["routerai"] == pytest.approx(300.0, abs=1e-3)

    async def test_rejects_unknown_base(self, client):
        resp = await client.put("/currency", json={"base": "EUR"})
        assert resp.status_code == 400

    async def test_rejects_zero_usd_rate(self, client):
        resp = await client.put("/currency", json={"usd_rate": 0})
        assert resp.status_code == 400

    async def test_rejects_empty_body(self, client):
        resp = await client.put("/currency", json={})
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# 2. Display-суммы (главное)
# ---------------------------------------------------------------------------


class TestDisplaySums:
    """История в нативных корзинах; база и курс влияют только на отображение."""

    def test_total_cost_in_rub_base(self, priced_models):
        rate = 90.0
        cfg["currency"] = {"base": "RUB", "usd_rate": rate}

        _log_rub_and_usd()

        # 1000 ₽ + 2 $ * 90 = 1180 ₽
        assert state.stats["total_cost"] == pytest.approx(
            RUB_PRICE_1M + USD_PRICE_1M * rate
        )
        # Нативные корзины — в валюте записи.
        assert state.stats["by_currency"]["RUB"] == pytest.approx(RUB_PRICE_1M)
        assert state.stats["by_currency"]["USD"] == pytest.approx(USD_PRICE_1M)

    async def test_rate_change_keeps_ruble_and_rescales_usd(
        self, client, priced_models
    ):
        rate1 = 90.0
        rate2 = 100.0
        cfg["currency"] = {"base": "RUB", "usd_rate": rate1}
        _log_rub_and_usd()

        assert state.stats["total_cost"] == pytest.approx(
            RUB_PRICE_1M + USD_PRICE_1M * rate1
        )
        usd_eq_before = state.stats["usd_equivalent"]

        # Меняем только курс, база прежняя.
        resp = await client.put("/currency", json={"usd_rate": rate2})
        assert resp.status_code == 200
        assert resp.json()["base"] == "RUB"

        # Рублёвая часть осталась ровно 1000, долларовая пересчитана по новому курсу.
        rub_part = state.stats["by_currency"]["RUB"]
        assert rub_part == pytest.approx(RUB_PRICE_1M)
        assert state.stats["total_cost"] - rub_part == pytest.approx(
            USD_PRICE_1M * rate2
        )
        assert state.stats["total_cost"] == pytest.approx(
            RUB_PRICE_1M + USD_PRICE_1M * rate2
        )
        # Канонический USD-эквивалент не зависит от курса отображения.
        assert state.stats["usd_equivalent"] == pytest.approx(usd_eq_before)

    async def test_base_roundtrip_returns_original_total(self, client, priced_models):
        rate = 90.0
        cfg["currency"] = {"base": "RUB", "usd_rate": rate}
        _log_rub_and_usd()

        original_total = state.stats["total_cost"]
        usd_eq_before = state.stats["usd_equivalent"]

        await client.put("/currency", json={"base": "USD"})
        assert state.stats["currency"] == "USD"
        assert state.stats["total_cost"] == pytest.approx(
            RUB_PRICE_1M / rate + USD_PRICE_1M
        )

        await client.put("/currency", json={"base": "RUB"})
        assert state.stats["currency"] == "RUB"

        # Вернулись к исходному итогу (float, pytest.approx).
        assert state.stats["total_cost"] == pytest.approx(original_total)
        assert state.stats["usd_equivalent"] == pytest.approx(usd_eq_before)


# ---------------------------------------------------------------------------
# 3. Бюджеты
# ---------------------------------------------------------------------------


class TestBudgets:
    """``GET /budgets`` в текущей базе: limit / spent / remaining / percent."""

    async def test_budgets_in_rub_base(self, client, priced_models):
        cfg["currency"] = {"base": "RUB", "usd_rate": 90.0}
        cfg["budgets"] = {
            "enabled": True,
            "period": "monthly",
            "action": "warn",
            "providers": {"testprov": 900.0},
        }
        router.log_usage(RUB_MODEL, TOKENS, 0)  # потрачено 1000 ₽

        resp = await client.get("/budgets")
        assert resp.status_code == 200
        data = resp.json()
        assert data["base_currency"] == "RUB"
        p = data["providers"]["testprov"]
        assert p["limit"] == pytest.approx(900.0)
        assert p["spent"] == pytest.approx(1000.0)
        assert p["remaining"] == pytest.approx(-100.0)
        assert p["percent"] == pytest.approx(1000.0 / 900.0 * 100.0)

    async def test_budgets_follow_base_change(self, client, priced_models):
        cfg["currency"] = {"base": "RUB", "usd_rate": 90.0}
        cfg["budgets"] = {
            "enabled": True,
            "period": "monthly",
            "action": "warn",
            "providers": {"testprov": 900.0},
        }
        router.log_usage(RUB_MODEL, TOKENS, 0)  # потрачено 1000 ₽

        await client.put("/currency", json={"base": "USD"})

        resp = await client.get("/budgets")
        data = resp.json()
        assert data["base_currency"] == "USD"
        p = data["providers"]["testprov"]
        # Лимит сконвертирован: 900 ₽ / 90 = 10 $.
        assert p["limit"] == pytest.approx(10.0)
        # Расход показан в долларах: 1000 ₽ / 90.
        assert p["spent"] == pytest.approx(1000.0 / 90.0)
        assert p["remaining"] == pytest.approx(10.0 - 1000.0 / 90.0)
        assert p["percent"] == pytest.approx((1000.0 / 90.0) / 10.0 * 100.0)


# ---------------------------------------------------------------------------
# 4. Миграция старого usage.json
# ---------------------------------------------------------------------------


class TestUsageMigration:
    """Старый формат (без ``by_currency`` / ``usd``) не теряет суммы."""

    def test_old_format_gets_buckets_and_usd(self):
        rate = 90.0
        cfg["currency"] = {"base": "RUB", "usd_rate": rate}
        old = {
            "period": state._current_period(),
            "base_currency": "RUB",
            "providers": {
                "routerai": {
                    "cost": 500.0,
                    "requests": 2,
                    "input": 10,
                    "output": 20,
                },
            },
            "total_cost": 500.0,
        }
        state.usage_file.write_text(json.dumps(old), encoding="utf-8")
        state.stats["by_provider"] = {}
        state.usage = _fresh_usage()

        state._load_usage()

        usage = state.usage
        # native-корзины появились (суммы хранились в старой базе).
        assert usage["by_currency"]["RUB"] == pytest.approx(500.0)
        assert usage["providers"]["routerai"]["by_currency"]["RUB"] == pytest.approx(
            500.0
        )
        # USD-канон восстановлен из старой базы.
        assert usage["providers"]["routerai"]["usd"] == pytest.approx(500.0 / rate)
        assert usage["total_cost_usd"] == pytest.approx(500.0 / rate)
        # total_cost не потерян.
        assert usage["total_cost"] == pytest.approx(500.0)


# ---------------------------------------------------------------------------
# 5. /health
# ---------------------------------------------------------------------------


class TestHealth:
    """``cost`` в текущей базе, ``currency`` == base."""

    async def test_health_cost_in_current_base(self, client, priced_models):
        rate = 90.0
        cfg["currency"] = {"base": "RUB", "usd_rate": rate}
        _log_rub_and_usd()

        resp = await client.get("/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["currency"] == "RUB"
        # cost форматируется до 4 знаков — сверяем с допуском.
        assert float(data["cost"]) == pytest.approx(
            RUB_PRICE_1M + USD_PRICE_1M * rate, abs=1e-3
        )

    async def test_health_follows_base_change(self, client, priced_models):
        rate = 90.0
        cfg["currency"] = {"base": "RUB", "usd_rate": rate}
        _log_rub_and_usd()

        await client.put("/currency", json={"base": "USD"})

        resp = await client.get("/health")
        data = resp.json()
        assert data["currency"] == "USD"
        assert float(data["cost"]) == pytest.approx(
            RUB_PRICE_1M / rate + USD_PRICE_1M, abs=1e-3
        )
