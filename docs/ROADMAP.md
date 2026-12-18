# 🧠 SmartRouter — Roadmap

## 📐 Архитектура ролей (v2)

```
┌─────────────────────────────────────────────────────────┐
│                    SmartRouter                            │
│                                                          │
│  ┌────────────────────┐   ┌──────────────────────────┐  │
│  │   Admin Panel      │   │     Routing Engine        │  │
│  │  (управление)      │   │  (маршрутизация по тегу    │  │
│  │                    │   │   [AGENT:name])             │  │
│  └────────┬───────────┘   └───────────┬──────────────┘  │
│           │                           │                  │
│  ┌────────┴───────────────────────────┴──────────────┐  │
│  │               Три роли моделей                     │  │
│  │                                                    │  │
│  │  ┌──────────┐  ┌──────────┐  ┌──────────┐        │  │
│  │  │Coordinator│  │Worker    │  │Worker Img│        │  │
│  │  │(сложные  │  │(default) │  │(vision)  │        │  │
│  │  │ задачи)  │  │          │  │          │        │  │
│  │  └──────────┘  └──────────┘  └──────────┘        │  │
│  │                                                    │  │
│  └────────────────────────────────────────────────────┘  │
│                                                          │
│  ┌────────────────── Fallback Chain ─────────────────┐  │
│  │                                                    │  │
│  │  Worker (default) → Если ошибка → Coordinator     │  │
│  │  Worker Img       → Если ошибка → Worker (default)│  │
│  │  Coordinator      → Если ошибка → Worker (default)│  │
│  │                                                    │  │
│  └────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────┘
```

---

## 🔄 SDLC — Обязательный процесс разработки

> **Это правило обязательно для каждой фазы, каждого шага и каждого изменения в коде.**
> Нарушение процесса = риск падения роутера (уже было).

### Цикл одного шага

```
┌─────────────────────────────────────────────────────────────┐
│ 1. 🛠 Code — изменение кода (minimal diff)                  │
│    ├── Только необходимые изменения                         │
│    ├── Не трогать то, что работает                          │
│    └── Комментарий о том, что изменилось                    │
│                                                             │
│ 2. 🧪 Test — запуск тестов                                  │
│    ├── pytest tests/phaseN/ -v    (текущая фаза)            │
│    ├── pytest tests/phase0/ -v   (фундамент)                │
│    └── Все тесты должны быть ЗЕЛЁНЫМИ                       │
│                                                             │
│ 3. 🔄 Restart — перезапуск роутера                          │
│    ├── Твоя команда в окне: Ctrl+C                          │
│    ├── Твоя команда: venv\Scripts\activate && python router.py│
│    └── Ждём сообщение: "SmartRouter запущен на ..."         │
│                                                             │
│ 4. ✅ Health Check — проверка что роутер жив               │
│    ├── curl http://localhost:8765/health → {"status":"ok"}  │
│    ├── curl http://localhost:8765/v1/models → массив моделей│
│    ├── curl POST /v1/chat/completions → 502/200 (не 404)   │
│    └── curl http://localhost:8765/admin → 200 HTML          │
│                                                             │
│ 5. 📦 Git Commit + Push — сохранение в репозиторий          │
│    ├── git add -A                                           │
│    ├── git commit -m "<message>"                            │
│    └── git push origin main                                 │
│                                                             │
│ 6. 📝 Docs — обновление документации                        │
│    ├── README.md — если изменились user-facing функции      │
│    ├── docs/ROADMAP.md — отметить шаг как выполненный      │
│    └── AGENTS.md — если изменились правила маршрутизации    │
│                                                             │
│ 7. 🤝 Согласование — ты проверяешь                          │
│    ├── Я показываю что изменилось                           │
│    ├── Ты смотришь логи / админку / Zed                     │
│    └── Ты говоришь "GO" → следующий шаг                    │
└─────────────────────────────────────────────────────────────┘
```

### Команды для быстрой проверки

```bash
# Проверка здоровья роутера (шаг 4)
curl -s http://localhost:8765/health
curl -s http://localhost:8765/v1/models | python -c "import sys,json; print('Models:', len(json.load(sys.stdin)['data']))"
curl -s -X POST http://localhost:8765/v1/chat/completions -H "Content-Type: application/json" -d '{"model":"SmartAuto","messages":[{"role":"user","content":"hi"}],"max_tokens":5}' | python -c "import sys,json; d=json.load(sys.stdin); print('Status:', 'OK' if 'choices' in d else d.get('detail','?'))"
```

### Git — правила

- **Commit после каждого шага** (не после фазы целиком)
- Сообщение: present tense, короткое, что изменилось.
- Push в master.
- Если что-то пошло не так — `git diff` → `git checkout -- <file>` для отката.

### Запасной план (если роутер упал)

Если после перезапуска роутер не работает (health → 404, логи пустые, админка не открывается):

```
1. Открой окно с router.py
2. Ctrl+C
3. Проверь нет ли ошибки в коде (SyntaxError, ImportError)
4. Запусти заново: python router.py
5. Если не помогло → откат изменений через git:
   git checkout -- router.py config.yaml admin.html
6. Перезапусти роутер снова
7. Временно → используй RouterAI напрямую в Zed settings.json
```

### Контрольные точки для каждого шага

```markdown
- [ ] 🛠 Код написан
- [ ] 🧪 Тесты проходят (pytest tests/ -v)
- [ ] 🔄 Роутер перезапущен
- [ ] ✅ /health = 200 OK
- [ ] ✅ /v1/models работает
- [ ] ✅ POST /v1/chat/completions не 404
- [ ] ✅ Админка открывается
- [ ] 📦 Git commit + push
- [ ] 📝 Документация обновлена (README / ROADMAP / AGENTS)
- [ ] 🤝 Согласовано с тобой
```

---

## 🔴 P0 — Немедленно (текущий спринт)

### ~~1.1 Quick Win: Sub-agent fallback (3 строки)~~ ❌ ОТКЛОНЁН (2026-07-01)

**Причина отклонения:** Coordinator в Zed — это не роль SmartRouter'а, а **главный thread чата**, который сам spawn'ит sub-agent'ов через `[AGENT:name]` тег. Текущая архитектура маршрутизации работает стабильно:

- Coordinator в Zed → Coordinator-модель (`routerai::minimax/minimax-m3`)
- Sub-agent `[AGENT:database]` → worker_default (`routerai::qwen/qwen3.8-27b`)
- Sub-agent `[AGENT:mobile]` → worker_img (`routerai::qwen/qwen3.7-flash`)

Heuristic "короткий system prompt → default_worker" **отклонён**, т.к. может сломать короткие Coordinator-промпты (например, через CLI). Если Coordinator забудет тег `[AGENT:name]` — лучше чинить Coordinator'а, чем скрывать баг эвристикой.

