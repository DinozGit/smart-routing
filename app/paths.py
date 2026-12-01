from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "data"
STATIC_DIR = PROJECT_ROOT / "app" / "static"
STATIC_DIR.mkdir(parents=True, exist_ok=True)
CONFIG_FILE = PROJECT_ROOT / "config.yaml"
ROUTING_FILE = PROJECT_ROOT / "routing.json"
MODELS_CACHE_FILE = PROJECT_ROOT / "models_cache.json"   # волна 3 → DATA_DIR
USAGE_FILE = PROJECT_ROOT / "usage.json"                 # волна 3 → DATA_DIR
ENV_FILE = PROJECT_ROOT / ".env"


def env_file() -> Path:
    return ENV_FILE
