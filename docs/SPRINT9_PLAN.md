# 🧩 Спринт 9 — Gateway-каталог (B12) · desktop-трек закрыт

> База: `main` @ `6e7a4cc` + волна 0 в рабочем дереве (не закоммичена).
> **475 тестов зелёные** (проверено). Документ самодостаточен: его достаточно
> открыть в новом чате.

## 0. Итог спринта

**Сделано — B12 (gateway-каталог):**

- `/v1/models` в схеме OpenRouter: `name`, `display_name`, `created`/`created_at`,
  `context_length`, `architecture`, `pricing` + `pricing_1m`, `top_provider`,
  `supported_parameters`, `capabilities`, `total_count`, `links`.
- `GET /v1/models/{id}` (path/composite/bare), неизвестный — 404 в OpenAI-формате.
- Роутинг уважает выбор клиента: `explicit` → `[AGENT:tag]` → каталог → `flash/qwen` → coordinator.
- Cross-provider bare id: default → единственный → первый enabled (disabled отфильтрованы).
- Шим пропускает новые wire-id (`provider/vendor/model`, bare из каталога) без подмены.
- Конфиг `claude_gateway`: `require_tools`, `id_format` (`provider/vendor/model` | `bare`),
  `hide_degraded`.

**Закрыто — Claude Code Desktop + SmartRouter.**

Клиент для «кастомных» gateway показывает только Claude-семейство. Проверено на живом
клиенте: `provider/vendor/model` → 46 моделей, `bare` → 26 (дедуп Anthropic), **все —
Anthropic**. Payload'ом не лечится (см. §3). Desktop используем с Anthropic напрямую.

**Работает без desktop:**

- **Zed + SmartRouter** — полный каталог всех enabled-провайдеров, выбор любой модели.
- **Claude Code CLI + шим** (`ANTHROPIC_BASE_URL` + `ANTHROPIC_DEFAULT_*_MODEL` = составные id) —
  проверено в спринте 8: чат и кодинг с tool-циклом.

**Отложено (не входит в спринт 9):**

| # | Задача | Почему отложено | Когда вернуть |
|---|---|---|---|
| B11 | Алиасы из админки | мотивировано desktop-треком | если нужен ренейминг/курирование для Zed/CLI |
| B9 | `worker_fast` + `role_map` | тиры нужны desktop/CLI | если используем CLI-тиры |
| B10 | 503-fallback + `degraded` | общая устойчивость, не срочно | отдельным небольшим спринтом |

**Команды:**

```bash
# bash (Git Bash / MSYS) — прямые слэши:
venv/Scripts/python.exe -m pytest tests/ -q     # 475 passed, ~3 мин
venv/Scripts/python.exe router.py               # запуск

# cmd/PowerShell:
venv\Scripts\python.exe -m pytest tests/ -q
venv\Scripts\python.exe router.py

# каталог
curl -s http://127.0.0.1:8765/v1/models | python -m json.tool
```

**Инварианты** (полный список — `docs/SPRINT8_PLAN.md` §1):

- граф импортов только вниз; `app/*` не импортирует `router`;
- `router.py` — фасад: не присваивать `http_client` в нём;
- пути — `app.paths.*`, изменяемые глобалы — `app.runtime.*`, в момент вызова;
- тесты патчат `app.paths` / `app.runtime` / `app.proxy`, а не фасад;
- `config.yaml` пишется только через `app/config_io.py` (комментарии сохраняются);
- `models_cache.json` — генерируемый, в `.gitignore`; не коммитить.

## 1. Контракт B12 (реализовано)

### 1.1 `GET /v1/models`

Ответ:

```json
{"object": "list", "data": [{"...": "..."}], "total_count": 407, "links": {"next": null}}
```

Entry:

```json
{
  "id": "routerai/deepseek/deepseek-v4.1-flash-1017",
  "object": "model",
  "type": "model",
  "canonical_slug": "routerai/deepseek/deepseek-v4.1-flash-1017",
  "name": "DeepSeek: V4.1 Flash",
  "display_name": "RouterAI · DeepSeek: V4.1 Flash",
  "created": 1767225600,
  "created_at": "2026-01-01T00:00:00Z",
  "description": "…",
  "context_length": 1048576,
  "architecture": {
    "modality": "text->text",
    "input_modalities": ["text"],
    "output_modalities": ["text"],
    "tokenizer": "Other",
    "instruct_type": null
  },
  "pricing": {"prompt": "0.00000014", "completion": "0.00000055", "currency": "RUB"},
  "pricing_1m": {"input": 0.14, "output": 0.55, "currency": "RUB"},
  "top_provider": {"context_length": 1048576, "max_completion_tokens": null, "is_moderated": false},
  "supported_parameters": ["tools", "tool_choice", "temperature"],
  "capabilities": {"tools": true, "images": false, "reasoning": false},
  "owned_by": "routerai",
  "provider": "routerai"
}
```