### ~~1.2 Расширение fingerprint_user_messages (естественный язык)~~ ❌ ОТКЛОНЁН (2026-07-01)

**Причина отклонения:** Fingerprinting естественного языка не нужен при рабочей схеме `[AGENT:name]` — Coordinator в Zed **всегда** отправляет тег (правило зафиксировано в `AGENTS.md`). Маршрутизация по тегу работает стабильно и однозначна; эвристика по user messages добавляет ложные срабатывания и неопределённость.

### 1.3 GET /v1/models ✅ СДЕЛАНО

Обязательный эндпоинт для Zed. Реализован в `router.py` (`GET /v1/models`), возвращает модели из `config.yaml` + кеша провайдера.

> 📌 Дальше (Phase 2): ID станут составными — `provider::model_id`.

### 1.4 Дехардкод Coordinator fallback ✅ СДЕЛАНО

**Что было:** неизвестные запросы → `mapping["coordinator"]` → GLM/Pro (дорого).
Также size-based fallback: `len(system_prompt) > 3000 → coordinator`.

**Что стало:** Coordinator-модель вынесена в `routing.json:role_models.coordinator` и меняется из админки **на лету, без перезапуска роутера**. Размер system prompt больше не влияет на маршрутизацию; fingerprinting отключён (`a711cd6`, `db9365a`).

**Эффект:** неизвестные запросы и длинные generic промпты больше не улетают на дорогую модель, а модель Coordinator можно менять без рестарта.

**Тесты:** `tests/phase1/test_dehardcode.py` — 8 тестов.

**Коммиты:** `1cfa15b`, `a711cd6`, `db9365a`

### 1.5 Атомарная запись конфигов ✅ СДЕЛАНО (2026-11)

**Что было:** `routing.json` / `config.yaml` / `.env` писались напрямую через `write_text`. Прерванная запись оставляла файл битым, и при следующем старте `_load_config()` молча вызывал `_init_default_config()` — **настройки ролей терялись безвозвратно**.

**Что стало:**
- `_atomic_write()` — запись в `*.tmp` + `flush` + `fsync` + `os.replace()` (атомарно на Windows/Linux)
- битый `routing.json` / `models_cache.json` сохраняется как `*.broken` и **не перезаписывается** дефолтами

**Тесты:** `tests/phase4/test_atomic_config.py` — 13 тестов.

**Коммит:** `04d1fd8`

### 1.6 Transport hardening ✅ СДЕЛАНО (2026-11)

**Что было:** сетевой сбой (например `CERTIFICATE_VERIFY_FAILED` от провайдера) ронял весь streaming-ответ, в лог уходило безобщее `Internal Proxy Error`, connect-таймаут отсутствовал (висящий TLS handshake держал слот 180 с).

**Что стало:**
- connect-таймаут 20 с + общий таймаут 180 с (настраиваются env)
- 3 ретрая с экспоненциальной задержкой на `ConnectError` / `ConnectTimeout` / `ReadTimeout`; в streaming — только пока клиент не получил ни одного байта
- реальная причина ошибки в SSE вместо `Internal Proxy Error`
- per-provider `verify_ssl` / `ca_bundle` — свой CA для корпоративных шлюзов

**Тесты:** `tests/phase4/test_transport_retry.py` — 13 тестов.

**Коммит:** `66204a2`

---

## 🟠 P1 — Неделя 1-2

### 2.1 Три роли: Coordinator / Worker / Worker Img

Переход от flat-списка агентов к трём ролям:

```yaml
# config.yaml (новый формат)
roles:
  coordinator:
    name: "🧠 Coordinator"
    description: "Сложные задачи, код-ревью, архитектура"
    default_model: "deepseek/deepseek-v4-pro"
    fallback_model: "deepseek/deepseek-v4-flash"
    agents: ["coordinator"]
    capabilities:
      tools: true
      images: false
      max_tokens: 1048576

  worker_default:
    name: "⚡ Worker (default)"
    description: "Технические задачи — database, api, tests, bot, services, devops"
    default_model: "deepseek/deepseek-v4-flash"
    fallback_model: "deepseek/deepseek-v4-pro"
    agents: ["database", "tests", "bot", "api", "services", "devops"]
    capabilities:
      tools: true
      images: false
      max_tokens: 1048576

  worker_img:
    name: "🖼️ Worker Img"
    description: "Задачи с изображениями — frontend, mobile, design"
    default_model: "qwen/qwen3-coder-next"
    fallback_model: "deepseek/deepseek-v4-flash"
    agents: ["frontend", "mobile", "design"]
    capabilities:
      tools: true
      images: true
      max_tokens: 262144
```

**Маппинг агентов на роли:**
```
coordinator → 🧠 Coordinator
database    → ⚡ Worker (default)
tests       → ⚡ Worker (default)
bot         → ⚡ Worker (default)
api         → ⚡ Worker (default)
services    → ⚡ Worker (default)
devops      → ⚡ Worker (default)
frontend    → 🖼️ Worker Img
mobile      → 🖼️ Worker Img
design      → 🖼️ Worker Img
```

### 2.2 Fallback Chain (продуманный)

```
Worker (default) падает с 5xx/503:
  → Пробуем Coordinator (может обработать)
  → Если Coordinator тоже падает → возвращаем ошибку

Worker Img падает с 5xx/503:
  → Пробуем Worker (default) — без изображений, но задачу сделает
  → Если Worker (default) тоже падает → возвращаем ошибку

Coordinator падает с 5xx/503:
  → Пробуем Worker (default) — упрощённая версия
  → Если Worker (default) тоже падает → возвращаем ошибку
```

**Реализация в proxy():**
```python
# Псевдокод
async def proxy(request):
    actual_model, role = smart_route_model(...)
    try:
        return await forward_to_provider(actual_model, body)
    except ProviderError:
        fallback_model = roles[role].fallback_model
        logger.warning(f"Fallback: {actual_model} → {fallback_model}")
        return await forward_to_provider(fallback_model, body)
```

### 2.3 Разделение портов

Чтение портов из config.yaml:
```yaml
server:
  router_port: 8765
  admin_port: 8766
  admin_host: "127.0.0.1"
```

Возможность запуска на одном порту (текущий режим) или на двух.

---

## 🟡 P2 — Неделя 3-4

### 3.1 Fine Tuning через админку

Для каждой из 3-х ролей в админке появляется **вкладка Fine Tuning**:

```yaml
# То, что можно настроить для каждой роли
roles:
  coordinator:
    model:
      current: "z-ai/glm-5.2"
      fallback: "deepseek/deepseek-v4-pro"
      provider: "RouterAI"
    
    # Параметры генерации
    parameters:
      temperature: 0.7         # slider 0.0 — 2.0
      top_p: 0.9               # slider 0.0 — 1.0
      max_tokens: 384000
      presence_penalty: 0.0    # slider -2.0 — 2.0
      frequency_penalty: 0.0   # slider -2.0 — 2.0
    
    # Prompt engineering
    system_prompt_prefix: |
      You are a senior architect. Focus on:
      - Decomposition of complex tasks
      - Code review and quality
      - Architecture decisions
    
    # Маршрутизация
    routing:
      priority_patterns:
        - "code.review|architecture|design.doc"
        - "декомпозици|архитектур"
      agents: ["coordinator"]
```

