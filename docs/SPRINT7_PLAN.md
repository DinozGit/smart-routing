# 🧩 Спринт 7 — уточнённый план (v2)

> База: `main @ 65557a3`. 329 тестов зелёные (103 s).
> Документ фиксирует 4 решения пользователя, проверенные факты, контракты
> и разбиение работ по агентам. Читать целиком перед стартом волны.

## 0. Решения, зафиксированные пользователем

| # | Вопрос | Решение |
|---|---|---|
| 1 | Runtime-файлы (`models_cache.json`, `usage.json`) | **в `data/`** |
| 2 | Фасад `router.py` | **остаётся в корне** (не удаляем; BC + точка входа) |
| 3 | Статика | **`app/static/`** (админка, а не отдельное приложение) |
| 4 | `admin.js` | **один файл**, без ES-модулей и сборки |

Следствия:

- `routing.json` **остаётся в корне** — это коммитируемый runtime-конфиг, а не
  генерируемый артефакт. Тесты (`tests/phase6/conftest.py::PROJECT_ROUTING_FILE`)
  продолжают смотреть в корень.
- `.env` **остаётся в корне** (`PROJECT_ROOT / ".env"`).
- `data/` — только генерируемые файлы, в git попадает лишь `data/.gitkeep`.
- Фасад — постоянная часть проекта: он же `python router.py`, он же `uvicorn router:app`.

## 1. Проверенная база (факты, не пересказ)

| Факт | Значение | Как проверено |
|---|---|---|
| Тесты | `329 passed` за 103 s | `venv/Scripts/python.exe -m pytest tests/ -q` |
| `router.py` | 2811 строк | `wc -l` |
| `admin.html` | 3419 строк, ровно **один** `<style>` и **один** `<script>` | `grep <style>/<script>` |
| CSS-блок | ≈ строки 7–583 (≈ 575 строк) | там же |
| JS-блок | ≈ строки 1279–3417 (≈ 2140 строк) | там же |
| Внешние ресурсы в `admin.html` | нет ни одного `src=` / `href=` / `@import` / `url()` | `grep` |
| `node` | v24.12.0 → `node --check` доступен | `node --version` |
| Docker / compose / nginx | **отсутствуют** | `ls`, `git ls-files` |
| CI | один job: `python -m pytest tests/ -q` на 3.10–3.13 | `.github/workflows/ci.yml` |
| `httpx.AsyncClient.close` | **не существует**, есть только `aclose()` | `hasattr(...)` в venv |
| B2 (`post_with_retry`) | **уже исправлен**: `last_exc: Exception \| None = None` + `raise last_exc` | `grep` по `router.py` |
| Маршрут `/static` | свободен | `grep @app.*("/` |

### ✅ Рабочее дерево — почищено (D1)

На старте спринта в дереве было два незакоммиченных файла — артефакты ручного тестирования:

| Файл | Что было | Решение |
|---|---|---|
| `config.yaml` | перезапись через `yaml.dump` (сортировка ключей, **удалены все комментарии**), семантически — только `currency.usd_rate: 90.0 → 82.3692` | `git checkout`, затем точечная правка одной строки `usd_rate` — комментарии сохранены |
| `routing.json` | `worker_default`/`worker_img` → `openrouter::nvidia/nemotron-3-ultra-550b-a55b:free`, пропал trailing newline | `git checkout` — эксперимент откачен |

Проверено: `git diff config.yaml` — ровно один hunk (одна строка), 329 тестов зелёные.

Побочный вывод, ставший задачей **B6**: любое сохранение из админки стирает
комментарии в `config.yaml` (`save_config_yaml` → `yaml.dump`). Это не баг
спринта 7, но B3 увеличит частоту таких сохранений.

## 2. Целевая структура

