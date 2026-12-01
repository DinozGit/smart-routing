"""Phase 7 — цепочки fallback: D1 (пустая цепочка), /roles/{name}/chain, warnings."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import router
from helpers import install_catalog, install_providers


class TestEmptyChain:
    """D1: явная пустая цепочка = «без fallback» (не авто-правило)."""

    def test_empty_list_means_no_fallback(self):
        router.state.config["role_fallbacks"] = {"coordinator": []}
        assert router.get_role_fallback_models("coordinator") == []

    def test_empty_string_means_no_fallback(self):
        router.state.config["role_fallbacks"] = {"coordinator": ""}
        assert router.get_role_fallback_models("coordinator") == []


class TestRoleChainEndpoint:
    async def test_chain_endpoint_returns_effective_chain(self, client):
        install_catalog(
            [
                ("routerai", "m", 1000, 10.0, 20.0, "RUB", True),
                ("openrouter", "m", 1000, 1.0, 2.0, "USD", True),
            ]
        )
        install_providers({"routerai": {}, "openrouter": {}})
        router.state.config["role_models"] = {"coordinator": "routerai::m"}
        router.state.config["role_fallbacks"] = {"coordinator": ["openrouter::m"]}

        resp = await client.get("/roles/coordinator/chain")
        assert resp.status_code == 200
        data = resp.json()
        assert [c["spec"] for c in data["chain"]] == [
            "routerai::m",
            "openrouter::m",
        ]
        assert data["chain"][1]["currency"] == "USD"
        assert data["chain"][1]["supports_images"] is True

    async def test_chain_endpoint_empty_fallback(self, client):
        install_catalog([("routerai", "m", 1000, 10.0, 20.0, "RUB", True)])
        install_providers({"routerai": {}})
        router.state.config["role_models"] = {"coordinator": "routerai::m"}
        router.state.config["role_fallbacks"] = {"coordinator": []}

        resp = await client.get("/roles/coordinator/chain")
        assert resp.status_code == 200
        assert [c["spec"] for c in resp.json()["chain"]] == ["routerai::m"]


class TestConfigWarnings:
    async def test_unknown_model_warning(self, client):
        install_catalog([("routerai", "m", 1000, 10.0, 20.0, "RUB", True)])
        install_providers({"routerai": {}})
        resp = await client.post(
            "/config", json={"role_fallbacks": {"coordinator": ["routerai::nope"]}}
        )
        assert resp.status_code == 200
        assert any("не найдена в каталоге" in w for w in resp.json()["warnings"])

    async def test_duplicate_primary_warning(self, client):
        install_catalog([("routerai", "m", 1000, 10.0, 20.0, "RUB", True)])
        install_providers({"routerai": {}})
        router.state.config["role_models"] = {"coordinator": "routerai::m"}
        resp = await client.post(
            "/config", json={"role_fallbacks": {"coordinator": ["routerai::m"]}}
        )
        assert resp.status_code == 200
        assert any("дублирует primary" in w for w in resp.json()["warnings"])

    async def test_disabled_provider_warning(self, client):
        install_catalog([("routerai", "m", 1000, 10.0, 20.0, "RUB", True)])
        install_providers({"routerai": {"enabled": False}})
        resp = await client.post(
            "/config", json={"role_fallbacks": {"coordinator": ["routerai::m"]}}
        )
        assert resp.status_code == 200
        assert any("выключен" in w for w in resp.json()["warnings"])

    async def test_missing_key_warning(self, client, monkeypatch):
        install_catalog([("routerai", "m", 1000, 10.0, 20.0, "RUB", True)])
        install_providers({"routerai": {"api_key_env": "PHASE7_MISSING_KEY"}})
        monkeypatch.delenv("PHASE7_MISSING_KEY", raising=False)
        resp = await client.post(
            "/config", json={"role_fallbacks": {"coordinator": ["routerai::m"]}}
        )
        assert resp.status_code == 200
        assert any("нет ключа" in w for w in resp.json()["warnings"])

    async def test_worker_img_vision_warning(self, client):
        install_catalog([("routerai", "noimg", 1000, 10.0, 20.0, "RUB", False)])
        install_providers({"routerai": {}})
        resp = await client.post(
            "/config", json={"role_fallbacks": {"worker_img": ["routerai::noimg"]}}
        )
        assert resp.status_code == 200
        assert any(
            "не поддерживает изображения" in w for w in resp.json()["warnings"]
        )