**UI для админки:**

```
┌─────────────────────────────────────────────────────┐
│  Roles                    │  Coordinator ▼           │
│  ─────────────────────────┤                          │
│  🧠 Coordinator            │  Model: [z-ai/glm-5.2 ▼]│
│  ⚡ Worker (default)       │  Fallback: [deepseek...]│
│  🖼️ Worker Img            │  Provider: [RouterAI ▼] │
│                            │                          │
│  Parameters                │  Temperature  ──●──── 0.7│
│                            │  Top P        ──●──── 0.9│
│                            │  Max Tokens   [384000  ]│
│                            │                          │
│  System Prompt Prefix      │                          │
│  ┌────────────────────────┐│                          │
│  │ You are a senior       ││                          │
│  │ architect. Focus on... ││                          │
│  └────────────────────────┘│                          │
│                            │                          │
│  [💾 Save Role Config]     │                          │
└─────────────────────────────────────────────────────┘
```

### 3.2 Динамические цены моделей

- Поле в админке для каждой модели: `input_price`, `output_price`
- Авто-обновление из RouterAI/OpenRouter API
- Отображение стоимости в реальном времени в логах

### 3.3 Failover между провайдерами

- RouterAI → OpenRouter при 5xx/таймауте
- Настройка в админке: приоритет, таймауты, retry policy

---

---

## 🧪 Система тестирования (per-phase)

Тесты пишутся и расширяются **последовательно**, вместе с каждой фазой. После каждой фазы — запуск тестов этой и всех предыдущих фаз.

### 🏃 Как запускать

```bash
cd smart-routing
venv\Scripts\activate
pytest tests/ -v              # Все тесты
pytest tests/ -v -k "phase1"  # Только фазу 1
pytest tests/ -v --tb=short   # Без длинных traceback
```

### Файловая структура тестов

```
tests/
├── conftest.py                 # Общие фикстуры (клиент, конфиг)
├── requirements-test.txt       # Зависимости для тестов (pytest, httpx)
├──
├── phase0/
│   ├── test_health.py          # /health, /v1/models
│   ├── test_proxy.py           # POST /v1/chat/completions (базовый)
│   ├── test_logs.py            # /logs, /stats
│   └── test_config.py          # /config (загрузка/сохранение)
│
├── phase1/
│   ├── test_dehardcode.py    # smart_route_model() — Coordinator fallback
│   ├── test_sub_agent.py     # Sub-agent без system prompt
│   │
│   └── test_providers_api.py   # /providers CRUD
│
├── phase2/
│   ├── test_roles.py           # 3 роли: Coordinator / Worker / Worker Img
│   ├── test_fallback.py        # Fallback chain (5xx → другая модель)
│   ├── test_ports.py           # Разделение портов (8765/8766)
│   └── test_admin_panel.py     # Админка (вкладки Agents, Providers, Roles)
│
├── phase3/
│   ├── test_fine_tuning.py     # API параметров ролей (temperature и т.д.)
│   ├── test_prices.py          # Динамические цены моделей
│   ├── test_provider_failover.py # RouterAI → OpenRouter при ошибке
│   └── test_blacklist.py       # API-blacklist
│
├── phase4/
│   ├── test_transport_retry.py  # Ретраи, backoff, per-provider SSL, таймауты
│   ├── test_atomic_config.py    # Атомарная запись конфигов, backup битых файлов
│   ├── test_docker.py          # Dockerfile сборка + запуск
│   ├── test_logging.py         # JSON-логи, Request ID
│   ├── test_structured_logs.py # Структурированные логи
│   └── test_perf.py            # Производительность (latency, rps)
```

### Что тестировать в каждой фазе

#### Phase 0 — Существующая функциональность (тесты до рефакторинга)

| Тест | Что проверяет | Критерий успеха |
|------|-------------|----------------|
| `test_health.py` | `GET /health` и `GET /v1/models` | 200 OK, корректный JSON |
| `test_proxy.py` | POST с валидным телом | 502 (нет ключа) или 200 (с ключом) |
| `test_logs.py` | `GET /logs`, `GET /stats` | Возвращает массив, структура корректна |
| `test_config.py` | `GET/POST /config`, сохранение в routing.json | Чтение-запись, файл создаётся |

```bash
# После Phase 0:
pytest tests/phase0/ -v
```

#### Phase 1 — Quick Wins (sub-agent fallback + fingerprint) — ❌ ОТКЛОНЕНО

> Fingerprinting отключён в 2026-07, его код **удалён** в 2026-11
> (~317 строк). Тесты этого фазы (`test_fingerprinting.py`, `test_natural_lang.py`)
> удалены вместе с кодом. Маршрутизация — только по тегу `[AGENT:name]`.

| Тест | Что проверяет | Критерий успеха |
|------|---------------|----------------|
| `test_dehardcode.py` | Неизвестный запрос → Coordinator | Корректная маршрутизация |
| `test_sub_agent.py` | Sub-agent без system prompt | Не Coordinator, а worker |
| `test_providers_api.py` | CRUD провайдеров, сохранение ключей | Создать/обновить/удалить |

```bash
# После Phase 1:
pytest tests/phase0/ tests/phase1/ -v
```

#### Phase 2 — 3 роли + Fallback

| Тест | Что проверяет | Критерий успеха |
|------|-------------|----------------|
| `test_roles.py` | Маппинг агентов на Coordinator/Worker/Worker Img | Все 10 агентов распределены |
| `test_fallback.py` | 5xx → fallback_model, цепочка падений | Лог fallback, смена модели |
| `test_ports.py` | Раздельные порты router/admin | 8765 работает, 8766 работает |
| `test_admin_panel.py` | HTML админки, JS-функции | Статус 200, скрипты не падают |

```bash
# После Phase 2:
pytest tests/ -v -k "phase0 or phase1 or phase2"
```

#### Phase 3 — Fine Tuning + Failover

| Тест | Что проверяет | Критерий успеха |
|------|-------------|----------------|
| `test_fine_tuning.py` | API температуры, промпт-префиксов | Сохраняется, применяется |
| `test_prices.py` | Изменение цен через админку | cost пересчитывается |
| `test_provider_failover.py` | Отключение RouterAI → OpenRouter | Прокси переключается |
| `test_blacklist.py` | deprecated model → 400 | Блокировка работает |

```bash
# После Phase 3:
pytest tests/ -v
```

#### Phase 4 — Transport hardening + атомарная запись (2026-11) ✅

