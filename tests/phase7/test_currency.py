"""Phase 7 — курс валют: GET/PUT /currency, POST /currency/refresh."""

import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import router


class TestCurrencyEndpoints:
    async def test_get_currency(self, client):
        router.cfg["currency"] = {"base": "RUB", "usd_rate": 91.5}
        resp = await client.get("/currency")
        assert resp.status_code == 200
        data = resp.json()
        assert data["base"] == "RUB"
        assert data["usd_rate"] == 91.5

    async def test_put_currency_updates_cfg_and_stats(self, client):
        resp = await client.put("/currency", json={"usd_rate": 100.0})
        assert resp.status_code == 200
        assert resp.json()["usd_rate"] == 100.0
        assert router.cfg["currency"]["usd_rate"] == 100.0
        assert router.state.stats["usd_rate"] == 100.0

    async def test_put_currency_rejects_non_positive(self, client):
        resp = await client.put("/currency", json={"usd_rate": 0})
        assert resp.status_code == 400

    async def test_put_currency_tracks_source_and_time(self, client):
        await client.put("/currency", json={"usd_rate": 77.0})
        data = (await client.get("/currency")).json()
        assert data["source"] == "manual"
        assert data["updated_at"] is not None


class TestCurrencyRefresh:
    async def test_refresh_success(self, client, monkeypatch):
        class FakeResp:
            def raise_for_status(self):
                pass

            def json(self):
                return {"Valute": {"USD": {"Value": 95.5}}}

        class FakeClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def get(self, url):
                return FakeResp()

        monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
        resp = await client.post("/currency/refresh")
        assert resp.status_code == 200
        assert resp.json()["usd_rate"] == 95.5
        assert router.cfg["currency"]["usd_rate"] == 95.5

    async def test_refresh_failure_keeps_old_rate(self, client, monkeypatch):
        router.cfg["currency"]["usd_rate"] = 88.0

        class FakeClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def get(self, url):
                raise RuntimeError("network down")

        monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
        resp = await client.post("/currency/refresh")
        assert resp.status_code == 502
        assert router.cfg["currency"]["usd_rate"] == 88.0
