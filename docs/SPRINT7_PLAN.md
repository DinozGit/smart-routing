# 🧩 Спринт 7 — Ревью и план: разбиение и вынос из корня

> Подготовлено по итогам спринта 6 («Деньги», коммит `360a9f2`).
> Цель — дать следующему чату всё необходимое без истории переписки.

## 1. Исходное состояние

| Артефакт | Размер | Заметки |
|---|---|---|
| `router.py` | 2811 строк | 26 эндпоинтов, 50 top-level определений |
| `admin.html` | 3419 строк | один файл: HTML + CSS + vanilla JS, без бандлера |
| Тесты | 329 (`tests/phase0..phase7`) | `asyncio_mode=auto`, CI на 3.10–3.13 |

## 2. Вопрос 1: с чего начать — `admin.html` или `router.py`?

**Рекомендация: сначала `admin.html`.**

Обоснование:

| Критерий | `admin.html` | `router.py` |
|---|---|---|
| Тестовое покрытие | нет JS-тестов → регресс ловится вручную, но **backend не затрагивается** | 329 тестов завязаны на `import router` |
| Внешние контракты | только `/admin` + статика | импорт модуля, `router.state`, `router.cfg`, `router.__file__`, `python router.py` |
| Циклические зависимости | нет | высокий риск (`state` ↔ `config` ↔ `routing`) |
| Откат | тривиален (один файл) | дорогой |
| Риск | 🟢 низкий | 🟡 средний |

**План разбиения `admin.html`:**
1. Вынести CSS в `admin.css`, JS в `admin.js` (плоские `<link>`/`<script src>`, без сборки).
2. Отдавать через `StaticFiles` (или `FileResponse`), `GET /admin` → `admin.html`.
3. Проверка: `node --check admin.js` + ручной smoke (все вкладки).

## 3. Вопрос 2: убирать ли бэк и фронт из корня?

**Да, но с фасадом и в отдельном, последнем шаге.**

Предлагаемая структура:

```
app/
  __init__.py
  main.py          # FastAPI app, lifespan, запуск
  config.py        # cfg, ROLES_CFG, PRICES, константы
  state.py         # RouterState, state
  catalog.py       # синк каталога, get_model_info
  routing.py       # resolve_model_spec, smart_route_model, fallback chain
  proxy.py         # /v1/chat/completions, post_with_retry
  api/
    config.py      # /config, /roles, tuning
    providers.py   # /providers*
    money.py       # /currency, /budgets, /stats
    models.py      # /v1/models, /models/*
    logs.py        # /logs, /admin
  static/
    admin.html
    admin.css
    admin.js
data/              # models_cache.json, usage.json (gitignored)
router.py          # ТОНКИЙ ФАСАД: from app.main import app, state, cfg, ...
```

**Почему фасад обязателен:** тесты и внешние команды используют
`import router; router.state/cfg/http_client/post_with_retry/CONFIG_FILE`
и `python router.py`. Фасад сохраняет обратную совместимость и позволяет
переносить код поэтапно, не переписывая 329 тестов.

### Инварианты, которые нельзя сломать

1. `import router` → доступны `app`, `state`, `cfg`, `logger`, `http_client`,
   `post_with_retry`, `CONFIG_FILE`, `resolve_model_spec`, `smart_route_model`,
   `get_role_fallback_models`, `_build_fallback_chain`, `log_usage`.
2. `tests/phase6/conftest.py::mock_env_file` подменяет `router.__file__` —
   путь к `.env` должен по-прежнему вычисляться от **корня проекта**.
3. `Path(__file__).parent` → заменить на явные `PROJECT_ROOT` и `DATA_DIR`.
4. `python router.py` (и `uvicorn router:app`) продолжают работать.
5. CI `testpaths = tests` и `pytest.ini` не меняются.

### Точки связности (карта для разбиения)

- Модульные глобалы: `cfg`, `state`, `logger`, `http_client`, `_provider_clients`,
  `PRICES`, `ROLES_CFG`, `BLACKLIST`, `RETRYABLE_ERRORS`, таймауты.