| Тест | Что проверяет | Критерий успеха |
|------|-------------|----------------|
| `test_transport_retry.py` | Ретраи на `ConnectError` / `ConnectTimeout` / `ReadTimeout`, экспоненциальный backoff, отсутствие ретрая после отправки байтов, per-provider SSL-клиент и его кэш, честный текст ошибки в SSE | 13 тестов, без сети |
| `test_atomic_config.py` | Атомарная запись (нет `.tmp` в остатке), перезапись целиком, backup битого `routing.json` как `*.broken`, конфиг НЕ затирается дефолтами | 13 тестов |

```bash
# После Phase 4:
pytest tests/phase4/ -v
```

#### Phase 5 — Мультипровайдерность ✅ (2026-11)

| Тест | Что проверяет | Критерий успеха |
|------|---------------|-----------------|
| `test_provider_catalog.py` | Каталог моделей по провайдерам, фильтрация text→text, миграция формата кеша | 21 тест |
| `test_resolve_model_spec.py` | `provider::model_id` → `(provider, model_id)`, bare-ID → каталог → `default_provider` | 9 тестов |
| `test_provider_proxy.py` | Проксирование к правильному провайдеру, ключ из модели, `body["model"]` без префикса | 14 тестов |
| `test_currency_pricing.py` | Цены и валюты: ₽ из RouterAI, USD из OpenRouter, free для Ollama | 10 тестов |
| `test_regressions.py` | Регресс-тесты на 4 бага, найденных ручным прогоном | 16 тестов |

```bash
# После Phase 5:
pytest tests/phase5/ -v
```

**Итого: 257 тестов, все зелёные** (`pytest tests/ -q`).

Требование Python **3.10+** (union-типы в аннотациях). CI гоняет сюиту
на 3.10 / 3.11 / 3.12 / 3.13 (`.github/workflows/ci.yml`).

#### Phase 6 — Docker + Production

| Тест | Что проверяет | Критерий успеха |
|------|-------------|----------------|
| `test_docker.py` | `docker build .` + `docker run` | Контейнер стартует, /health 200 |
| `test_logging.py` | JSON-логи, Request ID | Структура, X-Request-ID в ответе |
| `test_perf.py` | 100 rps, latency < 500ms | Не падает под нагрузкой |

```bash
# Все тесты перед деплоем:
pytest tests/ -v --tb=short
```

### ⚙️ conftest.py (базовая структура)

```python
# tests/conftest.py
import pytest
from httpx import AsyncClient, ASGITransport
import sys
sys.path.insert(0, "..")

@pytest.fixture
async def client():
    """Тестовый HTTP-клиент к SmartRouter."""
    from router import app
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

@pytest.fixture
def sample_coordinator_prompt():
    return "You are the Zed coding agent. AGENTS.md, SYSTEM_CONTEXT.md, spawn_agent, VPS deploy."

@pytest.fixture
def sample_bot_prompt():
    return "You are a Telegram Bot with aiogram handlers, FSM states, inline keyboards."
```

### 🔄 Цикл разработки с тестами

Каждая фаза:

```
1. 🛠 Реализация фичи (код)
2. 🧪 Написание тестов для этой фичи (в tests/phaseN/)
3. ✅ Запуск: pytest tests/ -v
4. 📦 Коммит + Пуш
5. 🖥 Деплой на VPS
6. 🧪 Тесты на VPS: docker compose exec app pytest tests/ -v
```

### 4.2 Docker

```dockerfile
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY . .
CMD ["python", "router.py"]
```

### 4.3 Structured Logging + Metrics

- JSON-логи вместо text
- Prometheus endpoint `/metrics`
- Request ID (X-Request-ID)

### 4.4 Smart Router v2 — Agent Framework

```
skills/
├── coordinator/
│   ├── code-review.yaml
│   ├── architecture.yaml
│   └── deploy.yaml
├── worker/
│   ├── database.yaml
│   ├── api.yaml
│   ├── tests.yaml
│   └── devops.yaml
└── worker-img/
    ├── frontend.yaml
    ├── mobile.yaml
    └── design.yaml
```

### 4.5 Skill Prompting Engine

```python
class SkillEngine:
    """
    1. Определяет агента (fingerprint + scope analysis)
    2. Загружает skill.yaml
    3. Инжектирует system_prompt с пресетом роли
    4. Применяет routing rules
    """
```

---

## 📊 Приоритет выполнения

```
Сейчас ──────────────────────────────────────────────────────
🔴 P0  ├── ✅ GET /v1/models (готов)
🔴 P0  ├── ✅ Реальные цены моделей в config.yaml (была дефолтная заглушка)
🔴 P0  ├── ✅ Hot-reload server.* параметров (single_port)
🔴 P0  ├── ✅ Атомарная запись конфигов (2026-11)
🔴 P0  └── ✅ Transport hardening: ретраи + таймауты + per-provider SSL (2026-11)

Спринт 2026-11 ───────────────────────────────────────────────
🟠 P1  ├── Phase 1 — каталог моделей по провайдерам (+ фильтрация)   ✅
🟠 P1  ├── Phase 2 — resolve_model_spec: provider::model_id          ✅
🟠 P1  ├── Phase 3 — cross-provider fallback                        🟡 частично
🟠 P1  ├── Phase 4 — цены / валюты / лимиты                        🟡 частично
🟠 P1  └── Phase 5 — UX админки                                     🟡 частично

Неделя 1-2 (исторический план) ─────────────────────────────
🟠 P1  ├── Три роли: Coordinator / Worker / Worker Img          ✅
🟠 P1  ├── Fallback chain                                        ✅
🟠 P1  ├── Разделение портов                                     ✅
🟠 P1  ├── Fine tuning в админке (параметры + промпты)           ✅
🟠 P1  ├── Динамические цены моделей                             ⏳ Phase 4
🟠 P1  └── Structured Logging (JSON-логи + Request ID)          ⏳ Спринт 3

Неделя 3-4 ─────────────────────────────────────────────────
🟡 P2  ├── Provider failover (RouterAI → OpenRouter)            ⏳ Phase 3
🟡 P2  ├── Rate limiting                                         ⏳ Спринт 3
🟡 P2  ├── Тесты (pytest)                                        ✅ 257 тестов
🟡 P2  └── Docker                                                ⏳

Месяц 2+ ───────────────────────────────────────────────────
🟢 P3  ├── Переход на БД — по триггерам (история затрат / >10K моделей)
🟢 P3  ├── Smart Router v2 — Agent Framework
🟢 P3  ├── Skill Prompting Engine
🟢 P3  ├── CLI (`sr chat`)
       └── Prometheus metrics
```

