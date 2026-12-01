# 🧩 Спринт 9 — Алиасы, роли в кодинге, каталог

> База: `main` после спринта 8. **429 тестов**, Claude Desktop проверен руками
> (чат + кодинг с tool-циклом). Документ самодостаточен.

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
    haiku: worker_default
```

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

- [ ] Claude Code в кодинге использует модель роли coordinator; сабагенты — worker-роль.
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

| # | Вопрос | Варианты | Рекомендация |
|---|---|---|---|
| **D1** | Где хранить алиасы | `routing.json` / `config.yaml` | **routing.json** |
| **D2** | Роли для тиров | (a) 3 существующие роли; (b) добавить `worker_fast` в `config.yaml` для тира haiku | **(b)**, если нужен отдельный дешёвый тир для сабагентов |
| **D3** | Поведение при 503 на явной модели | fallback / фильтр / оба | **(a) fallback** |

## 8. Ручная проверка

1. В админке → Models → Model aliases: добавить `anthropic/claude-opus-4.1` → `routerai::deepseek/deepseek-v4.1-flash-1017`, сохранить, перезапустить роутер, убедиться, что алиас пережил рестарт.
2. Claude Code, кодинг: выбрать Opus → в логах `🔀 alias:` и `💰` по целевой модели.
3. Включить `role_map` и `role_fallbacks` для coordinator → отключить routerai → запрос должен уйти на второго провайдера (строка `🔄 Повтор`/fallback в логах).
4. Выбрать модель, которая отдаёт 503 → запрос не должен падать после 9 ретраев.
