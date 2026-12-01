"""
Phase 9 — хотфиксы спринта 8, волна 0.

B7: холодный старт без ``routing.json``.

``RouterState._init_default_config`` раньше брал дефолты ролей из глобального
``state``. На первом запуске (файла ``routing.json`` нет) глобальный ``state``
ещё не создан — импорт падал с ``NameError``. Теперь дефолты берутся из
``config.yaml`` (``ROLES_CFG`` через ``get_role_config``).

Тест эмулирует первый запуск в изолированной копии проекта: копируем
``app/``, ``router.py`` и ``config.yaml``, но НЕ копируем ``routing.json``,
``data/``, ``models_cache.json`` и ``.env``. Затем импортируем ``router``
в subprocess (по образцу ``tests/phase5/test_config_prices.py``).
"""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from app import paths

PROJECT_ROOT = paths.PROJECT_ROOT

ROLE_NAMES = ("coordinator", "worker_default", "worker_img")


def _prepare_first_run(dest: Path) -> None:
    """
    Копирует минимальный набор файлов, достаточный для ``import router``.

    ``app/`` нужен, потому что ``router.py`` — фасад над пакетом.
    ``data/`` создаётся самим роутером при импорте, поэтому не копируем.
    """
    shutil.copytree(
        PROJECT_ROOT / "app",
        dest / "app",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    shutil.copy(PROJECT_ROOT / "router.py", dest / "router.py")
    shutil.copy(PROJECT_ROOT / "config.yaml", dest / "config.yaml")


@pytest.fixture(scope="module")
def cold_start(tmp_path_factory):
    """
    Готовит копию проекта без routing.json и один раз импортирует роутер.

    Возвращает ``(project_dir, completed_process)``. Subprocess запускается
    один раз на модуль — импорт занимает ~1–2 с, поэтому оба теста делят
    результат.
    """
    dest = tmp_path_factory.mktemp("cold_start")
    _prepare_first_run(dest)

    # Исходное состояние первого запуска: генерируемых файлов ещё нет.
    assert not (dest / "routing.json").exists()
    assert not (dest / "data").exists()
    assert not (dest / "models_cache.json").exists()
    assert not (dest / ".env").exists()

    proc = subprocess.run(
        [sys.executable, "-c", "import router"],
        cwd=dest,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    return dest, proc


class TestColdStartWithoutRoutingJson:
    """B7: импорт без routing.json не падает и создаёт файл с дефолтами."""

    def test_import_succeeds_and_creates_routing_json(self, cold_start):
        """Импорт успешен, routing.json создан в каталоге проекта."""
        dest, proc = cold_start

        assert proc.returncode == 0, (
            "Холодный старт без routing.json упал (B7):\n"
            f"{proc.stderr}"
        )
        assert (dest / "routing.json").exists(), (
            "routing.json не создан при холодном старте"
        )

    def test_role_models_match_config_yaml_defaults(self, cold_start):
        """role_models в созданном routing.json — дефолты из config.yaml."""
        dest, proc = cold_start
        assert proc.returncode == 0, f"Импорт упал:\n{proc.stderr}"

        created = json.loads((dest / "routing.json").read_text(encoding="utf-8"))
        config = yaml.safe_load((dest / "config.yaml").read_text(encoding="utf-8"))

        role_models = created.get("role_models", {})
        for role in ROLE_NAMES:
            expected = config["roles"][role]["default_model"]
            assert role_models.get(role) == expected, (
                f"{role}: ожидался дефолт из config.yaml {expected!r}, "
                f"получено {role_models.get(role)!r}"
            )
            assert isinstance(role_models[role], str)
            assert role_models[role].strip(), f"{role}: пустая модель роли"