> ❌ Снято с приоритета (отклонено 2026-07-01): sub-agent fallback heuristic (Step 1.1), fingerprint_user_messages — естественный язык (Step 1.2). Coordinator в Zed маршрутизирует sub-agent'ов через `[AGENT:name]` тег — эвристика не нужна и может ломать короткие Coordinator-промпты.
>
> ❌ Снято с приоритета (2026-11): переход на БД на текущем этапе — JSON остаётся (конфиг ручной и версионируемый, кеш регенерируем, статистика in-memory). БД нужна только при появлении истории затрат по дням, >1 параллельного писателя, аудит-трейла конфига или >10K моделей.

---

## 🔄 Статус выполнения

- [x] Переименование в SmartRouter
- [x] ~~System prompt fingerprinting~~ → ❌ ОТКЛОНЁН и **удалён** 2026-11 (~317 строк)
- [x] `[AGENT:name]` префикс в AGENTS.md
- [x] ~~User message fingerprinting~~ → ❌ ОТКЛОНЁН и **удалён** 2026-11
- [x] Админ-панель: логи + агенты + провайдеры
- [x] Сохранение провайдеров + API-ключей из админки
- [x] config.yaml + routing.json
- [x] GET /v1/models
- [x] Исправлен баг: `@app.post("/v1/chat/completions")` + `load_dotenv()`
- [x] **🔴 P0: Sub-agent fallback heuristic** (Step 1.1)
- [x] **🔴 P0: fingerprint_user_messages — естественный язык** (Step 1.2)
- [x] **🧪 Phase 0: 32 теста (health, proxy, config, logs)**
- [x] **🧪 Phase 1: 30 тестов (sub-agent, natural lang)**
- [x] **🔴 P0: Дехардкод Coordinator fallback** (Step 1.4, commit 1cfa15b)
- [x] **🔴 P0: Рефакторинг на 3 роли (Coordinator / Worker / Worker Img)** (Step 2.1, commit 0f3359f)
- [x] **🔴 P0: Fallback chain между ролями** (Step 2.2, commit 9263a2b)
- [x] **🟠 P1: Phase 2.5 — Управление моделями через админку** (models_cache.json, sync RouterAI API, вкладка Models, кнопка Test Routing)
- [x] **🟠 P1: Phase 2.6 — Дехардкод: единый источник правды** (routing.json role_models, авто-fallback, изоляция тестов conftest)
- [x] **🧪 Phase 2: 61 тест (roles, fallback, ports, models)**
- [x] **📊 Итого: 143 теста, все зелёные**
- [x] **🔧 Fix FastAPI startup: replace deprecated `@app.on_event("shutdown")` with `@asynccontextmanager` lifespan** (commit f8edbb0)
- [x] **🔍 Code review SmartRouter** (2026-07-01): выявлены P1-P3, подтверждена стабильная работа архитектуры `[AGENT:name]` → role mapping
- [ ] ~~🔴 Step 2.5 (sub-agent fallback heuristic)~~ → ❌ ОТКЛОНЁН 2026-07-01 (Coordinator в Zed сам маршрутизирует через `[AGENT:name]`, эвристика не нужна)
- [x] **🔌 Transport hardening: ретраи при сетевых/SSL-ошибках, connect-таймаут 20 с, per-provider `verify_ssl` / `ca_bundle`, честный текст ошибки в SSE** (commit 66204a2, 2026-11)
- [x] **🔐 P0: атомарная запись конфигов** — `*.tmp` + `os.replace()`, битый `routing.json` сохраняется как `*.broken` и не перезаписывается дефолтами (commit 04d1fd8, 2026-11)
- [x] **📚 План мультипровайдерной переработки** — [`docs/MULTIPROVIDER_PLAN.md`](MULTIPROVIDER_PLAN.md) (commit ec52f46)
- [x] **📊 Итого: 257 тестов, все зелёные** (`pytest tests/ -q`), CI на Python 3.10–3.13
- [x] **🧪 Phase 1 — каталог моделей по провайдерам** (+ фильтрация text→text, миграция кеша v1→v2, pricing-адаптеры, валюты) ✅ 2026-11
- [x] **🧪 Phase 2 — `resolve_model_spec`, ключи `provider::model_id`, провайдер определяется по модели** ✅ 2026-11
- [x] **🧹 Удаление мёртвого fingerprint-кода** (~317 строк + тесты) ✅ 2026-11
- [x] **🔑 Явная спецификация клиента = точное указание** (`provider::model` не перемаршрутизируется) ✅ 2026-11
- [x] **💱 Курс валют исправлен** — `usd_rate` как единственный источник правды (была инверсия, `total_cost` занижался в 8100 раз) ✅ 2026-11
- [x] **🧪 Сюита не зависит от локального `.env`** — CI на 4 версиях Python ✅ 2026-11
- [x] **📄 Подготовка к публикации**: MIT, README для пользователя, SECURITY.md, CONTRIBUTING.md, CI, `.gitattributes` ✅ 2026-11
- [x] **🖼 Подбор моделей под возможности роли** — vision только там, где реально приходят картинки ✅ 2026-11
- [x] **🐛 4 бага, найденных ручным прогоном** (цена чужого провайдера, смешение валют в `total_cost`, затирание ролей в `POST /config`, двойной префикс в `/v1/models`) ✅ 2026-11
- [ ] 🟠 P1: **Phase 3 — cross-provider fallback** (цепочка уже умеет уходить на другого провайдера; нужен UI для `role_fallbacks` и явная логика 5xx/таймаутов)
- [x] 🛡️ **Спринт 5 (A1–A5)** — streaming-failover, цепочки fallback, `max_tokens` на роль, формат SSE-ошибок, честный UI Fine Tuning → 2026-11 (`301 passed`)
- [x] 🐛 **Багфиксинг F1–F7** — неявный выбор OpenRouter, неотзываемый ключ, невыключаемый провайдер → закрыты 2026-11 (18 тестов в `tests/phase6/`, `275 passed`)
- [ ] 🟠 P1: **Phase 4 — остатки**: авто-курс валют (4.6), лимиты, `context_length` → cap `max_tokens` для всех провайдеров (4.7)
- [ ] 🟡 P2: **Phase 5 — UX админки — остатки**: показать курс и сумму в USD в UI, бейдж цен по провайдерам
- [ ] 🟡 P2: Rate limiting
- [ ] 🟡 P2: JSON-логи + Request ID
- [ ] 🟢 P3: **Переход на БД** — только при появлении истории расходов по дням, >1 параллельного писателя, аудит-трейла конфига или >10K моделей

---

## 🧩 Спринт 2026-11 — Мультипровайдерность

> Полный архитектурный план: **[MULTIPROVIDER_PLAN.md](MULTIPROVIDER_PLAN.md)**. Ниже — статус и принятые решения.

### Цель

Сделать SmartRouter **провайдер-независимым**: любой OpenAI-совместимый провайдер (RouterAI, OpenRouter, локальный Ollama) добавляется через админку, его модели сканируются и управляются там же, а модели свободно назначаются ролям Coordinator / Worker **без перезапуска** роутера.