```
app/
  __init__.py
  paths.py         # PROJECT_ROOT, DATA_DIR, STATIC_DIR, *_FILE, env_file()
  runtime.py       # http_client, _provider_clients (изменяемые глобалы)
  logging_setup.py # logger, log_buffer, ring handler
  config.py        # cfg, ROLES_CFG, PRICES, BLACKLIST, таймауты, константы
  state.py         # RouterState, state
  catalog.py       # синк каталога, get_model_info, get_all_available_models
  routing.py       # resolve_model_spec, smart_route_model, fallback chain
  proxy.py         # post_with_retry, get_provider_client, invalidate_provider_clients
  api/
    __init__.py
    config.py      # /config, /roles, /roles/*/chain, /roles/*/tuning
    providers.py   # /providers*, set_env_key / delete_provider_key
    money.py       # /health, /stats, /currency*, /budgets
    models.py      # /v1/models, /models/available, /models/sync
    logs.py        # /logs
    admin.py       # GET /admin + mount /static
    chat.py        # POST /v1/chat/completions (роут; логика — в proxy.py)
  main.py          # FastAPI app, lifespan, middleware, run()
  static/
    admin.html
    admin.css
    admin.js
data/
  .gitkeep         # models_cache.json, usage.json — gitignored
router.py          # фасад: реэкспорт + __getattr__ + __main__
```

## 3. Контракты (замораживаются до параллельной работы)

### 3.1 Пути — только через `app.paths`

```python
# app/paths.py
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "data"
STATIC_DIR = PROJECT_ROOT / "app" / "static"
CONFIG_FILE = PROJECT_ROOT / "config.yaml"
ROUTING_FILE = PROJECT_ROOT / "routing.json"
MODELS_CACHE_FILE = DATA_DIR / "models_cache.json"   # волна 3
USAGE_FILE = DATA_DIR / "usage.json"                 # волна 3
ENV_FILE = PROJECT_ROOT / ".env"
```

Правила:

1. Никаких `Path(__file__).parent` вне `paths.py`. Сейчас таких мест **7**:
   `CONFIG_FILE`, `ADMIN_HTML_FILE`, `routing.json`, `models_cache.json`,
   `usage.json`, `.env` в `set_env_key`, `.env` в `delete_provider_key`.
2. Доступ — **только как атрибут модуля** (`paths.CONFIG_FILE`), не
   `from app.paths import CONFIG_FILE`. Иначе `monkeypatch` не подействует и
   тест запишет в боевой `config.yaml`.
3. `DATA_DIR.mkdir(parents=True, exist_ok=True)` — на импорте `paths.py`
   (иначе `usage.json` некуда писать в чистом checkout).

### 3.2 Изменяемые глобалы — только через `app.runtime`

`http_client` и `_provider_clients` **переподставляются** тестами
(`tests/conftest.py::fresh_http_client`). Поэтому:

```python
# app/runtime.py
http_client: httpx.AsyncClient = ...
_provider_clients: Dict[str, httpx.AsyncClient] = {}
```

Правило: читать как `runtime.http_client` **в момент вызова**, не
`from app.runtime import http_client`. Иначе после переподстановки прокси
пойдёт в старый клиент, моки не перехватят, тесты полезут в сеть.

`logger`, `cfg`, `state`, `PRICES` — стабильные объекты, их можно импортировать
по имени (`router.cfg is app.config.cfg`, мутации через `setdefault` видны).

### 3.3 Фасад `router.py` — полный контракт

**Список A — тесты дёргают напрямую** (собрано `grep -rhoE "router\.[A-Za-z_]+" tests`):

```
app, state, RouterState, cfg, logger, http_client, _provider_clients,
PRICES, DEFAULT_MAX_TOKENS, RETRY_ATTEMPTS, RETRY_BACKOFF,
SERVER_CFG, ROUTER_PORT, ADMIN_PORT, ADMIN_HOST, SINGLE_PORT,
_run_single_port, _run_dual_port,
post_with_retry, get_provider_client, invalidate_provider_clients,
resolve_model_spec, smart_route_model, get_role_default_model,
get_role_fallback_model, get_role_fallback_models, _build_fallback_chain,
_split_config_model_key, _to_base_factor, _sse_error, log_usage
```

⚠️ **`CONFIG_FILE` в фасаде не экспортируется.** После шага 2A код читает
`app.paths.CONFIG_FILE`; если бы фасад отдавал его по значению, старый паттерн
`monkeypatch.setattr(router, "CONFIG_FILE", tmp)` продолжал бы «работать», но
молча — код писал бы в боевой `config.yaml`. Без экспорта такой патч падает
`AttributeError`, что и нужно: тесты обязаны патчить `app.paths.CONFIG_FILE`.
По той же причине не экспортируем `__file__`-зависимые пути.

