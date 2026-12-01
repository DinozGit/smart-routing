from __future__ import annotations

from typing import Dict

import yaml
from dotenv import load_dotenv

from app import paths

# ============================================================
# 🌍 ЗАГРУЗКА .env (API-ключи)
# ============================================================
load_dotenv(paths.env_file())

# ============================================================
# 📦 ЗАГРУЗКА КОНФИГУРАЦИИ
# ============================================================
with open(paths.CONFIG_FILE, "r", encoding="utf-8") as f:
    cfg = yaml.safe_load(f)

# ============================================================
# 🚫 КОНСТАНТЫ ИЗ КОНФИГА
# ============================================================
BLACKLIST = set(cfg.get("api_blacklist", []))

# A4: дефолтный max_tokens для роли, когда клиент его не прислал.
# Итоговый effective = min(cap, DEFAULT_MAX_TOKENS), где cap = 60% контекста.
DEFAULT_MAX_TOKENS = 16384

# Строим PRICES из config.yaml
PRICES = {}
for model_name, model_cfg in cfg.get("models", {}).items():
    # Запись только с метаданными (без input_price/output_price) пропускаем —
    # цена будет браться из живого каталога провайдера при Sync.
    if "input_price" not in model_cfg or "output_price" not in model_cfg:
        continue
    PRICES[model_name] = {
        "input": model_cfg["input_price"],
        "output": model_cfg["output_price"],
        "provider": model_cfg.get("provider", "Unknown"),
        "emoji": model_cfg.get("emoji", "\U0001f916"),
        "role": model_cfg.get("role", "Worker"),
        "currency": model_cfg.get("currency", "RUB"),
    }

# ============================================================
# 🎭 РОЛИ (Coordinator / Worker / Worker Img)
# ============================================================
# Загружаем роли из config.yaml
ROLES_CFG = cfg.get("roles", {})

# Обратный маппинг: agent_name → role_name
# Строится из config: для каждой роли берём список её агентов
AGENT_TO_ROLE: Dict[str, str] = {}
for role_name, role_cfg in ROLES_CFG.items():
    for agent in role_cfg.get("agents", []):
        AGENT_TO_ROLE[agent] = role_name


def get_role_for_agent(agent: str) -> str | None:
    """Возвращает имя роли для агента или None."""
    return AGENT_TO_ROLE.get(agent)


def get_role_config(role_name: str) -> dict:
    """Возвращает конфиг роли или пустой dict если роли нет."""
    return ROLES_CFG.get(role_name, {})