### Принятые решения

| # | Вопрос | Решение |
|---|--------|---------|
| 1 | Формат ключа модели | `provider::model_id` (`::` не встречается в ID моделей) |
| 2 | Валюты | RUB и USD хранятся **раздельно**, конверсия на лету по настраиваемому курсу |
| 3 | `config.yaml: models:` | Остаётся как **ручной override цен** (ручное значение выигрывает у каталога API) |
| 4 | Провайдер без ключа (Ollama) | Флаг `requires_api_key: false` в конфиге провайдера |
| 5 | Глобальный переключатель провайдера | Переименован в `default_provider`; используется **только** как fallback для bare-ID и моделей вне каталога; из UI убирается |
| 6 | `GET /v1/models` | Возвращает составные ID (`provider::model`) |
| 7 | Состав провайдеров | `routerai`, `openrouter`, `ollama` встроены; расширяется любым OpenAI-совместимым |
| 8 | Хранилище | JSON остаётся (см. «Отклонено» ниже) |

### Статус фаз

| Фаза | Что | Статус |
|-------|-----|--------|
| **Phase 0** | Атомарная запись конфигов | ✅ 2026-11 (`04d1fd8`) |
| **Phase 1** | Каталог моделей по провайдерам: `state.models_by_provider`, адаптеры цен (`auto` / `per_token_rub` / `per_token_usd` / `free`), фильтрация text→text, миграция кеша v1→v2, `POST /models/sync` с параметром `provider`, колонка Provider в админке | ✅ 2026-11 |
| **Phase 2** | `resolve_model_spec(spec) -> (provider, model_id)`; `proxy()` берёт URL и ключ **из модели**, а не из глобального провайдера; `body["model"]` уходит без префикса `provider::`; `log_usage()` по составному ключу с валютой; `role_fallbacks` в `routing.json`; `<optgroup>` в выпадающих списках ролей | ✅ 2026-11 |
| **Phase 3** | Cross-provider fallback | 🟡 частично: цепочка fallback **уже умеет** уходить на другого провайдера (проверено: OpenRouter 503 → RouterAI 200 OK), но явного `role_fallbacks` UI пока нет |
| **Phase 4** | Цены / валюты / лимиты | 🟡 основное сделано: валюты, `by_currency`, `usd_equivalent`, ручные override'ы с привязкой к провайдеру. Осталось: авто-курс (4.6), лимиты |
| **Phase 5** | UX админки: тест соединения, счётчики моделей, фильтры | 🟡 большая часть сделана в Phase 1–2 (выбор провайдера, фильтр по провайдеру, поиск, назначение на роль, `requires_api_key` / `pricing_mode` / `extra_headers` в форме) |

### ❌ Отклонено

- ~~**Переход на БД (SQLite / Postgres) на текущем этапе**~~ — JSON остаётся: конфиг должен оставаться ручным и версионируемым в git, кеш моделей регенерируем, статистика — in-memory агрегаты. БД нужна только при появлении: истории затрат по дням, >1 параллельного писателя, аудит-трейла конфига или >10K моделей. → P3 с триггерами.
- ~~**Глобальное отключение проверки TLS**~~ — вместо этого per-provider `verify_ssl` / `ca_bundle` (реализовано в `66204a2`).

---

## 🐛 Спринт 2026-11 (2) — Багфиксинг F1–F7: «куда уходят ключи»

> **Источник:** жалоба пользователя — «откуда-то подтягивается ключ openrouter
> и туда стучится… даже после удаления по логам видно что он туда ломится».

### Что выяснили

**Реальных ключей в репозитории нет.** Проверено: `.env` никогда не был
отслеживаем в git, во **всех** объектах истории (все коммиты, все ветки)
реальных ключей нет — только плейсхолдеры (`sk-or-v1-your-key-here`,
`sk-ra-...`). Версия пользователя «может из репо» — **не подтвердилась**.

Проблема оказалась в другом: **роутер сам, неявно, выбирал OpenRouter**, и
**не давал отозвать ключ**.

| # | Механизм | Где | Что делал |
|---|----------|-----|-----------|
| 1 | **Кросс-провайдерный резолв голого ID** | `resolve_model_spec()` | Голый `model_id` искался по каталогу **всех** провайдеров. В каталоге **73 модели есть только у openrouter**, 11 содержат `flash`/`qwen` → попадали в эвристику `router.py:1049` → уникальный кандидат `openrouter` → запрос уходил на OpenRouter **с ключом пользователя** |
| 2 | **Sync-all по всем провайдерам** | `_sync_all_providers()` | «Sync всех» и `GET /models/available?refresh=true` опрашивали `openrouter.ai/api/v1/models` при каждом нажатии |
| 3 | **399 моделей openrouter в `/v1/models`** | `list_models()` | Клиентский список отдавал их все — IDE-клиент с пикером мог выбрать такую модель |
| 4 | **Ключ нельзя было отозвать** | `set_env_key()` | Удаление ключа в проекте **не существовало**. `load_dotenv()` без `override=True` → переменная окружения побеждает `.env`, а удалённый из файла ключ остаётся в `os.environ` **до перезапуска** — отсюда «даже после удаления по логам видно, что ломится» |
| 5 | **Провайдера нельзя было выключить** | `config.yaml` | Флага `enabled` не было; чтобы отключить OpenRouter, его надо было **удалить** (стирались `base_url`, `api_key_env`, `pricing_mode`, SSL-настройки) |

### Что сделано

| # | Фикс | Агент | Суть |
|---|------|-------|------|
| **F1** | `allow_cross_provider_bare_id` | api | Голый ID из клиента резолвится **только** в каталоге `default_provider`. Кросс-провайдерный подбор — только за явным флагом в `routing.json` (default `false`, fail-closed). Операторский конфиг ролей (`source="config"`) работает как раньше |
| **F2** | `enabled` у провайдера | api + devops + frontend | Обратимый выключатель. Выключенный провайдер: не синкается, не в `/v1/models`, не в fallback-цепочке, явный запрос → `400`. `default_provider` выключить нельзя |
| **F3** | `DELETE /providers/{name}/key` | api + frontend | Отзыв ключа: удаляет его из `.env` **и** из `os.environ` — **без перезапуска** роутера |
| **F4** | Sync-all по включённым | api | Выключенный провайдер → `{"status":"skipped","reason":"disabled"}`, лог уровня INFO (не ERROR) |
| **F5** | Лог выбора провайдера | api | `🔒 Голый ID 'X' доступен только у провайдеров [...]` — видно, **почему** запрос ушёл к конкретному провайдеру |
| **F6** | UI админки | frontend | Тумблер **Enabled**, кнопка **Remove key**, предупреждение «включён, но без ключа», фильтрация моделей выключенных провайдеров |
| **F7** | Тесты | tests | 18 новых тестов в `tests/phase6/` |