`RETRY_ATTEMPTS`/`RETRY_BACKOFF`/`RETRYABLE_ERRORS`/`REQUEST_TIMEOUT`/
`CONNECT_TIMEOUT` экспортируются **по значению** — они неизменяемы в рантайме
и тесты их только читают.

**Список B — экспортируем дополнительно** (внешние контракты, README, удобство;
тестами не покрыто, но ломать нельзя): `ADMIN_HTML_FILE`, `ROLES_CFG`,
`BLACKLIST`, `log_buffer`, `env_file`.

Скелет:

```python
# router.py
from app import runtime
from app.main import app, run
from app.config import cfg, PRICES, ROLES_CFG, BLACKLIST, DEFAULT_MAX_TOKENS
from app.state import state, RouterState
from app.paths import (PROJECT_ROOT, DATA_DIR, STATIC_DIR, CONFIG_FILE,
                       ROUTING_FILE, MODELS_CACHE_FILE, USAGE_FILE, ENV_FILE)
from app.routing import (resolve_model_spec, smart_route_model,
                         get_role_default_model, get_role_fallback_model,
                         get_role_fallback_models, _build_fallback_chain,
                         _split_config_model_key)
from app.proxy import (post_with_retry, get_provider_client,
                       invalidate_provider_clients)
from app.logging_setup import logger

def __getattr__(name):           # PEP 562: живые изменяемые глобалы
    if name == "http_client":
        return runtime.http_client
    if name == "_provider_clients":
        return runtime._provider_clients
    raise AttributeError(name)

if __name__ == "__main__":
    run()
```

`http_client` **не присваивать** в фасаде — иначе `__getattr__` перестанет
вызываться и `router.http_client = ...` начнёт молча расходиться с кодом.

### 3.4 Правила импортов

```
paths → runtime → logging_setup → config → state → catalog → routing → proxy → api/* → main
```

Только «вниз». `app/*` **никогда** не импортирует `router` (иначе цикл).
`router` импортирует только `app`.

### 3.5 Миграция тестового харнесса (обязательна в волне 2A)

| Файл | Правка |
|---|---|
| `tests/conftest.py` | `router.http_client = ...` → `app.runtime.http_client = ...` (1 строка) |
| `tests/phase6/conftest.py` | `mock_env_file`: вместо `router.__file__` патчить `app.paths.ENV_FILE` |
| `tests/phase6/test_f2_default_provider_invariants.py` | 3× `setattr(router, "CONFIG_FILE", ...)` → `app.paths.CONFIG_FILE` |
| `tests/phase7/conftest.py` | 1× то же |
| `tests/phase5/test_config_prices.py` | `_run_router_import`: копировать в tmp **весь `app/`** (copytree, ignore `__pycache__`) + `router.py`, а не один `router.py` |

Почему нельзя «просто оставить тесты как есть»:

- `router.CONFIG_FILE` — это *привязка* модуля. Код будет читать
  `paths.CONFIG_FILE`; патч фасада перестанет действовать → `save_config_yaml`
  перезапишет боевой `config.yaml` из тестов.
- `router.__file__` больше не влияет на путь `.env` → тесты F3 начнут писать
  в настоящий `.env`.
- `test_config_prices` копирует один `router.py`; после сплита копия не найдёт
  `app` → `ImportError`.

## 4. Волны и агенты

| Волна | Содержание | Агенты | Write scope |
|---|---|---|---|
| **0** | Hygiene: B1 (`aclose`), B2-nit, чистое дерево | `api`, `tests`, `devops` | `router.py`, `tests/phase4/`, `config.yaml`, `routing.json` |
| **1** | Сплит `admin.html` → `app/static/` | `frontend`, `api` | `app/static/*`, `router.py` |
| **2** | Сплит `router.py` → `app/*` + фасад | `api`, `tests` | `router.py`, `app/`, `tests/` |
| **3** | `data/`, пути, docs | `api`, `devops`, `coordinator` | `app/paths.py`, `data/`, `README.md`, `docs/` |
| **4** | Финализация | `coordinator` | `docs/`, `README.md` |

Правило: **после каждой волны — полный `pytest` + коммит**. Внутри волны 2 —
прогон после каждого шага 2B…2F.

---

### Волна 0 — Hygiene (полдня)

**Цель:** закрыть B1 (утечка клиентов) и B2-nit, получить чистое дерево.

Задачи:

1. `api` — `router.py`:
   - `def invalidate_provider_clients(...)` → `async def`, `client.close()` →
     `await client.aclose()`.
   - Вызовы в `add_provider` / `delete_provider` → `await invalidate_provider_clients(name)`.
   - `post_with_retry`: финальный `raise last_exc` → `raise last_exc or RuntimeError("post_with_retry: retry loop exhausted")`.
   - Других правок нет.
2. `tests` — `tests/phase4/test_client_invalidation.py`:
   - после `await invalidate_provider_clients("p")` старый клиент получил
     `aclose` (AsyncMock) и удалён из `_provider_clients`;
   - клиент другого провайдера не закрыт;
   - `post_with_retry` после исчерпания попыток пробрасывает последнюю ошибку;
   - teardown очищает `_provider_clients` (глобал течёт между тестами).
3. `devops` — резолв грязного дерева по решению D1 (§7).

DoD: 329 + новые тесты зелёные; в коде нет `client.close()`; дерево чистое.

```text
[AGENT:api] Прочитай docs/SPRINT7_PLAN.md §4 «Волна 0». В router.py:
(1) сделай invalidate_provider_clients async и замени client.close() на
await client.aclose(); обнови оба вызова (add_provider, delete_provider) на await;
(2) в post_with_retry замени финальный raise last_exc на
raise last_exc or RuntimeError("post_with_retry: retry loop exhausted").
Ничего больше не трогай. Затем: venv\Scripts\python.exe -m pytest tests/ -q
и отчитайся числом passed/failed.
```

```text
[AGENT:tests] Прочитай docs/SPRINT7_PLAN.md §4 «Волна 0». Добавь
tests/phase4/test_client_invalidation.py: (1) после await
invalidate_provider_clients("p") старый клиент получил aclose (AsyncMock) и
удалён из router._provider_clients; (2) клиент другого провайдера не закрыт;
(3) post_with_retry при 3 сетевых ошибках пробрасывает последнюю.
Обязательно очищай _provider_clients в teardown (это модульный глобал).
Сеть не трогать: AsyncMock/монkeypatch. Прогон:
venv\Scripts\python.exe -m pytest tests/phase4 -q
```

---

### Волна 1 — Frontend split (1 день)

**Цель:** `admin.html` (3419) → `app/static/admin.html` + `admin.css` + `admin.js`.

Контракт (зафиксировать до старта, агенты работают параллельно):

| Артефакт | Требование |
|---|---|
| `app/static/admin.html` | только разметка; в `<head>` — `<link rel="stylesheet" href="/static/admin.css">`; перед `</body>` — `<script src="/static/admin.js" defer></script>`; ни одного inline `<style>`/`<script>` |
| `app/static/admin.css` | тело старого `<style>` **дословно** |
| `app/static/admin.js` | тело старого `<script>` **дословно**, один файл, без `import/export` |
| `GET /admin` | по-прежнему HTML (200), контент — из `app/static/admin.html` |
| `GET /static/*` | `StaticFiles(directory=STATIC_DIR)`, правильные MIME |
| Корневой `admin.html` | удалён |

`api` в `router.py`: `STATIC_DIR = Path(__file__).parent / "app" / "static"`,
`ADMIN_HTML_FILE = STATIC_DIR / "admin.html"`,
`app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")`,
`/admin` → `FileResponse(ADMIN_HTML_FILE, media_type="text/html")` с прежним
fallback при отсутствии файла.

Порядок внутри волны: `api` первым (код ссылается на новые пути), `frontend`
вторым (файлы появляются). Коммит — один, прогон — после обоих.

DoD: `node --check app/static/admin.js`; `pytest` зелёный; вручную — все 6
вкладок, DevTools: `admin.css` и `admin.js` отдаются 200, в консоли нет ошибок.

```text
[AGENT:frontend] Прочитай docs/SPRINT7_PLAN.md §4 «Волна 1» и §3 (контракты).
Раздели корневой admin.html (3419 строк) на три файла в app/static/:
admin.html (только разметка + <link rel="stylesheet" href="/static/admin.css">
в <head> и <script src="/static/admin.js" defer></script> перед </body>),
admin.css (дословно тело единственного <style>) и admin.js (дословно тело
единственного <script>, один файл, без ES-модулей). Ничего не переписывай и
не «улучшай» — перенос символ-в-символ. Удали корневой admin.html.
Проверь: node --check app/static/admin.js. Не трогай router.py (это api).
Отчитайся размерами файлов и результатом node --check.
```