- Вложенные функции внутри `proxy()`: `_build_provider_headers`,
  `_check_provider_key`, `_check_provider_url`, `_budget_block_reason`.
  Вынести на модульный уровень или в `proxy.py` как приватные.
- `state = RouterState()` создаётся на импорте (побочный эффект: чтение
  `routing.json`, миграции, запись). Сохранить порядок инициализации.
- `Path(__file__).parent` в 5 местах: `config.yaml`, `routing.json`,
  `models_cache.json`, `admin.html`, `.env`.

## 4. Порядок работ (волны)

| Волна | Задачи | Агенты | Write scope |
|---|---|---|---|
| **0. Hygiene** | B1 (`aclose`), B2 (`raise last_exc`) | `api` | `router.py` |
| **1. Frontend split** | `admin.html` → `admin.html` + `admin.css` + `admin.js`, статика | `frontend`, `api` (route) | `admin.html`, `admin.css`, `admin.js`, `router.py` |
| **2. Backend split** | `router.py` → `app/*` + фасад, по частям (config → state → catalog → routing → proxy → api/*) | `api` | `router.py`, `app/` |
| **3. Structural move** | `app/static/`, `data/`, пути `PROJECT_ROOT`/`DATA_DIR`, Docker/CI/README | `devops`, `api` | `app/`, `data/`, `Dockerfile*`, `.github/`, `README.md` |
| **4. Finalize** | полный прогон, docs, коммит | `coordinator` | `docs/`, `README.md` |

**Правило волны 2:** после каждого шага — полный прогон тестов. Пока `app/*`
не покрывает всё, фасад реэкспортирует недостающее из старого кода (постепенно
пустеет). Фасад удаляется только когда тесты переведены на новые импорты
(отдельная задача, не в этом спринте).

## 5. DoD спринта 7

- [ ] `admin.js` проходит `node --check`; вкладки работают вручную.
- [ ] `import router` совместим (тест-«контракт импорта»).
- [ ] 329 тестов зелёные после каждой волны.
- [ ] `python router.py` запускается; `/admin`, `/health`, `/v1/chat/completions` живы.
- [ ] Ни один runtime-файл (`models_cache.json`, `usage.json`) не попал в git.
- [ ] README/IDE_SETUP/Docker обновлены под новые пути.

## 6. Риски

| Риск | Митигация |
|---|---|
| Циклические импорты при разбиении `state`/`config` | выносить снизу вверх: `config` → `state` → `catalog` → `routing` → `proxy` → `api`; импорты только «вниз» |
| Фасад «дрейфует» и расходится с `app/*` | тест-«контракт импорта» + `grep` по `router.` в тестах |
| Побочные эффекты на импорте (миграции, запись) | `RouterState()` создаётся в `state.py`, фасад импортирует готовый объект |
| Статика перекрывает API-маршруты | монтировать `StaticFiles` по префиксу `/static`, а `GET /admin` — отдельным маршрутом |
| Смена `__file__` ломает `.env`-тесты | явный `PROJECT_ROOT = Path(__file__).resolve().parents[1]` в `app/config.py` |

## 7. Открытые вопросы (нужно решение пользователя)

1. Runtime-файлы (`models_cache.json`, `usage.json`) — в `data/` или оставить в корне?
2. Фасад `router.py` — оставить навсегда (BC) или удалить после миграции тестов?
3. Статика — `app/static/` или отдельный `web/`?
4. `admin.js` — один файл или ES-модули (`import/export`)? Модули чище, но нужен
   корректный MIME и `type="module"`.

## 8. Ручная проверка после спринта 7

1. Открыть `/admin` → все вкладки (Logs, Agents, Providers, Fine Tuning, Models, Money).
2. `curl /health`, `curl /v1/models`, один запрос через `/v1/chat/completions`.
3. `python router.py` из корня — стартует, пишет `usage.json` в ожидаемое место.
4. `git --no-optional-locks status --short` — чисто (кроме runtime-файлов, gitignored).