### Инварианты, закрытые по итогам ревью

- `default_provider` **нельзя** сделать выключенным через `POST /providers`
  (защита проверяла **предыдущее** состояние, а не итоговое);
- при `DELETE /providers/{default}` новый default выбирается **только среди
  включённых** (раньше `next(iter(...))` мог назначить выключенного);
- удаление последнего включённого провайдера → `400`, а не поломанная конфигурация.

### Итог

`275 тестов, все зелёные` (было 257). Контракт — `docs/PROVIDER_CONTRACT.md`,
раздел «Контракт спринта „Багфиксинг F1–F7“».

---

## 🛡️ Спринт 2026-11 (3) — Отказоустойчивость и контроль вывода (A1–A5)

### Что было не так

| # | Проблема | Где |
|---|----------|-----|
| **A1** | Fallback не работал в streaming. Ветка `is_stream` шла напрямую к primary-провайдеру — цепочка существовала только для non-streaming. Zed/Cline/Cursor работают в streaming → failover не срабатывал **никогда** | `proxy()` |
| **A2** | `role_fallbacks` — одна модель на роль, и все три указывали на **тот же** `routerai`. Кросс-провайдерный failover не был сконфигурирован | `routing.json` |
| **A4** | `capabilities.max_tokens` отдавался в `/roles`, но в proxy **не применялся**. Cap срабатывал только если клиент сам прислал `max_tokens` | `proxy()` |
| **A1b** | SSE-ошибки уходили строкой `data: {"error": "..."}`. При 429 клиент Zed падал: `invalid type: string "Provider error 429", expected struct ResponseStreamError` | `stream_generator()` |
| **2.1** | В Fine Tuning было **захардкожено** «(auto from RouterAI model limit)» — даже для ролей на OpenRouter. Плюс показывался `context_length`, а не применяемый cap | `admin.html:856` |

### Что сделано

| # | Задача | Результат |
|---|--------|-----------|
| A1 | Streaming-failover «до первого байта» | Переключение разрешено, пока клиенту не отправлен ни один чанк. После первого чанка — только ошибка в SSE. `log_usage` пишет **фактически использованную** модель |
| A1b | OpenAI-совместимый формат ошибок в SSE | `data: {"error": {"message", "type", "code"}}` — объект вместо строки. Хелпер `_sse_error()` |
| A2 | `role_fallbacks` как **цепочка** | Список строк; строка остаётся валидной (BC). Единая `_build_fallback_chain()` для streaming и non-streaming. `POST /config` возвращает `warnings` про модели вне каталога |
| A4 | `max_tokens` на роль | `effective = min(client_max ?? configured ?? min(cap, 16384), cap)`, где `cap = 60% × context_length`. Редактируется в Fine Tuning, хранится в `role_tuning.<role>.max_tokens` |
| A4b | Честный UI | «Context: N tokens · OpenRouter» + редактируемый «Max Tokens» с подсказкой `cap: N (60%)`. Хардкод провайдера убран (`grep -c RouterAI admin.html` → `0`) |
| A5 | 26 новых тестов | `tests/phase6/test_sprint5_*.py` — cap по провайдеру, цепочки, streaming-failover, формат SSE-ошибки |

### Итог

`301 тест, все зелёные` (было 275). Контракт — `docs/PROVIDER_CONTRACT.md`,
раздел «🛡️ Спринт 5».

> ⚠️ **Урок спринта:** ручная проверка `POST /config` без подмены
> `state.config_file` записала тестовые данные в боевой `routing.json`
> (потеряны модели и промпты ролей, файл восстановлен из git). Правило
> зафиксировано в контракте: любые проверки с `save_config()` — только
> с подменённым путём на tmp.

---

## 🐛 Известные баги (не исправлены)

| # | Баг | Где | План |
|---|-----|-----|------|
| **1** | **Каталог `models_cache.json` не ограничен по размеру** — описание моделей занимает ~1 МБ на 3 провайдера | `router.py:_build_v2_cache` | P3 (обрезать `description`) |
| **2** | **Статистика не переживает перезапуск** — in-memory агрегаты | `router.py:state.stats` | P3 (переход на БД по триггерам) |
| **3** | ~~**`role_fallbacks` не настраивается из админки**~~ — теперь редактор цепочек во вкладке ⚙️ Agents | `admin.html` | ✅ Спринт 6 |
| **4** | ~~**Курс валют статичный**~~ — теперь `PUT /currency` + кнопка «Update from CBR» (вкладка 💰 Money) | `config.yaml` | ✅ Спринт 6 |
| **5** | **Цены из `config.yaml` — глобальные или провайдер-специфичные** — при смене провайдера override надо перепривязать | `config.yaml:models:` | Документировано в README |

---

## 💰 Спринт 2026-11 (4) — «Деньги»

**Цель:** failover между провайдерами настраивается из админки; курс валют
обновляется кнопкой; расход по каждому провайдеру виден и ограничивается бюджетом.

### Что сделано

| # | Задача | Результат |
|---|--------|-----------|
| **D1** | Пустая цепочка `role_fallbacks` | `[]` / `""` = «без fallback» (fail-closed), не авто-правило |
| **D8** | Failover для pinned-моделей | флаг `cross_provider_fallback_for_explicit` (default `false`): для `role == ""` цепочка `[spec] + та же модель у других провайдеров` |
| **A3** | UI цепочек | вкладка ⚙️ Agents: упорядоченный список на роль (add / remove / ↑↓ / Clear), бейджи цены/валюты/vision, показ `warnings` |
| **M3** | Курс валют | `GET/PUT /currency`, `POST /currency/refresh` (ЦБ РФ, timeout 5 с, `502` при ошибке), единый источник `usd_rate` |
| **M5** | Бюджеты | `stats.by_provider` (в базовой валюте), `GET/PUT /budgets`, `usage.json` (переживает рестарт), enforcement `warn`/`block` (`402`) |
| **M7** | Кросс-провайдерные цепочки | `routing.json`: та же модель у другого провайдера + альтернатива |
| **M8** | Тесты | `tests/phase7/` — 27 тестов (цепочки, failover, валюта, бюджеты) |

### Итог

`328 тестов, все зелёные` (было 301). Контракт — `docs/PROVIDER_CONTRACT.md`,
раздел «💰 Спринт 6».

> ⚠️ **Урок:** отладочные вызовы `POST /config` без подмены `state.config_file`
> пишут в боевой `routing.json`. Проверки — только через тесты или с tmp-путём.

### Отложено / в roadmap

- **Переключение базовой валюты RUR ↔ USD** — `currency.base` пока фиксирована;
  UI-переключатель и пересчёт `total_cost` — отдельная задача (P2).
- SQLite-история затрат (п. 6 открытых вопросов) — отложено, бюджет живёт на `usage.json`.
- Разбиение `router.py` / `admin.html` (п. 7) — отдельный спринт.
- **Claude Code** (Anthropic Messages API / gateway) — отдельный спринт,
  после разбиения `router.py` / `admin.html`.

