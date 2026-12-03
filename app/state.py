from __future__ import annotations

import asyncio
import json
import os
import ssl
import time
from pathlib import Path
from typing import Dict

import httpx
import yaml

# ============================================================
# 📦 ЗАВИСИМОСТИ — только «вниз» по графу импортов
# ============================================================
# Порядок импорта задаёт порядок побочных эффектов:
# пути (mkdir) → config.yaml → транспорт → state.
from app import paths
from app.config import cfg, get_role_config
from app.config_io import render_config_text
from app import runtime
from app.logging_setup import logger


def _usd_display_factor(base: str | None = None) -> float:
    """
    Сколько единиц базовой валюты стоит 1 USD — множитель для отображения.

    Канонический учёт ведётся в USD; производные поля (``total_cost``,
    ``cost``, ``cost_base``) считаются как ``usd * _usd_display_factor()``.
    Не зависит от ``_to_base_factor`` из ``app.usage``: та возвращает
    единицы базы за 1 единицу конкретной валюты цены.
    """
    currency_cfg = cfg.get("currency", {}) or {}
    if base is None:
        base = currency_cfg.get("base", "RUB")
    if base == "USD":
        return 1.0
    if base == "RUB":
        return float(currency_cfg.get("usd_rate", 90.0))
    rates = currency_cfg.get("rates", {}) or {}
    if base in rates:
        return float(rates[base])
    logger.warning(
        f"\u26a0\ufe0f Неизвестная базовая валюта '{base}', используется usd_rate"
    )
    return float(currency_cfg.get("usd_rate", 90.0))


def display_from_native(
    buckets: dict[str, float] | None, base: str | None = None
) -> float:
    """
    Пересчитывает native-корзины ``{валюта: сумма}`` в базовую валюту.

    Нативные суммы не зависят от курса задним числом: рублёвая трата
    остаётся рублёвой при любом изменении ``usd_rate``, а долларовая
    пересчитывается по текущему курсу. ``NONE`` (бесплатные модели)
    вклада не даёт.
    """
    if not isinstance(buckets, dict) or not buckets:
        return 0.0
    currency_cfg = cfg.get("currency", {}) or {}
    if base is None:
        base = currency_cfg.get("base", "RUB")
    usd_rate = float(currency_cfg.get("usd_rate", 90.0)) or 1.0
    rates = currency_cfg.get("rates", {}) or {}

    def _rub_per_unit(cur: str) -> float | None:
        """Сколько RUB стоит 1 единица валюты (None — неизвестная)."""
        if cur == "RUB":
            return 1.0
        if cur == "USD":
            return usd_rate
        if cur in rates:
            return float(rates[cur])
        return None

    def _factor(cur: str) -> float:
        """Сколько единиц базы стоит 1 единица валюты."""
        if cur == "NONE":
            return 0.0
        if cur == base:
            return 1.0
        cur_rub = _rub_per_unit(cur)
        base_rub = _rub_per_unit(base)
        if cur_rub is None or base_rub is None:
            unknown = cur if cur_rub is None else base
            logger.warning(
                f"\u26a0\ufe0f Неизвестная валюта '{unknown}' в native-корзине, вклад 0"
            )
            return 0.0
        return cur_rub / base_rub

    total = 0.0
    for cur, amount in buckets.items():
        try:
            value = float(amount)
        except (TypeError, ValueError):
            continue
        total += value * _factor(str(cur))
    return total


def get_role_default_model(role_name: str) -> str | None:
    """
    Возвращает default_model роли.
    Приоритет: routing.json → config.yaml.
    """
    # 1. Сначала смотрим в runtime-конфиге (routing.json)
    role_models = state.config.get("role_models", {})
    if role_name in role_models and role_models[role_name] != "auto":
        return role_models[role_name]
    # 2. Fallback в config.yaml
    role = get_role_config(role_name)
    return role.get("default_model")


def get_role_fallback_models(role_name: str) -> list[str]:
    """
    Возвращает цепочку fallback-моделей для роли.
    Приоритет:
    1. role_fallbacks из runtime-конфига (routing.json):
       строка → [s]; список → отфильтрованный список строк; иное → []
    2. fallback_model из config.yaml → [value]
    3. Автоматическое правило:
      coordinator    -> worker_default.default_model
      worker_default -> coordinator.default_model
      worker_img     -> worker_default.default_model
    4. []
    """
    # 1. role_fallbacks из routing.json
    role_fallbacks = state.config.get("role_fallbacks", {})
    if role_name in role_fallbacks:
        value = role_fallbacks[role_name]
        if isinstance(value, str):
            if value.strip():
                return [value]
            return []  # пустая строка — без fallback
        elif isinstance(value, list):
            filtered = [
                x for x in value if isinstance(x, str) and x.strip()
            ]
            if filtered:
                # Дедуп с сохранением порядка (цепочка без повторов)
                seen = set()
                deduped = []
                for x in filtered:
                    if x not in seen:
                        seen.add(x)
                        deduped.append(x)
                return deduped
            return []  # пустой список — без fallback

    # 2. fallback_model из config.yaml
    role = get_role_config(role_name)
    explicit = role.get("fallback_model")
    if explicit:
        return [explicit]

    # 3. Автоматическое правило
    auto_map = {
        "coordinator": "worker_default",
        "worker_default": "coordinator",
        "worker_img": "worker_default",
    }
    fallback_role = auto_map.get(role_name)
    if fallback_role:
        model = get_role_default_model(fallback_role)
        if model:
            return [model]
    return []


