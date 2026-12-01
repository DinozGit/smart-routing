# 🧩 Спринт 9 — Алиасы, роли в кодинге, каталог

> База: `main` после спринта 8. **429 тестов**, Claude Desktop проверен руками
> (чат + кодинг с tool-циклом). Документ самодостаточен.

## 0. Старт в новом чате

**Состояние:** `main` @ `fc2da86`, дерево чистое, **429 тестов зелёные**.
Спринт 8 закрыт и проверен руками в Claude Desktop (чат + кодинг с tool-циклом).

**Что уже работает:**

- OpenAI-протокол: `/v1/chat/completions`, `/v1/models`.
- Anthropic-протокол: `/v1/messages` (текст, SSE-стриминг, tools), `/v1/messages/count_tokens`.
- Алиасы: `config.yaml` → `claude_shim.aliases` (Anthropic-id → любая модель).
- Админка на `/admin`, учёт стоимости, бюджеты, fallback-цепочки ролей.

**Решения спринта 9 (приняты):**

| # | Решение |
|---|---|
| D1 | Алиасы хранить в `routing.json` (`claude_aliases`), чтение — с фолбэком на `config.yaml` |
| D2 | Добавить роль `worker_fast` для тира haiku (сабагенты Claude Code) |
| D3 | При 5xx/503 на явной модели — кросс-провайдерный fallback |

**Первые шаги (волна 0, B9):**

1. `config.yaml` → `roles.worker_fast` (name, description, default_model, agents: []).
2. `routing.json` → миграция: добавить `worker_fast` в `role_models`, если ключа нет
   (иначе роль будет без модели в админке).
3. `app/api/anthropic.py` → `role_map` + проброс `_role` внутрь.
4. `app/api/chat.py` → `pop("_role")` до сборки тела и использовать для tuning/fallback.
5. Тесты: `tests/phase11/` (новый каталог под спринт 9).

**Команды:**

```bash
venv\Scripts\python.exe -m pytest tests/ -q     # 429 passed, ~2.5 мин
venv\Scripts\python.exe router.py               # запуск
```

**Инварианты (полный список — `docs/SPRINT8_PLAN.md` §1):**

- граф импортов только вниз; `app/*` не импортирует `router`;
- `router.py` — фасад: не присваивать `http_client` в нём;
- пути — `app.paths.*`, изменяемые глобалы — `app.runtime.*`, в момент вызова;
- тесты патчат `app.paths` / `app.runtime` / `app.proxy`, а не фасад;
- `config.yaml` пишется только через `app/config_io.py` (комментарии сохраняются).

## 1. Исходное состояние

- `app/` — 16 модулей, `router.py` — фасад (76 строк), два клиентских протокола:
  OpenAI (`/v1/chat/completions`) и Anthropic (`/v1/messages`).
- Anthropic-шим: текст, SSE-стриминг, tools, `count_tokens`, маппинг модели.
- В `config.yaml` есть `claude_shim.model` и `claude_shim.aliases`
  (сейчас все Anthropic-id → `routerai::deepseek/deepseek-v4.1-flash-1017`).
- Замеренная стоимость: **0.0119 ₽/1k** входных токенов (deepseek) против
  **0.1055 ₽/1k** (haiku через routerai) — разница 8.9×.

Инварианты (кратко, полный список — в `docs/SPRINT8_PLAN.md` §1):
граф импортов только вниз; `router.py` — публичный фасад; пути через
`app.paths.*`; изменяемые глобалы через `app.runtime.*`; тесты патчат `app.*`.

## 2. Задачи

| # | Задача | Приоритет | Волна |
|---|---|---|---|
| **B9** | `claude_shim.role_map`: тиры Claude Code (`opus`/`sonnet`/`haiku`) → роли роутера, чтобы админка управляла кодинг-клиентом | 🟠 P2 | 0 |
| **B11** | Управление алиасами из админки: выбрать исходную модель из каталога, заменить на выбранную | 🟠 P2 | 1–2 |
| **B10** | Каталог содержит модели, которые провайдер листит, но не отдаёт (503 у `claude-opus-4.1`) | 🟢 P3 | 3 |

## 3. Волны и агенты

| Волна | Содержание | Агенты | Write scope |
|---|---|---|---|
| **0** | B9: `role_map` + проброс роли внутрь | `api`, `tests` | `app/api/anthropic.py`, `app/api/chat.py`, `tests/` |
| **1** | B11 backend: API алиасов + персист | `api`, `tests` | `app/api/*`, `app/state.py`, `tests/` |
| **2** | B11 frontend: секция Aliases в админке | `frontend` | `app/static/*` |
| **3** | B10: поведение при 503 на явной модели | `api`, `tests` | `app/api/chat.py`, `app/routing.py`, `tests/` |
| **4** | Финализация | `coordinator` | `docs/`, `README.md` |

## 4. Контракты

### 4.1 B9 — `role_map`

```yaml
claude_shim:
  role_map:
    opus: coordinator
    sonnet: worker_default
    haiku: worker_fast      # новая роль для сабагентов
```

Роль `worker_fast` добавляется в `config.yaml` (`roles.worker_fast`) и
в `routing.json` (`role_models.worker_fast` + миграция при старте).
Смысл: у сабагентов Claude Code — отдельная, более дешёвая модель,
которую можно менять из админки независимо от coordinator.