```text
[AGENT:api] Прочитай docs/SPRINT7_PLAN.md §4 «Волна 1» и §3 (контракты).
В router.py: замени ADMIN_HTML_FILE на app/static/admin.html
(STATIC_DIR = Path(__file__).parent / "app" / "static"), смонтируй
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static") и отдавай
GET /admin через FileResponse(ADMIN_HTML_FILE, media_type="text/html") с прежним
fallback, если файла нет. Контракт GET /admin и GET / не меняется.
Прогон: venv\Scripts\python.exe -m pytest tests/ -q. Отчитайся числом passed.
```

---

### Волна 2 — Backend split (3–4 дня)

**Цель:** `router.py` → `app/*` при неизменном `import router`.

Шаги (последовательно, полный прогон после каждого):

| Шаг | Что появляется | Что меняется в `router.py` |
|---|---|---|
| **2A** | `app/__init__.py`, `app/paths.py`, `app/runtime.py` | 7 путей → `paths.*`; `http_client`/`_provider_clients` → `runtime.*`; фасад реэкспортирует. **Одновременно** — миграция харнесса (§3.5) |
| **2B** | `app/logging_setup.py`, `app/config.py` | `cfg`, `PRICES`, `ROLES_CFG`, `BLACKLIST`, константы → импорт |
| **2C** | `app/state.py` | `RouterState`, `state` → импорт; порядок инициализации сохранить |
| **2D** | `app/catalog.py`, `app/routing.py` | синк каталога, `resolve_model_spec`, `smart_route_model`, цепочки |
| **2E** | `app/proxy.py` | `post_with_retry`, `get_provider_client`, `invalidate_provider_clients`, `_sse_error`, стриминг |
| **2F** | `app/api/*`, `app/main.py` | роуты, lifespan, middleware, `run()`; фасад — тонкий |

Инварианты шага 2C: `RouterState()` создаётся **на импорте** `app/state.py`,
порядок «config → state → миграции `routing.json`» сохраняется; `state.config_file`,
`state.models_cache_file`, `state.usage_file` остаются **обычными атрибутами**
(тесты их присваивают).

Инварианты шага 2F: `SERVER_CFG`, `ROUTER_PORT`, `ADMIN_PORT`, `ADMIN_HOST`,
`SINGLE_PORT`, `_run_single_port`, `_run_dual_port` доступны из фасада
(на них ссылаются тесты). `python router.py` и `uvicorn router:app` работают.

DoD волны: `import router` отдаёт весь список §3.3; 329 тестов зелёные;
`python router.py` стартует; `/health`, `/admin`, `/v1/chat/completions` живы.

```text
[AGENT:api] Прочитай docs/SPRINT7_PLAN.md целиком (особенно §3 «Контракты» и
§4 «Волна 2»). Выполни шаг 2A: создай пакет app/ с paths.py и runtime.py,
переведи router.py на paths.* / runtime.* (7 мест Path(__file__).parent и
http_client/_provider_clients), добавь фасадный __getattr__. Не меняй поведение
и не двигай остальной код. Затем остановись и отчитайся: список изменённых
мест + результат pytest (ожидаемо упадут ~6 файлов тестов, которые патчат
router.CONFIG_FILE / router.__file__ / переподставляют router.http_client —
это задача tests, не правь их).
```

```text
[AGENT:tests] Прочитай docs/SPRINT7_PLAN.md §3.5 и §4 «Волна 2». Агент api уже
ввёл app/paths.py и app/runtime.py. Переведи тестовый харнесс на новые цели
патча строго по таблице §3.5 (tests/conftest.py, tests/phase6/conftest.py,
tests/phase6/test_f2_default_provider_invariants.py, tests/phase7/conftest.py,
tests/phase5/test_config_prices.py). Смысл тестов не меняй. Прогон:
venv\Scripts\python.exe -m pytest tests/ -q — должно быть 329 passed.
```

```text
[AGENT:api] Продолжай волну 2, шаги 2B…2F по таблице §4. После каждого шага
запускай venv\Scripts\python.exe -m pytest tests/ -q и не переходи к следующему,
пока не зелено. Импорты только «вниз» (paths → runtime → logging_setup → config
→ state → catalog → routing → proxy → api/* → main), app/* не импортирует router.
В конце проверь полный список экспортов фасада из §3.3.
```

