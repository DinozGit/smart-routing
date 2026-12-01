# 🧩 Спринт 8 — Стабильность и Claude

> База: `main` после спринта 7. 337 тестов зелёные.
> Документ самодостаточен: его достаточно прочитать, чтобы начать работу
> без истории переписки.

## 1. Исходное состояние (после спринта 7)

Структура:

```
app/
  main.py            # FastAPI app, lifespan, /static, include_router, run()
  paths.py           # PROJECT_ROOT, DATA_DIR, STATIC_DIR, *_FILE, env_file()
  runtime.py         # http_client, _provider_clients, таймауты, ретраи
  logging_setup.py   # logger, log_buffer, RingBufferHandler
  config.py          # cfg, ROLES_CFG, PRICES, BLACKLIST, AGENT_TO_ROLE
  state.py           # RouterState, state, резолв ролей, каталог моделей
  routing.py         # resolve_model_spec, smart_route_model, fallback-цепочки
  usage.py           # log_usage, _to_base_factor
  proxy.py           # post_with_retry, invalidate_provider_clients, SSE
  api/               # admin, chat, config, logs, models, money, providers
  static/            # admin.html, admin.css, admin.js
data/                # models_cache.json, usage.json (gitignored)
router.py            # фасад на 76 строк: реэкспорт app.* + __main__
config.yaml          # провайдеры, роли, валюты, бюджеты
routing.json         # роли → модели, агент → роль, промпты
```

### Инварианты, которые нельзя ломать

1. **Граф импортов только вниз:**
   `paths → logging_setup → config → runtime → state → routing → proxy → api/* → main`.
   `app/*` никогда не импортирует `router`.
2. **Фасад `router.py`** — публичный контракт. `import router` даёт `app`, `state`,
   `cfg`, `logger`, `http_client`, `_provider_clients`, `PRICES`, `DEFAULT_MAX_TOKENS`,
   `RETRY_*`, `SERVER_CFG`, `ROUTER_PORT`, `ADMIN_PORT`, `ADMIN_HOST`, `SINGLE_PORT`,
   `_run_single_port`, `_run_dual_port`, `post_with_retry`, `get_provider_client`,
   `invalidate_provider_clients`, `resolve_model_spec`, `smart_route_model`,
   `get_role_default_model`, `get_role_fallback_model`, `get_role_fallback_models`,
   `_build_fallback_chain`, `_split_config_model_key`, `_to_base_factor`, `_sse_error`,
   `log_usage`, `RouterState`, `ADMIN_HTML_FILE`.
   `http_client` и `_provider_clients` отдаются через `__getattr__` — **не присваивать
   их в фасаде**.
3. **Пути — только `paths.*`** (атрибут модуля в момент вызова, не `from ... import`).
   Тесты патчат `app.paths.CONFIG_FILE` / `app.paths.ENV_FILE`.
4. **Изменяемые глобалы — только `runtime.*`** в момент вызова. Тесты переподставляют
   `app.runtime.http_client`.
5. **`CONFIG_FILE` фасадом не экспортируется** — чтобы старый паттерн
   `setattr(router, "CONFIG_FILE", ...)` падал, а не писал молча в боевой конфиг.
6. `python router.py` и `uvicorn router:app` — рабочие точки входа.

### Команды

```bash
venv\Scripts\python.exe -m pytest tests/ -q     # 337 passed, ~100 s
venv\Scripts\python.exe router.py               # запуск
```

## 2. Бэклог спринта

| # | Задача | Приоритет | Волна |
|---|---|---|---|
| **B8** | `Ctrl+C` зависает на `shutting down` | 🟠 P2 | 0 |
| **B7** | `_init_default_config` → `NameError` на холодном старте без `routing.json` | 🟠 P2 | 0 |
| **B3** | Переключение базовой валюты RUR ↔ USD | 🟠 P2 | 1 |
| **B5** | Claude Code (Anthropic Messages API shim) | 🟢 P3 | 2 |
| **B6** | `config.yaml` теряет комментарии при сохранении из админки | 🟢 P3 | 3 (по решению) |

## 3. Волны

### Волна 0 — Хотфиксы (0.5 дня)

