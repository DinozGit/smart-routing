"""Phase 7 — бюджеты по провайдеру: статистика, эндпоинты, enforcement, персистентность."""

import json
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import router
from app import proxy
from helpers import install_catalog, install_providers


def _fresh_usage():
    return {
        "period": router.state._current_period(),
        "base_currency": "RUB",
        "providers": {},
        "total_cost": 0.0,
    }


class TestByProviderStats:
    def test_log_usage_tracks_provider_in_base_currency(self):
        install_catalog(
            [("routerai", "unique-x", 1000, 1000.0, 0.0, "RUB", False)]
        )
        router.state.stats["by_provider"] = {}
        router.state.usage = _fresh_usage()

        router.log_usage("routerai::unique-x", 1000, 0)

        bp = router.state.stats["by_provider"]["routerai"]
        assert bp["requests"] == 1
        # 1000 токенов * 1000 ₽/1M = 1.0 ₽
        assert abs(bp["cost"] - 1.0) < 1e-9

    def test_log_usage_persists_to_usage_file(self):
        install_catalog(
            [("routerai", "unique-y", 1000, 1000.0, 0.0, "RUB", False)]
        )
        router.state.stats["by_provider"] = {}
        router.state.usage = _fresh_usage()
        router.state._last_usage_flush = 0.0

        router.log_usage("routerai::unique-y", 1000, 0)

        assert router.state.usage_file.exists()
        data = json.loads(router.state.usage_file.read_text(encoding="utf-8"))
        assert data["providers"]["routerai"]["cost"] > 0


class TestUsagePersistence:
    def test_reload_seeds_by_provider(self):
        install_catalog(
            [("routerai", "unique-z", 1000, 1000.0, 0.0, "RUB", False)]
        )
        router.state.stats["by_provider"] = {}
        router.state.usage = _fresh_usage()
        router.log_usage("routerai::unique-z", 1000, 0)
        router.state._save_usage()

        # имитируем рестарт: сброс in-memory и повторная загрузка
        router.state.stats["by_provider"] = {}
        router.state.usage = _fresh_usage()
        router.state._load_usage()

        assert router.state.stats["by_provider"]["routerai"]["cost"] > 0

    def test_period_rollover_resets(self):
        router.state.usage_file.write_text(
            json.dumps(
                {"period": "1999-01", "providers": {"routerai": {"cost": 5.0}}}
            ),
            encoding="utf-8",
        )
        router.state.stats["by_provider"] = {}
        router.state.usage = _fresh_usage()
        router.state._load_usage()

        assert router.state.usage["providers"] == {}
        assert router.state.stats["by_provider"] == {}


class TestBudgetsEndpoints:
    async def test_get_budgets_shape(self, client):
        router.cfg["budgets"] = {
            "enabled": True,
            "period": "monthly",
            "action": "warn",
            "providers": {"routerai": 100.0},
        }
        router.state.stats["by_provider"] = {
            "routerai": {"cost": 40.0, "requests": 1, "input": 0, "output": 0}
        }
        resp = await client.get("/budgets")
        assert resp.status_code == 200
        d = resp.json()
        assert d["enabled"] is True
        p = d["providers"]["routerai"]
        assert p["limit"] == 100.0
        assert p["spent"] == 40.0
        assert p["exceeded"] is False
        assert abs(p["percent"] - 40.0) < 1e-9

    async def test_put_budgets_sets_and_removes_limit(self, client):
        resp = await client.put(
            "/budgets",
            json={"enabled": True, "action": "block", "providers": {"routerai": 500}},
        )
        assert resp.status_code == 200
        assert router.cfg["budgets"]["providers"]["routerai"] == 500.0
        assert router.cfg["budgets"]["action"] == "block"

        resp2 = await client.put("/budgets", json={"providers": {"routerai": None}})
        assert resp2.status_code == 200
        assert "routerai" not in router.cfg["budgets"]["providers"]


class TestBudgetEnforcement:
    async def test_block_returns_402(self, client, monkeypatch):
        install_catalog([("routerai", "m", 1000, 10.0, 20.0, "RUB", False)])
        install_providers({"routerai": {}})
        monkeypatch.setenv("ROUTERAI_KEY", "k")
        router.state.config["cross_provider_fallback_for_explicit"] = False
        router.cfg["budgets"] = {
            "enabled": True,
            "period": "monthly",
            "action": "block",
            "providers": {"routerai": 0.0},
        }
        router.state.stats["by_provider"] = {
            "routerai": {"cost": 1.0, "requests": 1, "input": 0, "output": 0}
        }

        resp = await client.post(
            "/v1/chat/completions",
            json={
                "model": "routerai::m",
                "messages": [{"role": "user", "content": "hi"}],
            },
        )
        assert resp.status_code == 402
        assert router.state.stats["budget_blocks"] >= 1

    async def test_warn_does_not_block(self, client, monkeypatch):
        install_catalog([("routerai", "m", 1000, 10.0, 20.0, "RUB", False)])
        install_providers({"routerai": {}})
        monkeypatch.setenv("ROUTERAI_KEY", "k")
        router.cfg["budgets"] = {
            "enabled": True,
            "period": "monthly",
            "action": "warn",
            "providers": {"routerai": 0.0},
        }
        router.state.stats["by_provider"] = {
            "routerai": {"cost": 1.0, "requests": 1, "input": 0, "output": 0}
        }

        async def fake_post(client_, url, body, headers, label="", attempts=3):
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": "ok"}}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                },
                request=httpx.Request("POST", url),
            )

        monkeypatch.setattr(proxy, "post_with_retry", fake_post)

        resp = await client.post(
            "/v1/chat/completions",
            json={
                "model": "routerai::m",
                "messages": [{"role": "user", "content": "hi"}],
            },
        )
        assert resp.status_code == 200