---

### Волна 3 — `data/` и структурные пути (0.5–1 день)

Задачи:

- `api`: `paths.MODELS_CACHE_FILE`/`USAGE_FILE` → `DATA_DIR`; `DATA_DIR.mkdir`
  на импорте; отсутствие файлов — не ошибка (создаётся пустое состояние).
- `devops`: `data/.gitkeep`; проверить `git check-ignore data/models_cache.json
  data/usage.json` (текущие паттерны `models_cache.json`/`usage.json` без слэша
  матчатся на любой уровень — менять `.gitignore` не нужно); локально перенести
  существующие `models_cache.json`/`usage.json` в `data/` (в git они не попадают).
- `coordinator`: `README.md` (пути, `data/`), этот документ.

DoD: `python router.py` пишет `data/usage.json`; `/models/available` работает;
`git status` чистый; `data/` в git содержит только `.gitkeep`.

```text
[AGENT:devops] Прочитай docs/SPRINT7_PLAN.md §4 «Волна 3». Создай data/.gitkeep,
проверь что data/models_cache.json и data/usage.json игнорируются
(git check-ignore), при необходимости перенеси существующие runtime-файлы из
корня в data/. .gitignore меняй только если паттерны не покрывают data/.
Отчитайся выводом git check-ignore и git status --short.
```

```text
[AGENT:api] Прочитай docs/SPRINT7_PLAN.md §4 «Волна 3». Переведи
paths.MODELS_CACHE_FILE и paths.USAGE_FILE на DATA_DIR, добавь
DATA_DIR.mkdir(parents=True, exist_ok=True) при импорте paths.py.
Убедись, что отсутствие файлов не ломает старт. Прогон:
venv\Scripts\python.exe -m pytest tests/ -q.
```

---

### Волна 4 — Финализация

- Полный прогон: `venv\Scripts\python.exe -m pytest tests/ -q`.
- `node --check app/static/admin.js`.
- Ручной чек-лист §8.
- Обновить `README.md`/`docs/`, `git add -A`, коммит, `git push origin main`.

## 5. Риски

| Риск | Вероятность | Митигация |
|---|---|---|
| Тесты патчат `router.CONFIG_FILE` / `router.__file__` и после сплита пишут в боевые файлы | **высокая** | шаг 2A и §3.5 — одна волна; после 2A сразу `git status` — не появились ли изменения в `config.yaml`/`.env` |
| Переподстановка `router.http_client` перестаёт влиять на прокси → тесты идут в сеть | **высокая** | §3.2: чтение `runtime.http_client` в момент вызова; фасад без присваивания `http_client` |
| `test_config_prices` копирует один `router.py` | гарантированная поломка | §3.5: copytree `app/` |
| Циклы импортов `state ↔ config ↔ routing` | средняя | импорты только «вниз»; `state` создаётся один раз в `app/state.py` |
| Побочные эффекты на импорте (миграции `routing.json`, запись) | средняя | сохранить порядок инициализации; прогон после 2C |
| Статика перекрывает API | низкая | mount строго на `/static`, `/admin` — отдельный маршрут |
| `data/` не существует в чистом checkout | средняя | `DATA_DIR.mkdir` на импорте + `data/.gitkeep` |
| `yaml.dump` стирает комментарии при сохранении из админки | уже происходит | решение D3 (§7) |
| Фасад «дрейфует» от `app/*` | средняя | контракт §3.3 + тест-«контракт импорта» (см. ниже) |

Рекомендуемый тест-«контракт импорта» (добавить в волне 2, `tests/phase8/test_import_contract.py`):
`import router` и проверить `hasattr` по всему списку §3.3 + `router.app is
app.main.app` + `router.state is app.state.state`. Дешёвая страховка от
потери экспорта при рефакторинге.

## 6. DoD спринта 7

- [ ] `invalidate_provider_clients` асинхронный, `aclose()` вызывается, есть тест.
- [ ] `admin.js` проходит `node --check`; вкладки работают; CSS/JS отдаются 200.
- [ ] `import router` совместим по списку §3.3 (есть тест).
- [ ] 329 тестов + новые зелёные после каждой волны.
- [ ] `python router.py` и `uvicorn router:app` работают.
- [ ] `models_cache.json`/`usage.json` живут в `data/` и не в git.
- [ ] `README.md`/`docs/` отражают новую структуру.
- [ ] Дерево чистое, ветка `main`, запушено.