Порядок резолва модели в шиме:

```
aliases (exact) → aliases (bare id) → role_map (по имени claude-*/тира)
→ составной id как есть → claude_shim.model → роль coordinator
```

Когда сработал `role_map`, шим передаёт внутрь явный признак роли
(`body["_role"] = "<role>"`). `app/api/chat.py` его вычитывает и **удаляет
до отправки провайдеру**, а роль использует для:

- `role_tuning` (temperature, max_tokens, system prompt prefix);
- `role_fallbacks` — цепочка из вкладки Agents;
- `max_tokens` cap по контексту модели.

Это и есть «агентская схема в кодинге»: главный агент Claude Code → роль
coordinator, его сабагенты (тир haiku) → worker-роль.

### 4.2 B11 — хранение и API алиасов

**Решение D1:** алиасы живут в `routing.json` (`claude_aliases`), а не в
`config.yaml`. Причины: `routing.json` уже правится админкой через
`state.save_config`, это JSON без проблемы комментариев, и не нужно расширять
`config_io`. Для совместимости шим читает: `routing.json.claude_aliases` →
`config.yaml.claude_shim.aliases`.

API:

```
GET /claude/aliases
  → {"aliases": {"<source>": "<target>"}, "source": "routing.json"|"config.yaml"}

PUT /claude/aliases
  body: {"aliases": {"<source>": "<target>", ...}}
  валидация:
    - source — непустая строка;
    - target содержит "::" и провайдер существует в state.providers;
    - пустой объект допустим (сброс всех алиасов);
  → {"status": "ok", "count": N}
```

Персист — `await state.save_config({"claude_aliases": {...}})`, затем
`state.config` уже содержит новые значения.

### 4.3 B11 — UI

Вкладка **Models** (рядом с каталогом) — секция **🔀 Model aliases**:

- таблица `source → target` с кнопкой удаления строки;
- «Add alias»: `source` — select из каталога, отсортированный по `created`
  (старые модели сверху — ровно те, что предлагает Claude Desktop),
  `target` — select из всех моделей каталога;
- кнопка «Save aliases» → `PUT /claude/aliases`, затем перерисовка;
- подсказка: «клиент видит source, роутер вызывает target».

### 4.4 B10 — 503 на явной модели

Варианты (решение D3):

| Вариант | Что делает |
|---|---|
| (a) fallback | при 5xx/503 на явной модели пробовать ту же модель у другого провайдера (флаг `cross_provider_fallback_for_explicit`, сейчас `false`) |
| (b) фильтр | помечать в каталоге модели, которые уже отдавали 5xx, и не показывать в `/v1/models` |
| (c) оба | fallback + пометка |

Рекомендация: **(a)** — дешево и сразу убирает «9 ретраев → All models failed».

## 5. DoD спринта 9

- [ ] Claude Code в кодинге использует модель роли coordinator; сабагенты — `worker_fast`.
- [ ] Роль `worker_fast` видна в админке (Agents / Fine Tuning) и имеет свою модель.
- [ ] Цепочка `role_fallbacks` из админки срабатывает в кодинге (проверить на отключённом провайдере).
- [ ] В админке можно добавить/удалить алиас, изменения переживают рестарт.
- [ ] Явная модель с 503 не валит запрос целиком (fallback или внятная ошибка).
- [ ] 429 + новые тесты зелёные после каждой волны.
- [ ] `import router` совместим, `python router.py` работает.

## 6. Риски

| Риск | Митигация |
|---|---|
| `_role` утечёт в тело запроса к провайдеру | `pop` до сборки тела + тест на отсутствие ключа |
| `role_map` молча меняет поведение существующих клиентов | порядок резолва: aliases → role_map → pass-through; тесты на каждый шаг |
| PUT алиасов позволит подсунуть произвольный провайдер | валидация target по `state.providers` |
| Перенос алиасов в `routing.json` ломает текущий `config.yaml` | чтение из двух мест, приоритет `routing.json` |
| UI перезапишет `config.yaml` целиком | алиасы в `routing.json`; `config.yaml` не трогаем |

## 7. Открытые решения

| # | Вопрос | Решение | Статус |
|---|---|---|---|
| **D1** | Где хранить алиасы | **`routing.json`** (`claude_aliases`), чтение с фолбэком на `config.yaml` | ✅ принято |
| **D2** | Роли для тиров | **(b)** добавить `worker_fast` в `config.yaml` для тира haiku | ✅ принято |
| **D3** | Поведение при 503 на явной модели | **(a) fallback** на другого провайдера | ✅ принято |

## 8. Ручная проверка

1. В админке → Models → Model aliases: добавить `anthropic/claude-opus-4.1` → `routerai::deepseek/deepseek-v4.1-flash-1017`, сохранить, перезапустить роутер, убедиться, что алиас пережил рестарт.
2. Claude Code, кодинг: выбрать Opus → в логах `🔀 alias:` и `💰` по целевой модели.
3. Включить `role_map` и `role_fallbacks` для coordinator → отключить routerai → запрос должен уйти на второго провайдера (строка `🔄 Повтор`/fallback в логах).
4. Выбрать модель, которая отдаёт 503 → запрос не должен падать после 9 ретраев.