**B8.** `app/main.py`: в `uvicorn.run(...)` обоих режимов добавить
`timeout_graceful_shutdown=10`; в `uvicorn.Config` для dual-port — тоже.
В `lifespan` обернуть закрытие клиентов:
```python
try:
    await asyncio.wait_for(runtime.http_client.aclose(), timeout=5)
except (asyncio.TimeoutError, Exception) as e:
    logger.warning(f"⚠️ shutdown: aclose не завершился за 5 с: {e}")
```
аналогично для `_provider_clients`. `state._save_usage()` оставить синхронным
(быстрый файловый write).

**B7.** `app/state.py`: `_init_default_config` не должен обращаться к глобальному
`state`. Дефолты брать из `ROLES_CFG` (`app/config.py`), например
`get_role_config("coordinator").get("default_model")`. Поведение при наличии
`routing.json` не меняется.

**Тесты (новая `tests/phase9/`):**
- cold start: subprocess в tmp-каталоге с `app/`, `router.py`, `config.yaml`,
  **без** `routing.json` → импорт успешен, `routing.json` создан;
- `timeout_graceful_shutdown` присутствует в вызовах `uvicorn.run`/`Config`
  (проверка через `unittest.mock.patch` на `uvicorn.run`, без реального сервера).

**devops:** удалить устаревший корневой `usage.json` (в `data/usage.json` уже
актуальная копия), проверить `git status`.

DoD: Ctrl+C завершает процесс ≤ ~10 с; импорт без `routing.json` не падает;
337 + новые тесты зелёные.

### Волна 1 — B3: базовая валюта RUR ↔ USD (1–1.5 дня)

Требуется решение **D1** (§7) о семантике.

Контракт (при варианте «display-only», рекомендуемом):
- `GET /currency` → `{base, usd_rate, source, updated_at}` (без изменений);
- `PUT /currency` принимает `{usd_rate?: float, base?: "RUB"|"USD"}`;
- `base` меняет `cfg["currency"]["base"]` и `state.stats["currency"]`,
  **не пересчитывая** накопленные `total_cost` / `by_currency`
  (они хранятся в исходной валюте записи, `usd_equivalent` — канонический);
- `GET /stats` и `GET /budgets` отдают `base_currency` и пересчитанные
  `remaining` / `percent` в базовой валюте;
- админка (вкладка 💰 Money): переключатель RUB/USD, бейдж текущей базы,
  перерисовка сумм без перезагрузки.

Агенты: `api` (`app/api/money.py`, `app/state.py`), `frontend`
(`app/static/admin.js` + `admin.html`), `tests` (`tests/phase9/`).
Контракт фиксируется до параллельного запуска.

### Волна 2 — B5: Claude Code (2–3 дня)

Требуется решение **D2** (§7) об объёме.

Шим Anthropic Messages API:
- `POST /v1/messages` в `app/api/anthropic.py` (отдельный роутер);
- заголовки: `x-api-key` / `anthropic-version` (не валидируем жёстко, но принимаем);
- маппинг модели: `model` из запроса Claude Code (`claude-*`) → составной
  `provider::model` через новую секцию конфига, например:
  ```yaml
  claude_shim:
    model: "routerai::deepseek/deepseek-v4.1-flash-1017"
  ```
  (fallback — модель роли `coordinator`);
- трансляция `messages` / `system` / `max_tokens` / `temperature` в OpenAI-формат;
- обратная трансляция ответа в Anthropic-формат:
  `{id, type:"message", role:"assistant", model, content:[{type:"text",text}], stop_reason, usage:{input_tokens,output_tokens}}`;
- **streaming обязателен** (Claude Code без него не работает): SSE-события
  `message_start`, `content_block_start`, `content_block_delta`, `content_block_stop`,
  `message_delta`, `message_stop`;
- **tools** (`tool_use` / `tool_result` ↔ OpenAI `tools` / `tool_calls`) —
  отдельный подшаг, без него Claude Code бесполезен для работы с файлами.

Разбить на два шага: 2a — транспорт + текст + стриминг; 2b — tools.

### Волна 3 — B6 и финализация

Решение D3: (a) признать `config.yaml` machine-managed (комментарии → docs),
(b) вынести админские override'ы в отдельный файл. Вариант (c) `ruamel.yaml`
отклонён — ломает инвариант «5 зависимостей».

Далее: полный прогон, ручной чек-лист, коммит, пуш.

