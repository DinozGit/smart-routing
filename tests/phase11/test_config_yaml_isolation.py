"""
Phase 11 — изоляция `config.yaml` от тестов эндпоинтов.

`state.save_config_yaml()` → `RouterState._write_config_yaml` пишет
`app.paths.CONFIG_FILE` в момент вызова. Раньше корневой conftest этот путь
не подменял, и тесты, дергающие `PUT /budgets` / `POST /providers` /
`PUT /currency`, переписывали **боевой** `config.yaml`
(`budgets.period` → `total`, `1000` → `1000.0`, менялись кавычки).

Теперь `tests/conftest.py::isolate_config` подменяет `paths.CONFIG_FILE`
на tmp-копию. Тест проверяет, что реальный файл не меняется байт-в-байт.
"""

import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from app import paths


async def test_endpoint_save_config_yaml_does_not_touch_real_file(client):
    real_config = paths.PROJECT_ROOT / "config.yaml"
    before = real_config.read_bytes()
    assert before, "реальный config.yaml не должен быть пустым"

    # Изоляция активна: эндпоинт пишет в tmp-копию, а не в проект.
    assert Path(paths.CONFIG_FILE) != real_config

    # POST /providers в конце вызывает save_config_yaml().
    resp = await client.post(
        "/providers",
        json={
            "name": "iso_test",
            "display_name": "Isolation Test",
            "base_url": "https://iso.test/v1/chat/completions",
        },
    )
    assert resp.status_code == 200, resp.text

    # Запись действительно произошла — но в tmp-файл.
    written = yaml.safe_load(
        Path(paths.CONFIG_FILE).read_text(encoding="utf-8")
    )
    assert "iso_test" in written["providers"]

    # Реальный config.yaml не изменился ни на байт.
    assert real_config.read_bytes() == before