Правила:

- `id` = `{provider}/{model_id}` (`provider/vendor/model`, если `model_id` содержит `/`).
  `id_format: "bare"` → `{model_id}`; дубли между провайдерами схлопываются с приоритетом
  `state.default_provider`; `model_id` без `/` (ollama) остаётся `provider/model_id`.
- `created`: из кэша, иначе `provider_last_sync`, иначе 0; `created_at` — ISO-8601 UTC или null.
- `pricing.prompt/completion` — за 1 токен строкой; `pricing_1m` — за 1M.
- `capabilities`: `tools` = `"tools" in supported_parameters`;
  `images` = `"image" in input_modalities`; `reasoning` = `"reasoning" in supported_parameters`.
- `require_tools` (default true): из кэша исключаются только записи с **непустым**
  `supported_parameters` без `tools`; пустой/отсутствующий — «неизвестно» и включается.
  Модели из `config.yaml:models` включаются всегда (операторский override).
- Провайдеры с `enabled:false` исключаются; дубли по id схлопываются; сортировка по `display_name`.
- `total_count = len(data)`; пустой кэш → только config-модели + warning.

### 1.2 `GET /v1/models/{model_id:path}`

- Возвращает entry (объект, не обёрнутый в `data`).
- Принимает `provider/vendor/model`, `provider::vendor/model`, bare `vendor/model`.
- Порядок матчинга: точное совпадение `id` → provider-hint → при неоднозначности `default`.
- Неизвестный → `404` `{"error":{"message":"Model not found","type":"invalid_request_error","code":"model_not_found"}}`.

### 1.3 Роутинг

Порядок: `explicit provider::model` → `provider/vendor/model` (первый сегмент ∈ `state.providers`
**и** остаток есть в каталоге; пустой каталог — доверяем) → `[AGENT:tag]` → попадание bare id
в каталог (`role=""`) → `flash/qwen` → coordinator.

Bare id, найденный в каталоге: кандидаты — только enabled-провайдеры;
default → единственный → первый enabled → default.

### 1.4 Шим

`_resolve_internal_model`: `::` → как есть; `provider/vendor/model` (провайдер известен) → как есть;
bare из каталога → как есть; иначе `claude_shim.model`. Шим вызывает `/v1/chat/completions`
in-process, поэтому наследует роутинг/fallback.

### 1.5 Конфиг

```yaml
claude_gateway:
  require_tools: true
  id_format: "provider/vendor/model"
  hide_degraded: false
```

## 2. Тесты

- Полный набор: **475 passed**.
- `tests/phase11/` — 46 тестов: каталог, `require_tools`, lookup, роутинг, шим,
  `created`, bare-формат, edge-case коллизии id с именем провайдера, изоляция `config.yaml`.
- По ходу найдены и исправлены два расхождения с контрактом: path-форма сверяется
  с каталогом; bare id выбирает только enabled-провайдера.
- Исправлен баг изоляции: тесты вызывали `save_config_yaml` и переписывали реальный
  `config.yaml`; теперь `paths.CONFIG_FILE` подменяется на tmp + регресс-тест.

## 3. ADR: почему desktop-трек закрыт

| Режим `id_format` | Discovery | Комментарий |
|---|---|---|
| `provider/vendor/model` | **46** | все `claude-*`, routerai + openrouter |
| `bare` (`vendor/model`) | **26** | те же модели, дубли между провайдерами схлопнуты |

Выводы:

- Метаданные сработали (в пикере появились `name`/`description`/провайдер), но
  **клиент оставляет только Anthropic-модели**.
- Форма id не влияет: 46 → 26 — ровно дедуп Anthropic-записей.
- Причина — политика клиента для «кастомных» gateway (`127.0.0.1` не в allowlist
  доверенных, как `openrouter.ai`). Payload'ом не лечится.
- Inference-тест клиента при этом ходит на `routerai/anthropic/claude-haiku-4.5` —
  3-сегментные id он вызывать умеет.

**Решение:** не тратить силы на обход; desktop — с Anthropic напрямую; SmartRouter —
для Zed/CLI/OpenAI-совместимых клиентов.

## 4. Что дальше

- Закоммитить волну 0 (B12 + тесты + доки).
- Основной клиент — Zed; каталог `/v1/models` теперь полноценный.
- Отложенный бэклог (B9/B10/B11) — отдельными задачами по запросу.
