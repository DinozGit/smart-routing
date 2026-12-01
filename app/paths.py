from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
STATIC_DIR = PROJECT_ROOT / "app" / "static"
STATIC_DIR.mkdir(parents=True, exist_ok=True)
CONFIG_FILE = PROJECT_ROOT / "config.yaml"
ROUTING_FILE = PROJECT_ROOT / "routing.json"
MODELS_CACHE_FILE = DATA_DIR / "models_cache.json"
USAGE_FILE = DATA_DIR / "usage.json"
ENV_FILE = PROJECT_ROOT / ".env"


def env_file() -> Path:
    return ENV_FILE