---

## 🧩 Бэклог после спринта 6

Явные задачи, вынесенные из спринта «Деньги». Приоритеты: 🔴 P1 — блокирует
надёжность, 🟠 P2 — продуктовое, 🟢 P3 — полировка.

| # | Задача | Приоритет | Write scope | Заметки |
|---|--------|-----------|-------------|---------|
| **B1** | `invalidate_provider_clients` вызывает `client.close()` у `httpx.AsyncClient` — такого метода нет, `AttributeError` глотается `except` → кэш-клиенты **не закрываются** (утечка соединений) | 🔴 P1 | `router.py` | Подтверждено: `hasattr(httpx.AsyncClient, "close") is False`, есть только `aclose()`. Функция синхронная → сделать async и `await`. Тест: после смены SSL-настроек старый клиент закрыт. **В работе: волна 0 спринта 7** |
| **B2** | `post_with_retry` → `raise last_exc`, где `last_exc: Exception \| None` — type-error (ветка недостижима, но код небезопасен) | 🟢 P3 | `router.py` | **Уже исправлен в коде** (`last_exc: Exception \| None = None`); остался nit `raise last_exc or RuntimeError(...)` — волна 0 спринта 7 |
| **B3** | Переключение базовой валюты **RUR ↔ USD** (`currency.base`): UI-переключатель + пересчёт `total_cost` / `by_currency` / бюджетов | 🟠 P2 | `app/state.py`, `app/usage.py`, `app/api/money.py`, `app/static/*` | **✅ Выполнено в спринте 8 (волна 1)**: display-only по D1(a) — нативные корзины `by_currency` (история не зависит от курса задним числом), `usd_equivalent` — BC-канон; при смене базы лимиты бюджетов конвертируются; UI-селект на вкладке Money; 14 тестов |
| **B4** | Разбиение `router.py` / `admin.html` + вынос из корня | 🟠 P2 | см. `docs/SPRINT7_PLAN.md` | **✅ Выполнено в спринте 7**: `admin.html` → `app/static/`, `router.py` 2811 → 76 строк (фасад), эндпоинты → `app/api/*`, runtime-файлы → `data/` |
| **B5** | Claude Code (Anthropic Messages API / gateway shim) | 🟢 P3 | `app/api/anthropic.py` | **✅ Выполнено в спринте 8**: `/v1/messages` (текст, SSE-стриминг, tools), `count_tokens`, маппинг модели по составному id. Проверено в Claude Desktop: чат и кодинг с полным tool-циклом |
| **B6** | `save_config_yaml()` переписывает `config.yaml` через `yaml.dump`: **стираются все комментарии**, ключи пересортировываются, а источником истины становится in-memory `cfg` — ручные правки файла, сделанные после старта процесса, теряются при следующем сохранении | 🟢 P3 | `app/config_io.py`, `app/state.py` | **✅ Исправлено в спринте 8**: точечная текстовая правка только `providers` / `budgets` / `currency.base` / `currency.usd_rate`; комментарии, порядок ключей, пример override'ов в `models:` и CRLF сохраняются. При отсутствии файла или сбое рендера — fallback на полный `yaml.dump`. 14 регресс-тестов |
| **B7** | `RouterState._init_default_config` вызывает `get_role_default_model`, который читает глобальный `state` — а он ещё не создан. На холодном старте без `routing.json` (или с битым) это `NameError` и падение импорта | 🟠 P2 | `app/state.py` | **✅ Исправлено в спринте 8 (волна 0)**: дефолты берутся из `get_role_config(...)` (`app/config.py`). Тест: subprocess в tmp-каталоге без `routing.json` → импорт успешен, файл создан |
| **B8** | `Ctrl+C` зависает на `shutting down`: uvicorn запущен без `timeout_graceful_shutdown`, а `lifespan` делает неограниченные `aclose()` | 🟠 P2 | `app/main.py` | **✅ Исправлено в спринте 8 (волна 0)**: `timeout_graceful_shutdown=10` в `uvicorn.run`/`Config` + `asyncio.wait_for(..., timeout=5)` вокруг `aclose` с `logger.warning`. Тесты в `tests/phase9/` |

| **B9** | `claude_shim.role_map` — сопоставление тиров Claude Code (`opus`/`sonnet`/`haiku`) ролям роутера, чтобы админка управляла кодинг-клиентом | 🟠 P2 | `app/api/anthropic.py`, `app/api/chat.py` | Сейчас явный составной id отключает роли (`role=""`), поэтому `role_fallbacks` и Fine Tuning на Claude Code не действуют. **Отложено: desktop-трек закрыт** (актуально только для CLI-тиров) |
| **B10** | Каталог содержит модели, которые провайдер листит, но не отдаёт (503 у `routerai::anthropic/claude-opus-4.1`) | 🟢 P3 | `app/api/chat.py`, `app/routing.py` | Пикер Claude Desktop предложил модель, а routerai вернул 503 → 9 ретраев и `All models failed`. Варианты: fallback на другого провайдера / фильтр каталога. **Отложено: общая устойчивость, отдельный спринт** |
| **B11** | Управление алиасами из админки: выбрать исходную модель из каталога и заменить на выбранную | 🟠 P2 | `app/api/*`, `app/state.py`, `app/static/*` | Хранение в `routing.json` (`claude_aliases`), API `GET/PUT /claude/aliases`, секция в вкладке Models. **Отложено: desktop-трек закрыт** (для Zed/CLI — по запросу) |
| **B12** | Gateway-каталог: `/v1/models` в схеме OpenRouter (`name`, `created`, `context_length`, `architecture`, `pricing`, `supported_parameters`), id `provider/vendor/model`, `GET /v1/models/{id}`, уважение выбранной клиентом модели | 🔴 P0 | `app/api/models.py`, `app/api/anthropic.py`, `app/routing.py`, `app/state.py`, `config.yaml` | Claude Desktop gateway видел только **43 модели из 759** — клиент отбрасывает записи без метаданных. `require_tools: true`. **✅ Выполнено в спринте 9 (волна 0)**; 475 тестов |

> **B1–B8** — закрыты (спринты 7–8). **B12** — выполнено в спринте 9. **B9–B11** — отложены:
> [`docs/SPRINT9_PLAN.md`](SPRINT9_PLAN.md).

---

## 🧩 Спринт 10 (план) — команда на LibreChat / LobeChat + SmartRouter

Передача в новый чат: [`docs/SPRINT10_PLAN.md`](SPRINT10_PLAN.md).

Цель: перевести 2 сотрудников (дизайнер, SMM) с syntx.ai на UI + SmartRouter.
Открытые вопросы (UI, размещение, скоуп генерации) — в §6 плана; варианты скоупа — в §7.
