"""Phase 7 — кросс-провайдерный failover (D8 + proxy)."""

import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import router
from app import proxy
from helpers import install_catalog, install_providers


def _catalog():
    install_catalog(
        [
            ("routerai", "m", 1000, 10.0, 20.0, "RUB", True),
            ("openrouter", "m", 1000, 1.0, 2.0, "USD", True),
        ]
    )


def _resp(url, status, payload=None):
    return httpx.Response(status, json=payload, request=httpx.Request("POST", url))


class TestExplicitChainFlag:
    """D8: провайдер-fallback для pinned-моделей за флагом."""

    def test_flag_off_single_spec(self):
        _catalog()
        router.state.config["cross_provider_fallback_for_explicit"] = False
        assert router._build_fallback_chain("routerai::m", "") == ["routerai::m"]

    def test_flag_on_adds_same_model_other_provider(self):
        _catalog()
        router.state.config["cross_provider_fallback_for_explicit"] = True
        assert router._build_fallback_chain("routerai::m", "") == [
            "routerai::m",
            "openrouter::m",
        ]

    def test_flag_on_ignores_missing_model(self):
        install_catalog([("routerai", "only-here", 1000, 1.0, 1.0, "RUB", False)])
        router.state.config["cross_provider_fallback_for_explicit"] = True
        assert router._build_fallback_chain("routerai::only-here", "") == [
            "routerai::only-here"
        ]


class TestCrossProviderFailover:
    async def test_503_falls_back_to_openrouter(self, client, monkeypatch):
        _catalog()
        install_providers({"routerai": {}, "openrouter": {}})
        monkeypatch.setenv("ROUTERAI_KEY", "k1")
        monkeypatch.setenv("OPENROUTER_KEY", "k2")
        router.state.config["cross_provider_fallback_for_explicit"] = True

        async def fake_post(client_, url, body, headers, label="", attempts=3):
            if "routerai" in url:
                r = _resp(url, 503)
                raise httpx.HTTPStatusError("503", request=r.request, response=r)
            return _resp(
                url,
                200,
                {
                    "choices": [{"message": {"content": "ok"}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                },
            )

        monkeypatch.setattr(proxy, "post_with_retry", fake_post)

        resp = await client.post(
            "/v1/chat/completions",
            json={
                "model": "routerai::m",
                "messages": [{"role": "user", "content": "hi"}],
                "stream": False,
            },
        )
        assert resp.status_code == 200
        assert "openrouter::m" in router.state.stats["by_model"]

    async def test_4xx_does_not_fall_back(self, client, monkeypatch):
        _catalog()
        install_providers({"routerai": {}, "openrouter": {}})
        monkeypatch.setenv("ROUTERAI_KEY", "k1")
        monkeypatch.setenv("OPENROUTER_KEY", "k2")
        router.state.config["cross_provider_fallback_for_explicit"] = True

        async def fake_post(client_, url, body, headers, label="", attempts=3):
            r = _resp(url, 400)
            raise httpx.HTTPStatusError("400", request=r.request, response=r)

        monkeypatch.setattr(proxy, "post_with_retry", fake_post)

        resp = await client.post(
            "/v1/chat/completions",
            json={
                "model": "routerai::m",
                "messages": [{"role": "user", "content": "hi"}],
            },
        )
        assert resp.status_code == 400
        assert "openrouter::m" not in router.state.stats["by_model"]