## 7. Решения (зафиксированы)

| # | Вопрос | Решение | Статус |
|---|---|---|---|
| **D1** | Грязное дерево (`routing.json`, `config.yaml`) | `routing.json` откачен; `config.yaml` откачен + точечно `usd_rate: 82.3692` | ✅ выполнено |
| **D2** | B3 (переключатель базы RUR ↔ USD) — спринт 7 или 8? | **спринт 8**, после B4: B3 трогает ровно те файлы, которые в спринте 7 переезжают | ✅ зафиксировано |
| **D3** | `config.yaml` теряет комментарии при сохранении из админки | **B6 в бэклог** (`docs/ROADMAP.md`) | ✅ выполнено |
| **D4** | Перенос `models_cache.json`/`usage.json` в `data/` | делает `devops` локально в волне 3; в git не попадают | ✅ зафиксировано |

Про D3 — риск действительно низкий: запись атомарная, семантика конфига
сохраняется, источник истины — in-memory `cfg`. Реальные минусы два:
(а) теряются комментарии и форматирование; (б) ручные правки файла, сделанные
после старта процесса, затираются при следующем сохранении. Функциональной
поломки нет, поэтому P3 и не в спринт 7.

## 8. Ручная проверка после спринта 7

1. `python router.py` из корня → стартует, пишет `data/usage.json`.
2. `/admin` → все вкладки (Logs, Agents, Providers, Fine Tuning, Models, Money);
   DevTools → `admin.css`, `admin.js` = 200, консоль чистая.
3. ⚙️ Agents → цепочка сохраняется и переживает перезагрузку страницы.
4. Отключить RouterAI → запрос уходит на OpenRouter (Fallback successful).
5. 💰 Money → «Update from CBR» меняет курс без рестарта; лимит + block → 402.
6. `curl /health`, `curl /v1/models`, один запрос через `/v1/chat/completions`.
7. `git --no-optional-locks status --short` — чисто, кроме gitignored runtime-файлов.

## 9. Статус выполнения

Все волны 0–3 выполнены, волна 4 (документация) — этот раздел.

| Волна | Коммиты | Результат |
|---|---|---|
| 0. Hygiene | `0270244`, `ec29fd9`, `dad03cf` | `aclose()` вместо `close()`, B2-nit, дерево почищено; +9 тестов |
| 1. Frontend | `e65b20b` | `admin.html` 3419 строк → `app/static/{admin.html,admin.css,admin.js}`; CSS/JS сверены дословно |
| 2A. Leaves | `86d9039`, `4161f80` | `app/{paths,logging_setup,config,runtime}.py`; харнесс переведён на `app.*` |
| 2B. State | `846605b` | `app/state.py` (901 строка); `router.py` 2731 → 1858 |
| 2C+2D | `e78f7aa` | `app/{routing,usage,proxy}.py`; `router.py` 1858 → 1390 |
| 2E. API | `037bf6d`, `5d7e96a` | 26 маршрутов → `app/api/*`, `app/main.py`; `router.py` → 76 строк |
| 3. `data/` | `e1cf69d` | `models_cache.json`/`usage.json` → `data/`, `.gitkeep` |

Итог: `router.py` **2811 → 76 строк**, 26 маршрутов сохранены, `import router`
полностью совместим, **337 тестов зелёные** после каждой волны.

Что осталось за пределами автоматики:

1. **Рестарт запущенного роутера.** Процесс, стартовавший до спринта, держит
   старые пути и пересоздаёт корневой `usage.json`. После `Ctrl+C` +
   `venv\Scripts\python.exe router.py` запись идёт в `data/usage.json`,
   корневые `usage.json`/`models_cache.json` можно удалить.
2. **Ручной чек-лист §8** (браузерная часть).
3. `git push origin main`.

Замечено при выполнении: `_init_default_config` вызывает `get_role_default_model`,
который читает глобальный `state` до его создания — `NameError` при
отсутствии/битом `routing.json`. Баг латентный (в репозитории файл есть),
перенос его сохранил намеренно. Кандидат в бэклог.