## 4. DoD спринта 8

- [ ] Ctrl+C завершает сервер без `taskkill`.
- [ ] Холодный старт без `routing.json` не падает.
- [ ] Базовая валюта переключается из админки, суммы и бюджеты пересчитываются.
- [ ] `POST /v1/messages` отвечает в Anthropic-формате (stream и non-stream).
- [ ] Claude Code выполняет хотя бы один tool-call через шим (если D2 = full).
- [ ] 337 + новые тесты зелёные после каждой волны.
- [ ] `import router` совместим, `python router.py` работает.

## 5. Риски

| Риск | Митигация |
|---|---|
| Правка `lifespan` ломает штатное завершение | тест на наличие таймаута + ручной Ctrl+C |
| B3 меняет семантику `total_cost` (исторические суммы) | хранить суммы в валюте записи, `usd_equivalent` — канонический; решение D1 |
| B5: Anthropic SSE сильно отличается от OpenAI | отдельный транслятор событий + тесты на потоковые чанки |
| B5: tools-маппинг ломает Claude Code | шаг 2b отдельно, ручная проверка на реальном Claude Code |
| `yaml.dump` продолжает стирать комментарии | решение D3 до волны 1 (B3 увеличит частоту сохранений) |

## 6. Решения (зафиксированы)

| # | Вопрос | Решение | Статус |
|---|---|---|---|
| **D1** | Семантика переключения базы валют | **(a) display-only**: суммы хранятся в валюте записи, `usd_equivalent` — канонический; `base` влияет на отображение и бюджеты | ✅ |
| **D2** | Объём B5 | **(b) с tools**, двумя подшагами: 2a — текст + стриминг, 2b — `tool_use`/`tool_result` | ✅ |
| **D3** | B6 | **Исправлен иначе**: точечная текстовая правка `config.yaml` без новых зависимостей — комментарии и форматирование сохраняются | ✅ выполнено |
| **D4** | Модель для шима | фиксированная `claude_shim.model` + fallback на роль `coordinator` | ✅ |

## 7. Ручная проверка

1. `Ctrl+C` в консоли роутера → процесс завершается ≤ 10 с, `data/usage.json` сохранён.
2. Удалить `routing.json` (в копии проекта) → `python router.py` стартует, файл создан.
3. 💰 Money → переключить базу RUB ↔ USD → суммы, бюджеты и бейдж обновились без рестарта.
4. `curl -X POST /v1/messages` с телом Anthropic → корректный ответ; со `stream:true` — SSE-события.
5. Claude Code с `ANTHROPIC_BASE_URL=http://127.0.0.1:8765` → выполняет простой tool-call.

## 8. Статус

| Волна | Статус | Что сделано |
|---|---|---|
| 0 — B7, B8 | ✅ | `timeout_graceful_shutdown=10`, ограниченный `aclose`, дефолты ролей из `config.yaml`; 6 тестов в `tests/phase9/` |
| 0.5 — B6 | ✅ | `app/config_io.py`: точечная правка `providers`/`budgets`/`currency`, комментарии и CRLF сохраняются; 14 тестов |
| 1 — B3 | ✅ | display-only: нативные корзины `by_currency`, лимиты бюджетов конвертируются при смене базы, UI-селект RUB/USD; 14 тестов |
| 2 — B5 | ✅ | 2a: `POST /v1/messages` (текст + SSE), `count_tokens`, маппинг модели. 2b: `tools` ↔ `tool_use`/`tool_calls`, включая `input_json_delta` в стриме. Проверено на реальном провайдере: полный цикл tool_use → tool_result → ответ, non-stream и stream. 40 тестов |

Текущий прогон: **422 passed**.

**Спринт 8 закрыт.** Проверено руками в Claude Desktop: чат (Haiku по выбору в пикере) и кодинг-режим (Read / Bash / Write с полным tool-циклом).

Известное ограничение: явный составной id отключает ролевые настройки (`role=""`) — см. **B9** в `docs/ROADMAP.md`.

Стоимость: кодинг-клиент переотправляет весь контекст (161k токенов) на каждый ход; при 0.105 ₽/1k на Haiku это ~18 ₽ за запрос. Дешёвые модели — в 9 раз дешевле (0.0117 ₽/1k).