def get_role_fallback_model(role_name: str) -> str | None:
    """BC-обёртка: первая модель цепочки fallback или None."""
    models = get_role_fallback_models(role_name)
    return models[0] if models else None


def _build_fallback_chain(spec: str, role: str) -> list[str]:
    """
    Строит цепочку [spec] + fallback'и роли (единое для streaming/non-streaming).
    Дубликаты и совпадение с spec отбрасываются, порядок сохраняется.
    При role == "" → [spec] (+ кросс-провайдерные дубли при флаге D8).
    """
    chain = [spec]
    for fb in (get_role_fallback_models(role) if role else []):
        if fb and fb not in chain:
            chain.append(fb)
    if not role and state.config.get("cross_provider_fallback_for_explicit", False):
        if "::" in spec:
            prov, mid = spec.split("::", 1)
            for p_name, model_ids in state.models_by_provider.items():
                if p_name != prov and mid in model_ids:
                    fb = p_name + "::" + mid
                    if fb not in chain:
                        chain.append(fb)
    return chain


class RouterState:
    def __init__(self):
        self.config_file = paths.ROUTING_FILE
        self.models_cache_file = paths.MODELS_CACHE_FILE
        # ЕДИНСТВЕННЫЙ источник runtime-конфига — routing.json
        self.config = {}
        self.stats = {
            "requests": 0,
            "total_input": 0,
            "total_output": 0,
            "total_cost": 0.0,
            "currency": cfg.get("currency", {}).get("base", "RUB"),
            "usd_rate": float(cfg.get("currency", {}).get("usd_rate", 90.0)),
            "by_currency": {},
            "usd_equivalent": 0.0,
            "by_provider": {},
            "by_model": {},
            "routed_count": 0,
            "not_routed_count": 0,
            "fallback_count": 0,
            "budget_blocks": 0,
            "started_at": time.time(),
        }
        self.quota = {"last_check": 0, "is_ok": True}
        self.config_lock = asyncio.Lock()  # Защита от конкурентной записи файла
        self.models_lock = asyncio.Lock()  # Защита models_cache.json
        self.usage_file = paths.USAGE_FILE
        self._usage_dirty = False
        self._last_usage_flush = 0.0
        self._load_usage()
        self.currency_source = "manual"
        self.currency_updated_at = None
        # Провайдеры в runtime (из config.yaml)
        self.providers = cfg.get("providers", {})
        self.default_provider = self._determine_active_provider()
        # Кеш моделей из провайдера (составные ключи "provider::model_id")
        self.available_models: Dict[str, dict] = {}  # "provider::model_id" → info
        self.models_by_provider: Dict[str, list[str]] = {}  # provider → [model_id, ...]
        self.provider_last_sync: Dict[str, float] = {}  # provider → timestamp
        self._models_last_sync: float | None = None

        self._load_config()
        self._load_models_cache()

    def _determine_active_provider(self) -> str:
        """Определяет дефолтный провайдер из конфига."""
        for p_name, p_cfg in self.providers.items():
            if p_cfg.get("default", False):
                return p_name
        # Если ничего не default — первый
        first = next(iter(self.providers.keys()), "routerai")
        return first

    def is_provider_enabled(self, provider_name: str) -> bool:
        """Проверяет, включён ли провайдер (по умолчанию True)."""
        p_cfg = self.providers.get(provider_name, {})
        return p_cfg.get("enabled", True)

    def get_provider_url(self, provider_name: str) -> str:
        """Возвращает base_url провайдера."""
        provider = self.providers.get(provider_name, {})
        return provider.get("base_url", "")

    def get_provider_key_env(self, provider_name: str) -> str:
        """Возвращает имя env-переменной с API-ключом провайдера."""
        provider = self.providers.get(provider_name, {})
        return provider.get("api_key_env", "")

    def get_active_provider_url(self) -> str:
        """Возвращает base_url активного провайдера (BC-обёртка)."""
        return self.get_provider_url(self.default_provider)

    def get_active_provider_key_env(self) -> str:
        """Возвращает имя env-переменной с API-ключом (BC-обёртка)."""
        return self.get_provider_key_env(self.default_provider)

    def _load_config(self):
        """
        Загружает runtime-конфиг из routing.json.
        Если файла нет — создаёт его с дефолтами из config.yaml.
        Автоматически мигрирует: добавляет role_tuning если отсутствует.
        """
        migrated = False
        if self.config_file.exists():
            try:
                with open(self.config_file, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                self.config = loaded
                logger.info(f"✅ Загружена конфигурация из {self.config_file}")
            except Exception as e:
                logger.error(f"Ошибка загрузки {self.config_file}: {e}")
                # НЕ перезаписываем файл: сначала сохраняем битую копию,
                # иначе пользователь потеряет настройки ролей безвозвратно.
                self._backup_broken_file(self.config_file)
                self._init_default_config()
                migrated = False
        else:
            self._init_default_config()
            migrated = True

        # Миграция: добавляем role_tuning если отсутствует
        if "role_tuning" not in self.config:
            default_tuning = {
                "coordinator": {
                    "temperature": 0.7,
                    "top_p": 0.9,
                    "presence_penalty": 0.0,
                    "frequency_penalty": 0.0,
                    "system_prompt_prefix": "",
                },
                "worker_default": {
                    "temperature": 0.3,
                    "top_p": 0.9,
                    "presence_penalty": 0.0,
                    "frequency_penalty": 0.0,
                    "system_prompt_prefix": "",
                },
                "worker_img": {
                    "temperature": 0.5,
                    "top_p": 0.9,
                    "presence_penalty": 0.0,
                    "frequency_penalty": 0.0,
                    "system_prompt_prefix": "",
                },
            }
            self.config["role_tuning"] = default_tuning
            logger.info("🔄 Миграция: добавлен role_tuning с дефолтами")
            migrated = True

        if migrated:
            self._sync_write_config(self.config_file, self.config)
            logger.info(f"📝 Сохранён {self.config_file}")

    def _init_default_config(self):
        """Заполняет self.config дефолтами из config.yaml."""
        # Источник — config.yaml (ROLES_CFG), а не глобальный state: на холодном
        # старте state ещё не создан, обращение к нему даёт NameError (B7).
        coord_model = (
            get_role_config("coordinator").get("default_model")
            or "deepseek/deepseek-v4-pro"
        )
        worker_model = (
            get_role_config("worker_default").get("default_model")
            or "deepseek/deepseek-v4-flash"
        )
        img_model = (
            get_role_config("worker_img").get("default_model")
            or "qwen/qwen3-coder-next"
        )
        self.config = {
            "role_models": {
                "coordinator": coord_model,
                "worker_default": worker_model,
                "worker_img": img_model,
            },
            "agent_to_worker_mapping": {
                "database": "auto",
                "tests": "auto",
                "bot": "auto",
                "api": "auto",
                "services": "auto",
                "devops": "auto",
                "frontend": "auto",
                "mobile": "auto",
                "design": "auto",
            },
            "default_worker": worker_model,
            "enable_auto_routing": True,
            "role_tuning": {
                "coordinator": {
                    "temperature": 0.7,
                    "top_p": 0.9,
                    "presence_penalty": 0.0,
                    "frequency_penalty": 0.0,
                    "system_prompt_prefix": "",
                },
                "worker_default": {
                    "temperature": 0.3,
                    "top_p": 0.9,
                    "presence_penalty": 0.0,
                    "frequency_penalty": 0.0,
                    "system_prompt_prefix": "",
                },
                "worker_img": {
                    "temperature": 0.5,
                    "top_p": 0.9,
                    "presence_penalty": 0.0,
                    "frequency_penalty": 0.0,
                    "system_prompt_prefix": "",
                },
            },
        }

    @staticmethod
    def _backup_broken_file(path: Path):
        """Переименовывает битый файл в *.broken — чтобы не потерять данные."""
        try:
            backup = path.with_suffix(path.suffix + ".broken")
            if backup.exists():
                backup.unlink()
            path.replace(backup)
            logger.warning(f"⚠️ Битый конфиг сохранён как {backup.name}")
        except Exception as e:
            logger.error(f"Не удалось сохранить битый конфиг: {e}")

    @staticmethod
    def _atomic_write(path: Path, content: str, newline: str | None = None):
        """
        Атомарная запись файла.

        Пишем во временный файл рядом с целью и переименовываем через os.replace()
        — на Windows/Linux это атомарно. Без этого прерванная запись (Ctrl+C,
        падение, два процесса сразу) оставляла config.yaml/routing.json битыми,
        и роутер стартовал с дефолтами, молча затирая настройки ролей.

        ``newline`` пробрасывается в ``open()``: ``newline=""`` отключает
        трансляцию переводов строк, чтобы сохранить стиль исходного файла
        (config.yaml — LF в репозитории). По умолчанию — прежнее поведение.
        """
        tmp_path = path.with_suffix(path.suffix + ".tmp")
        with open(tmp_path, "w", encoding="utf-8", newline=newline) as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)

    def _load_models_cache(self):
        """Загружает кеш моделей из models_cache.json (v1 или v2)."""
        if not self.models_cache_file.exists():
            self.available_models = {}
            self.models_by_provider = {}
            self.provider_last_sync = {}
            return

        try:
            with open(self.models_cache_file, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            logger.error(f"Ошибка загрузки models_cache.json: {e}")
            self._backup_broken_file(self.models_cache_file)
            self.available_models = {}
            self.models_by_provider = {}
            self.provider_last_sync = {}
            return

        # v2 — новый формат
        if data.get("version") == 2:
            self.available_models = {}
            self.models_by_provider = {}
            self.provider_last_sync = {}
            providers = data.get("providers", {})
            for p_name, p_data in providers.items():
                p_models = p_data.get("models", {})
                model_ids = []
                for mid, minfo in p_models.items():
                    key = f"{p_name}::{mid}"
                    self.available_models[key] = minfo
                    model_ids.append(mid)
                self.models_by_provider[p_name] = model_ids
                self.provider_last_sync[p_name] = p_data.get("last_sync")

            syncs = [v for v in self.provider_last_sync.values() if v is not None]
            self._models_last_sync = max(syncs) if syncs else None
            logger.info(
                f"\U0001f4e6 Загружено {len(self.available_models)} моделей из кеша v2"
            )
            return

        # v1 — миграция
        provider_name = data.get("provider", "routerai")
        models_list = data.get("models", [])
        last_sync = data.get("last_sync")

        self.available_models = {}
        self.models_by_provider = {provider_name: []}
        self.provider_last_sync = {}
        if last_sync:
            self.provider_last_sync[provider_name] = last_sync
        self._models_last_sync = last_sync

        for m in models_list:
            mid = m["id"]
            # Фильтр: только text-выходящие
            out_mod = m.get("output_modalities", ["text"])
            if out_mod != ["text"]:
                continue
            # Проставляем provider и currency
            m["provider"] = provider_name
            m["currency"] = "RUB"  # v1 — только RouterAI
            m["price_source"] = "api"
            key = f"{provider_name}::{mid}"
            self.available_models[key] = m
            self.models_by_provider[provider_name].append(mid)

        logger.warning(
            f"\U0001f4e6 Кеш мигрирован с v1 ({len(self.available_models)} моделей), "
            f"выполните Sync для полной фильтрации"
        )

    def get_model_info(self, model_id: str, provider: str | None = None) -> dict | None:
        """
        Возвращает информацию о модели из кеша.

        Порядок поиска:
        1. Точное совпадение "provider::model_id" (если provider задан)
        2. BC-fallback: плоский ключ model_id (v1-совместимость)
        3. Поиск по всем провайдерам
        """
        # 1. Точный составной ключ
        if provider is not None:
            return self.available_models.get(f"{provider}::{model_id}")

        # 2. BC-fallback: плоский ключ (старые тесты / фикстуры)
        if model_id in self.available_models:
            return self.available_models[model_id]

        # 3. Поиск по всем провайдерам
        candidates = []
        for prov, ids in self.models_by_provider.items():
            if model_id in ids:
                candidates.append(prov)
        if candidates:
            if self.default_provider in candidates:
                return self.available_models.get(
                    f"{self.default_provider}::{model_id}"
                )
            candidates.sort()
            return self.available_models.get(f"{candidates[0]}::{model_id}")

        return None

    def get_all_available_models(self) -> list:
        """Возвращает список всех моделей из кеша."""
        return sorted(
            self.available_models.values(),
            key=lambda m: m.get("name", m["id"]),
        )

    async def sync_models_from_provider(self, provider_name: str | None = None) -> dict:
        """
        Синхронизирует список моделей из API провайдера(ов).

        provider_name=None → синк всех провайдеров (каждый в своём try/except).
        Возвращает:
            {"status": "ok"|"error",
             "results": {provider: {"status": "ok"|"error", "synced": N, "last_sync": ts, "error": str?}},
             "synced": N,      # сумма по успешным
             "last_sync": ts}  # максимум по успешным
        """
        if provider_name is None:
            return await self._sync_all_providers()

        provider = self.providers.get(provider_name, {})
        endpoint = provider.get("models_endpoint", "")
        if not endpoint:
            return {
                "status": "error",
                "results": {
                    provider_name: {
                        "status": "error", "synced": 0, "error": "models_endpoint не настроен"
                    }
                },
                "synced": 0,
                "last_sync": None,
            }

        # Проверка API-ключа
        if provider.get("requires_api_key", True):
            key_env = provider.get("api_key_env", "")
            api_key = os.getenv(key_env, "")
            if not api_key:
                return {
                    "status": "error",
                    "results": {
                        provider_name: {
                            "status": "error", "synced": 0, "error": f"Missing API key: {key_env}"
                        }
                    },
                    "synced": 0,
                    "last_sync": None,
                }

        async with self.models_lock:
            try:
                client = get_provider_client(provider_name)
                # Добавляем Authorization для провайдеров с API-ключом
                req_headers = {}
                key_env = provider.get("api_key_env", "")
                api_key_for_req = os.getenv(key_env, "")
                if api_key_for_req:
                    req_headers["Authorization"] = f"Bearer {api_key_for_req}"
                resp = await client.get(
                    endpoint, timeout=30.0, headers=req_headers or None
                )
                resp.raise_for_status()
                data = resp.json()
            except Exception as e:
                logger.error(f"Ошибка синхронизации моделей с '{provider_name}': {e}")
                return {
                    "status": "error",
                    "results": {
                        provider_name: {
                            "status": "error", "synced": 0, "error": str(e)
                        }
                    },
                    "synced": 0,
                    "last_sync": None,
                }

            pricing_mode = provider.get("pricing_mode", "auto")

            # Определяем формат ответа
            if "models" in data and "data" not in data:
                raw_models = data.get("models", [])
                is_ollama = True
            else:
                raw_models = data.get("data", [])
                is_ollama = False

            parsed = {}
            for m in raw_models:
                try:
                    info = self._parse_model_entry(
                        m, provider_name, pricing_mode, is_ollama
                    )
                    if info:
                        mid = info["id"]
                        key = f"{provider_name}::{mid}"
                        parsed[key] = info
                except Exception as e:
                    logger.warning(
                        f"Ошибка парсинга модели {m.get('id', m.get('name', '?'))}: {e}"
                    )
                    continue

            now = time.time()

            # Удаляем старые модели этого провайдера
            for key in list(self.available_models.keys()):
                if key.startswith(f"{provider_name}::"):
                    del self.available_models[key]

            self.available_models.update(parsed)
            self.models_by_provider[provider_name] = [
                v["id"] for v in parsed.values()
            ]
            self.provider_last_sync[provider_name] = now

            # Обновляем общий last_sync
            syncs = [
                v for v in self.provider_last_sync.values() if v is not None
            ]
            self._models_last_sync = max(syncs) if syncs else now

            # Пишем кеш v2
            cache_data = self._build_v2_cache()
            await asyncio.to_thread(
                self._atomic_write,
                self.models_cache_file,
                json.dumps(cache_data, indent=2, ensure_ascii=False),
            )

            logger.info(
                f"\U0001f504 Синхронизировано {len(parsed)} моделей из '{provider_name}'"
            )
            return {
                "status": "ok",
                "results": {
                    provider_name: {
                        "status": "ok", "synced": len(parsed), "last_sync": now
                    }
                },
                "synced": len(parsed),
                "last_sync": now,
            }

    async def _sync_all_providers(self) -> dict:
        """Синк всех включённых провайдеров, каждый в своём try/except."""
        results = {}
        total_synced = 0
        max_sync = 0
        for p_name in self.providers:
            if not self.is_provider_enabled(p_name):
                logger.info(
                    f"\u23ed\ufe0f Провайдер '{p_name}' выключен \u2014 синк пропущен"
                )
                results[p_name] = {
                    "status": "skipped", "reason": "disabled",
                    "synced": 0, "last_sync": None
                }
                continue
            try:
                result = await self.sync_models_from_provider(p_name)
                results[p_name] = result.get("results", {}).get(p_name, result)
                if result.get("status") != "error":
                    total_synced += result.get("synced", 0)
                    ls = result.get("last_sync", 0)
                    if ls and ls > max_sync:
                        max_sync = ls
            except Exception as e:
                logger.error(f"Ошибка синка провайдера '{p_name}': {e}")
                results[p_name] = {
                    "status": "error", "synced": 0, "error": str(e)
                }

        return {
            "status": "ok",
            "results": results,
            "synced": total_synced,
            "last_sync": max_sync or time.time(),
        }

    @staticmethod
    def parse_pricing(
        pricing: dict | None, pricing_units: dict | None, mode: str
    ) -> tuple[float, float, str]:
        """
        Pricing-адаптер.

        mode: auto | per_token_rub | per_token_usd | free
        Возвращает (input_per_1m, output_per_1m, currency).
        """
        if mode == "free" or not pricing:
            return 0.0, 0.0, "NONE"

        prompt_val = pricing.get("prompt", 0)
        completion_val = pricing.get("completion", 0)

        if mode == "per_token_usd":
            inp = round(float(str(prompt_val)) * 1_000_000, 4)
            out = round(float(str(completion_val)) * 1_000_000, 4)
            return inp, out, "USD"

        if mode == "per_token_rub":
            inp = round(float(prompt_val) * 1_000_000, 4)
            out = round(float(completion_val) * 1_000_000, 4)
            return inp, out, "RUB"

        # auto — определяем по типу prompt
        if prompt_val is None:
            return 0.0, 0.0, "NONE"

        if isinstance(prompt_val, str):
            # OpenRouter: строки в USD
            inp = round(float(prompt_val) * 1_000_000, 4)
            out = round(float(str(completion_val)) * 1_000_000, 4)
            return inp, out, "USD"
        else:
            # RouterAI: числа в RUB
            inp = round(float(prompt_val) * 1_000_000, 4)
            out = round(float(completion_val) * 1_000_000, 4)
            return inp, out, "RUB"

    def _parse_model_entry(
        self, m: dict, provider_name: str, pricing_mode: str, is_ollama: bool
    ) -> dict | None:
        """Парсит одну запись модели из ответа API провайдера."""
        if is_ollama:
            return self._parse_ollama_entry(m, provider_name)

        # OpenAI-совместимый формат (RouterAI, OpenRouter)
        out_mod = m.get("architecture", {}).get("output_modalities", ["text"])
        if out_mod != ["text"]:
            return None

        pricing = m.get("pricing") or {}
        pricing_units = m.get("pricing_units")

        # Фильтр тарификации за токены
        if pricing_mode != "free":
            if pricing_units is not None:
                if (
                    pricing_units.get("prompt") != "token"
                    or pricing_units.get("completion") != "token"
                ):
                    return None
            else:
                # OpenRouter: pricing без pricing_units
                try:
                    float(str(pricing.get("prompt", "")))
                    float(str(pricing.get("completion", "")))
                except (ValueError, TypeError):
                    return None
                if pricing.get("request") is not None and pricing["request"] != 0:
                    return None

        inp_per_1m, out_per_1m, currency = self.parse_pricing(
            pricing, pricing_units, pricing_mode
        )

        input_mods = m.get("architecture", {}).get("input_modalities", ["text"])

        return {
            "id": m["id"],
            "provider": provider_name,
            "created": m.get("created") or 0,
            "name": m.get("name", m["id"]),
            "description": m.get("description", ""),
            "context_length": m.get("context_length", 0),
            "input_price_1m": inp_per_1m,
            "output_price_1m": out_per_1m,
            "currency": currency,
            "price_source": "api",
            "supports_images": "image" in input_mods,
            "input_modalities": input_mods,
            "output_modalities": out_mod,
            "supported_parameters": m.get("supported_parameters", []),
            "pricing_units": pricing_units,
        }

    def _parse_ollama_entry(self, m: dict, provider_name: str) -> dict | None:
        """Парсит запись модели из Ollama /api/tags."""
        caps = m.get("capabilities", [])
        # Отбрасываем эмбеддинги без completion
        if "embedding" in caps and "completion" not in caps:
            return None
        if "completion" not in caps:
            return None

        return {
            "id": m.get("name", m.get("model", "")),
            "provider": provider_name,
            # Ollama не отдаёт дату создания модели — 0 достаточно (каталог подставит last_sync).
            "created": 0,
            "name": m.get("name", m.get("model", "")),
            "description": "",
            "context_length": m.get("details", {}).get("context_length", 0),
            "input_price_1m": 0.0,
            "output_price_1m": 0.0,
            "currency": "NONE",
            "price_source": "api",
            "supports_images": "vision" in caps,
            "input_modalities": ["text"],
            "output_modalities": ["text"],
            "supported_parameters": [],
            "pricing_units": None,
        }

    def _build_v2_cache(self) -> dict:
        """Строит структуру кеша v2 для записи."""
        providers = {}
        for p_name, model_ids in self.models_by_provider.items():
            models = {}
            for mid in model_ids:
                key = f"{p_name}::{mid}"
                if key in self.available_models:
                    models[mid] = self.available_models[key]
            providers[p_name] = {
                "last_sync": self.provider_last_sync.get(p_name),
                "models": models,
            }
        return {
            "version": 2,
            "providers": providers,
        }

    @staticmethod
    def _merge_config(old: dict, new: dict) -> dict:
        """
        Рекурсивный мерж new в old: словари на один уровень вглубь мержатся,
        остальные значения заменяются (включая None).
        """
        result = dict(old)
        for key, new_val in new.items():
            if key in result and isinstance(result[key], dict) and isinstance(new_val, dict):
                result[key] = {**result[key], **new_val}
            else:
                result[key] = new_val
        return result

    async def save_config(self, new_config: dict):
        async with self.config_lock:
            self.config = self._merge_config(self.config, new_config)
            await asyncio.to_thread(
                self._sync_write_config, self.config_file, self.config
            )

    async def save_config_yaml(self):
        """
        Сохраняет config.yaml, обновляя только управляемые админкой блоки
        (providers, budgets, currency) и сохраняя остальной файл как есть.
        """
        cfg_copy = dict(cfg)  # загруженный при старте
        cfg_copy["providers"] = self.providers
        budgets = cfg.get("budgets")
        currency = cfg.get("currency", {})
        async with self.config_lock:
            await asyncio.to_thread(
                self._write_config_yaml, cfg_copy, budgets, currency
            )
        logger.info("✅ config.yaml обновлён (providers/budgets/currency)")

    @staticmethod
    def _write_config_yaml(cfg_copy: dict, budgets, currency):
        """
        Точечная запись config.yaml: правим только providers/budgets/currency,
        остальной текст (комментарии, порядок ключей, форматирование) сохраняем.

        Если файла нет или чтение/рендер упали — откат на полный yaml.dump,
        то есть поведение не хуже прежнего.
        """
        path = paths.CONFIG_FILE

        original = None
        if path.exists():
            try:
                with open(path, "r", encoding="utf-8", newline="") as f:
                    original = f.read()
            except Exception as e:
                logger.warning(
                    f"⚠️ Не удалось прочитать {path.name} для точечного апдейта: {e}"
                )
        else:
            logger.warning(f"⚠️ {path.name} не найден — полный dump конфигурации")

        if original is not None:
            try:
                content = render_config_text(
                    original, cfg_copy["providers"], budgets, currency
                )
                RouterState._atomic_write(path, content, newline="")
                return
            except Exception as e:
                logger.warning(
                    f"⚠️ Точечный апдейт {path.name} не удался, полный dump: {e}"
                )

        RouterState._atomic_write(
            path,
            yaml.dump(cfg_copy, default_flow_style=False, allow_unicode=True),
        )

    @staticmethod
    def _sync_write_config(path: Path, data: dict):
        """Атомарная запись JSON-конфига (tmp + os.replace)."""
        RouterState._atomic_write(path, json.dumps(data, indent=2, ensure_ascii=False))

    def _load_usage(self):
        """Загружает usage.json при старте; сбрасывает при смене периода."""
        base = cfg.get("currency", {}).get("base", "RUB")
        self.usage = {
            "period": self._current_period(),
            "base_currency": base,
            "providers": {},
            "total_cost": 0.0,
            "total_cost_usd": 0.0,
            "by_currency": {},
        }
        if not self.usage_file.exists():
            return
        try:
            data = json.loads(self.usage_file.read_text(encoding="utf-8"))
            if data.get("period") == self.usage["period"]:
                self.usage = data
        except Exception:
            logger.warning("Не удалось загрузить usage.json, начинаем с чистого листа")
        self._migrate_usage_to_usd()
        self._migrate_usage_buckets()
        # Производные (display) поля приводим к текущей базовой валюте
        factor = _usd_display_factor(base)
        self.usage["base_currency"] = base
        usage_buckets = self.usage.get("by_currency")
        if isinstance(usage_buckets, dict):
            self.usage["total_cost"] = display_from_native(usage_buckets, base)
        else:
            self.usage["total_cost"] = (
                float(self.usage.get("total_cost_usd", 0.0)) * factor
            )
        # Восстанавливаем расход по провайдерам (нужно для enforcement бюджетов)
        providers = self.usage.get("providers")
        if isinstance(providers, dict) and providers:
            bp = self.stats.setdefault("by_provider", {})
            for p_name, rec in providers.items():
                if not isinstance(rec, dict):
                    continue
                usd = float(rec.get("usd", 0.0))
                rec["usd"] = usd
                rec_buckets = rec.get("by_currency")
                if isinstance(rec_buckets, dict):
                    rec["cost"] = display_from_native(rec_buckets, base)
                else:
                    rec_buckets = {}
                    rec["cost"] = usd * factor
                bp[p_name] = {
                    "cost": rec["cost"],
                    "usd": usd,
                    "by_currency": dict(rec_buckets),
                    "requests": int(rec.get("requests", 0)),
                    "input": int(rec.get("input", 0)),
                    "output": int(rec.get("output", 0)),
                }

    def _migrate_usage_to_usd(self):
        """
        Миграция usage.json без канонических USD-полей.

        Старые записи хранили ``cost`` в базе, действовавшей на момент записи
        (``base_currency``), поэтому канон восстанавливаем как
        ``usd = cost / _usd_display_factor(старая база)``.
        """
        usage = self.usage
        old_base = usage.get("base_currency") or cfg.get("currency", {}).get(
            "base", "RUB"
        )
        old_factor = _usd_display_factor(old_base) or 1.0
        migrated = []
        providers = usage.get("providers")
        if isinstance(providers, dict):
            for p_name, rec in providers.items():
                if not isinstance(rec, dict) or "usd" in rec:
                    continue
                rec["usd"] = float(rec.get("cost", 0.0)) / old_factor
                migrated.append(p_name)
        if "total_cost_usd" not in usage:
            usage["total_cost_usd"] = float(usage.get("total_cost", 0.0)) / old_factor
            migrated.append("total_cost")
        if migrated:
            logger.info(
                f"\U0001f4b1 usage.json: миграция в USD-канон "
                f"(база {old_base}, factor {old_factor:g}): {', '.join(migrated)}"
            )

    def _migrate_usage_buckets(self):
        """
        Миграция usage.json без native-корзин: ``by_currency`` восстанавливаем
        как ``{base_currency: cost}`` — суммы хранились в базе на момент записи.
        """
        usage = self.usage
        old_base = usage.get("base_currency") or cfg.get("currency", {}).get(
            "base", "RUB"
        )
        migrated = []
        providers = usage.get("providers")
        if isinstance(providers, dict):
            for p_name, rec in providers.items():
                if not isinstance(rec, dict):
                    continue
                if isinstance(rec.get("by_currency"), dict):
                    continue
                rec["by_currency"] = {old_base: float(rec.get("cost", 0.0))}
                migrated.append(p_name)
        if not isinstance(usage.get("by_currency"), dict):
            usage["by_currency"] = {old_base: float(usage.get("total_cost", 0.0))}
            migrated.append("total_cost")
        if migrated:
            logger.info(
                f"\U0001f4b1 usage.json: миграция native-корзин "
                f"(база {old_base}): {', '.join(migrated)}"
            )

    def _recompute_display_fields(self):
        """
        Пересчитывает производные (display) поля в текущей базовой валюте.

        Источник — native-корзины ``by_currency``: история не зависит от курса
        задним числом. Если корзин нет (старые/ручные записи) — fallback на
        USD-канон ``usd * _usd_display_factor()``.

        Корзины: ``stats['by_currency']``, ``stats['by_provider'][p]['by_currency']``,
        ``stats['by_model'][m]['by_currency']``, ``usage['by_currency']``,
        ``usage['providers'][p]['by_currency']``.
        """
        base = cfg.get("currency", {}).get("base", "RUB")
        factor = _usd_display_factor(base)
        stats = self.stats
        stats["currency"] = base

        def _display(rec: dict) -> float:
            buckets = rec.get("by_currency")
            if isinstance(buckets, dict):
                return display_from_native(buckets, base)
            return float(rec.get("usd", 0.0)) * factor

        total_buckets = stats.get("by_currency")
        if isinstance(total_buckets, dict):
            stats["total_cost"] = display_from_native(total_buckets, base)
        else:
            stats["total_cost"] = float(stats.get("usd_equivalent", 0.0)) * factor
        for rec in (stats.get("by_provider") or {}).values():
            if not isinstance(rec, dict):
                continue
            rec["cost"] = _display(rec)
        for rec in (stats.get("by_model") or {}).values():
            if not isinstance(rec, dict):
                continue
            rec["cost_base"] = _display(rec)

        usage = getattr(self, "usage", None)
        if not isinstance(usage, dict):
            return
        usage["base_currency"] = base
        usage_buckets = usage.get("by_currency")
        if isinstance(usage_buckets, dict):
            usage["total_cost"] = display_from_native(usage_buckets, base)
        else:
            usage["total_cost"] = float(usage.get("total_cost_usd", 0.0)) * factor
        for rec in (usage.get("providers") or {}).values():
            if not isinstance(rec, dict):
                continue
            rec["cost"] = _display(rec)
        self._usage_dirty = True

    def _current_period(self) -> str:
        """Текущий календарный период (YYYY-MM)."""
        return time.strftime("%Y-%m", time.localtime())

    def _save_usage(self):
        """Атомарно записывает usage.json."""
        try:
            RouterState._atomic_write(
                self.usage_file,
                json.dumps(self.usage, indent=2, ensure_ascii=False),
            )
            self._usage_dirty = False
            self._last_usage_flush = time.time()
        except Exception as e:
            logger.warning(f"Не удалось записать usage.json: {e}")

    def _flush_usage(self):
        """Дебаунс записи usage.json — не чаще 1 раза за 5 секунд."""
        if self._usage_dirty and time.time() - self._last_usage_flush > 5:
            self._save_usage()


state = RouterState()


def get_provider_client(provider_name: str) -> httpx.AsyncClient:
    """
    Возвращает HTTP-клиент для провайдера.

    Провайдеры без кастомных SSL-настроек используют общий http_client
    (connection pool + keep-alive). Если в конфиге провайдера задан ca_bundle
    (корпоративный CA / self-signed) или verify_ssl: false — создаём отдельный
    клиент со своим SSL-контекстом.
    """
    provider = state.providers.get(provider_name, {})
    ca_bundle = provider.get("ca_bundle")
    verify_ssl = provider.get("verify_ssl", True)
    if verify_ssl and not ca_bundle:
        return runtime.http_client

    cache_key = f"{provider_name}|{ca_bundle}|{verify_ssl}"
    client = runtime._provider_clients.get(cache_key)
    if client is not None:
        return client

    try:
        if verify_ssl:
            ctx = (
                ssl.create_default_context(cafile=ca_bundle)
                if ca_bundle
                else ssl.create_default_context()
            )
        else:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
    except Exception as e:
        logger.error(f"Ошибка создания SSL-контекста для '{provider_name}': {e}")
        return runtime.http_client

    client = httpx.AsyncClient(
        timeout=httpx.Timeout(runtime.REQUEST_TIMEOUT, connect=runtime.CONNECT_TIMEOUT), verify=ctx
    )
    runtime._provider_clients[cache_key] = client
    logger.info(
        f"🔐 Отдельный SSL-клиент для провайдера '{provider_name}' "
        f"(verify={verify_ssl}, ca_bundle={ca_bundle or 'system'})"
    )
    return client
