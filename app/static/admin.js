            // ========== State ==========
            let currentLevel = "INFO";
            let autoRefresh = true;
            let refreshTimer = null;
            let availableModels = [];
            let currentConfig = {};
            let rolesConfig = {};

            // Multi-provider state
            let providersInfo = {}; // name -> provider config (GET /providers)
            let activeProviderName = ""; // default provider (fallback for bare IDs)
            let providerKeys = {}; // name -> api key entered in this admin UI
            let modelsByProvider = {}; // name -> [catalog entries]
            let modelsFlat = []; // flat catalog entries
            let providerSyncInfo = {}; // name -> {last_sync, count}
            let modelsFilterProvider = "";
            let modelsFilterText = "";

            const MODEL_SEPARATOR = "::";

            // ========== Helpers ==========
            function escapeHtml(value) {
                return String(value == null ? "" : value).replace(
                    /[&<>"']/g,
                    (ch) =>
                        ({
                            "&": "&amp;",
                            "<": "&lt;",
                            ">": "&gt;",
                            '"': "&quot;",
                            "'": "&#39;",
                        })[ch],
                );
            }

            // Символ валюты по её коду: RUB → ₽, USD → $, EUR → €, NONE → "".
            // Для неизвестного кода возвращается сам код (" CODE "), чтобы сумму
            // нельзя было спутать с другой валютой.
            function currencySymbol(code) {
                const map = { RUB: "₽", USD: "$", EUR: "€", NONE: "" };
                const key = String(code || "RUB").toUpperCase();
                if (Object.prototype.hasOwnProperty.call(map, key)) {
                    return map[key];
                }
                return " " + key + " ";
            }

            // Подпись валюты для списков: символ, а если символа нет (NONE) — код.
            function currencyLabel(code) {
                const key = String(code || "RUB").toUpperCase();
                const symbol = currencySymbol(key).trim();
                return symbol || key;
            }

            // Сумма с символом валюты (символ перед суммой).
            // Если символа нет (NONE) — только число.
            function formatMoney(code, text) {
                const symbol = currencySymbol(code).trim();
                return symbol ? symbol + " " + text : text;
            }

            // Сумма с символом валюты (символ после суммы) — для таблицы моделей.
            function formatMoneySuffix(code, text) {
                const symbol = currencySymbol(code).trim();
                return symbol ? text + " " + symbol : text;
            }

            function formatPrice(m) {
                const inp = Number(m.input_price_1m || 0).toFixed(2);
                const out = Number(m.output_price_1m || 0).toFixed(2);
                return formatMoneySuffix(m.currency, inp + " / " + out);
            }

            function formatPriceCompact(m) {
                const inp = Number(m.input_price_1m || 0).toFixed(2);
                const out = Number(m.output_price_1m || 0).toFixed(2);
                return formatMoneySuffix(m.currency, inp + "/" + out);
            }

            function formatContext(ctx) {
                if (!ctx) return "—";
                if (ctx >= 1000000) return (ctx / 1000000).toFixed(1) + "M";
                return Math.round(ctx / 1000) + "K";
            }

            function providerDisplayName(name) {
                const p = providersInfo[name];
                return (p && p.display_name) || name || "";
            }

            function providerLabel(name) {
                const disp = providerDisplayName(name);
                return disp && disp !== name
                    ? disp + " (" + name + ")"
                    : disp;
            }

            /**
             * Подпись модели в табличном месте (маппинг агентов):
             * тот же составной ключ "provider::model_id", что в опциях
             * селектов и в routing.json — единый стиль, провайдер не
             * теряется. Голые model_id из старых конфигов приводятся
             * через toCompositeSpec (как это делает селект).
             */
            function prettyModel(value) {
                const raw = String(value || "");
                if (!raw) return "";
                return toCompositeSpec(raw);
            }

            // ========== Tab switching ==========
            function switchTab(name) {
                document
                    .querySelectorAll(".tab")
                    .forEach((t) =>
                        t.classList.toggle("active", t.dataset.tab === name),
                    );
                document
                    .querySelectorAll(".tab-content")
                    .forEach((t) =>
                        t.classList.toggle("active", t.id === "tab-" + name),
                    );
                if (name === "agents") {
                    loadAgentConfig();
                    displayCurrentConfig();
                }
                if (name === "models") loadModelsList();
                if (name === "tuning") loadTuning();
                if (name === "money") loadMoney();
            }

            // ========== Fallback chains (role_fallbacks) ==========
            let fallbackState = {
                coordinator: [],
                worker_default: [],
                worker_img: [],
            };

            function chainOptionsHtml(selectedSpec) {
                let html = '';
                const names = Object.keys(modelsByProvider).sort();
                names.forEach(function (name) {
                    if (providersInfo[name] && providersInfo[name].enabled === false)
                        return;
                    const models = (modelsByProvider[name] || []).slice();
                    models.sort(function (a, b) {
                        return String(a.id || '').localeCompare(String(b.id || ''));
                    });
                    if (!models.length) return;
                    let opts = '';
                    models.forEach(function (m) {
                        const spec = name + MODEL_SEPARATOR + m.id;
                        const sel = spec === selectedSpec ? ' selected' : '';
                        const price = formatPriceCompact(m);
                        const cur = m.currency && m.currency !== 'NONE' ? m.currency : '';
                        const vision = m.supports_images ? ' 🖼' : '';
                        opts +=
                            '<option value="' + escapeHtml(spec) + '"' + sel + '>' +
                            escapeHtml(m.id) + ' — ' + escapeHtml(price) + ' ' +
                            escapeHtml(cur) + vision + '</option>';
                    });
                    html +=
                        '<optgroup label="' + escapeHtml(providerDisplayName(name)) + '">' +
                        opts + '</optgroup>';
                });
                return html;
            }

            function renderFallbackChain(role) {
                const ul = document.getElementById('fallback-list-' + role);
                if (!ul) return;
                const items = fallbackState[role] || [];
                ul.innerHTML = '';
                ul.style.cssText = 'list-style:none;padding:0;margin:0 0 6px';
                if (!items.length) {
                    const li = document.createElement('li');
                    li.style.cssText = 'font-size:12px;color:#8b949e';
                    li.textContent =
                        '(нет fallback — при сбое запрос не переключается)';
                    ul.appendChild(li);
                    return;
                }
                items.forEach(function (spec, idx) {
                    const li = document.createElement('li');
                    li.style.cssText =
                        'display:flex;gap:6px;align-items:center;margin-bottom:4px';
                    const sel = document.createElement('select');
                    sel.style.flex = '1';
                    sel.innerHTML = chainOptionsHtml(spec);
                    sel.value = spec;
                    sel.addEventListener('change', function () {
                        fallbackState[role][idx] = sel.value;
                    });
                    const up = document.createElement('button');
                    up.type = 'button'; up.className = 'btn-ghost'; up.textContent = '↑';
                    up.disabled = idx === 0;
                    up.addEventListener('click', function () { moveFallback(role, idx, -1); });
                    const down = document.createElement('button');
                    down.type = 'button'; down.className = 'btn-ghost'; down.textContent = '↓';
                    down.disabled = idx === items.length - 1;
                    down.addEventListener('click', function () { moveFallback(role, idx, 1); });
                    const del = document.createElement('button');
                    del.type = 'button'; del.className = 'btn-ghost'; del.textContent = '×';
                    del.addEventListener('click', function () { removeFallback(role, idx); });
                    li.appendChild(sel);
                    li.appendChild(up);
                    li.appendChild(down);
                    li.appendChild(del);
                    ul.appendChild(li);
                });
            }

            function addFallback(role) {
                if (!fallbackState[role]) fallbackState[role] = [];
                const existing = new Set(fallbackState[role]);
                let pick = '';
                const names = Object.keys(modelsByProvider).sort();
                for (let i = 0; i < names.length && !pick; i++) {
                    const name = names[i];
                    if (providersInfo[name] && providersInfo[name].enabled === false)
                        continue;
                    const models = modelsByProvider[name] || [];
                    for (let j = 0; j < models.length; j++) {
                        const spec = name + MODEL_SEPARATOR + models[j].id;
                        if (!existing.has(spec)) { pick = spec; break; }
                    }
                }
                fallbackState[role].push(pick);
                renderFallbackChain(role);
            }

            function moveFallback(role, idx, dir) {
                const arr = fallbackState[role] || [];
                const j = idx + dir;
                if (j < 0 || j >= arr.length) return;
                const tmp = arr[idx];
                arr[idx] = arr[j];
                arr[j] = tmp;
                renderFallbackChain(role);
            }

            function removeFallback(role, idx) {
                (fallbackState[role] || []).splice(idx, 1);
                renderFallbackChain(role);
            }

            function clearFallbackChain(role) {
                fallbackState[role] = [];
                renderFallbackChain(role);
            }

            function populateFallbackList(role, specs) {
                fallbackState[role] = Array.isArray(specs) ? specs.slice() : [];
                renderFallbackChain(role);
            }

            function collectFallbackChain(role) {
                return (fallbackState[role] || [])
                    .filter(function (s) { return !!s; })
                    .map(function (s) { return toCompositeSpec(s); });
            }

            // ========== Money (currency + budgets) ==========
            async function loadMoney() {
                try {
                    const cur = await fetch('/currency').then(function (r) {
                        return r.json();
                    });
                    const baseEl = document.getElementById('money-base');
                    if (baseEl) {
                        const curBase = String(cur.base || 'RUB').toUpperCase();
                        // Значение в select: только известные базы, иначе RUB.
                        baseEl.value =
                            curBase === 'USD' || curBase === 'RUB' ? curBase : 'RUB';
                    }
                    document.getElementById('money-usd-rate').value = cur.usd_rate;
                } catch (e) {}
                try {
                    const bud = await fetch('/budgets').then(function (r) {
                        return r.json();
                    });
                    renderBudgets(bud);
                } catch (e) {}
            }

            function renderBudgets(bud) {
                document.getElementById('money-budgets-enabled').checked = !!bud.enabled;
                document.getElementById('money-budgets-period').value = bud.period || 'monthly';
                document.getElementById('money-budgets-action').value = bud.action || 'warn';
                const box = document.getElementById('money-budgets-table');
                const limits = bud.providers || {};
                const names = Array.from(
                    new Set(Object.keys(providersInfo).concat(Object.keys(limits))),
                ).sort();
                if (!names.length) {
                    box.innerHTML =
                        '<div style="font-size:12px;color:#8b949e">Провайдеров нет</div>';
                    return;
                }
                let html =
                    '<table class="agent-table"><thead><tr>' +
                    '<th>Provider</th><th>Limit (' +
                    escapeHtml(bud.base_currency || 'RUB') +
                    ')</th><th>Spent</th><th>Used</th></tr></thead><tbody>';
                names.forEach(function (name) {
                    const p = limits[name] || null;
                    const limitVal =
                        p && p.limit != null ? Number(p.limit).toFixed(2) : '';
                    const spent = p ? Number(p.spent || 0).toFixed(2) : '0.00';
                    const pct = p
                        ? Math.min(100, Number(p.percent || 0)).toFixed(1)
                        : '0.0';
                    const color = p && p.exceeded ? '#f85149' : '#3fb950';
                    html +=
                        '<tr><td>' + escapeHtml(providerDisplayName(name)) + '</td>' +
                        '<td><input type="number" data-budget-provider="' +
                        escapeHtml(name) + '" value="' + limitVal +
                        '" min="0" step="1" placeholder="—" style="width:120px" /></td>' +
                        '<td>' + spent + '</td>' +
                        '<td style="color:' + color + '">' + pct + '%</td></tr>';
                });
                html += '</tbody></table>';
                box.innerHTML = html;
            }

            async function saveBudgets() {
                const st = document.getElementById('money-budgets-status');
                const providers = {};
                document
                    .querySelectorAll(
                        '#money-budgets-table input[data-budget-provider]',
                    )
                    .forEach(function (inp) {
                        const v = String(inp.value).trim();
                        providers[inp.dataset.budgetProvider] =
                            v === '' ? null : Number(v);
                    });
                const body = {
                    enabled: document.getElementById('money-budgets-enabled').checked,
                    period: document.getElementById('money-budgets-period').value,
                    action: document.getElementById('money-budgets-action').value,
                    providers: providers,
                };
                try {
                    const resp = await fetch('/budgets', {
                        method: 'PUT',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify(body),
                    });
                    if (!resp.ok) throw new Error('HTTP ' + resp.status);
                    renderBudgets(await resp.json());
                    st.textContent = '✅ Saved';
                } catch (e) {
                    st.textContent = '❌ ' + e.message;
                }
            }

            /**
             * Смена базовой валюты (RUB ↔ USD).
             * PUT /currency {base} — бэкенд пересчитывает лимиты бюджетов
             * в новую базу и возвращает {base, usd_rate, budgets_converted}.
             */
            async function changeBaseCurrency() {
                const st = document.getElementById('money-currency-status');
                const sel = document.getElementById('money-base');
                if (!sel) return;
                const base = String(sel.value || 'RUB').toUpperCase();
                st.textContent = '⏳ switching…';
                try {
                    const resp = await fetch('/currency', {
                        method: 'PUT',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ base: base }),
                    });
                    if (!resp.ok) throw new Error('HTTP ' + resp.status);
                    const d = await resp.json();
                    const newBase = String(d.base || base).toUpperCase();
                    st.textContent =
                        '✅ База: ' +
                        newBase +
                        (d.budgets_converted ? ', лимиты конвертированы' : '');
                } catch (e) {
                    st.textContent = '❌ ' + e.message;
                }
                // Синхронизируем Money и шапку с сервером (в т.ч. при ошибке —
                // селект возвращается к фактической базе).
                await loadMoney();
                updateStats();
            }

            async function saveCurrencyRate() {
                const st = document.getElementById('money-currency-status');
                const rate = Number(document.getElementById('money-usd-rate').value);
                try {
                    const resp = await fetch('/currency', {
                        method: 'PUT',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ usd_rate: rate }),
                    });
                    if (!resp.ok) throw new Error('HTTP ' + resp.status);
                    const d = await resp.json();
                    document.getElementById('money-usd-rate').value = d.usd_rate;
                    st.textContent = '✅ ' + d.usd_rate;
                } catch (e) {
                    st.textContent = '❌ ' + e.message;
                }
            }

            async function refreshCurrencyRate() {
                const st = document.getElementById('money-currency-status');
                st.textContent = '⏳ fetching…';
                try {
                    const resp = await fetch('/currency/refresh', { method: 'POST' });
                    if (!resp.ok) throw new Error('HTTP ' + resp.status);
                    const d = await resp.json();
                    document.getElementById('money-usd-rate').value = d.usd_rate;
                    st.textContent = '✅ CBR: ' + d.usd_rate;
                } catch (e) {
                    st.textContent = '❌ ' + e.message;
                }
            }

            // ========== Config API ==========
            async function loadAgentConfig() {
                const resp = await fetch("/config");
                currentConfig = await resp.json();
                await loadRoles();
                renderAgentConfig();
            }

            async function loadRoles() {
                try {
                    const resp = await fetch("/roles");
                    const data = await resp.json();
                    rolesConfig = data.roles || {};
                    ["coordinator", "worker_default", "worker_img"].forEach(
                        function (role) {
                            populateFallbackList(
                                role,
                                (rolesConfig[role] && rolesConfig[role].fallback_models) || [],
                            );
                        },
                    );
                    // Worker Img select — по умолчанию из роли
                    setSelectValue(
                        "model-worker-img",
                        rolesConfig["worker_img"]?.default_model || "auto",
                    );
                } catch (e) {
                    console.error("Failed to load roles:", e);
                    rolesConfig = {};
                }
            }

            function renderAgentConfig() {
                const roleModels = currentConfig.role_models || {};
                const mapping = currentConfig.agent_to_worker_mapping || {};
                const models = getModelOptionsHtml();

                // Обновляем список моделей в селектах ролей (каталог мог обновиться)
                [
                    "model-coordinator",
                    "model-default-worker",
                    "model-worker-img",
                ].forEach(function (id) {
                    var sel = document.getElementById(id);
                    if (sel) sel.innerHTML = models;
                });

                setSelectValue(
                    "model-coordinator",
                    roleModels.coordinator || "",
                );
                setSelectValue(
                    "model-default-worker",
                    roleModels.worker_default || "",
                );
                setSelectValue("model-worker-img", roleModels.worker_img || "");
                document.getElementById("toggle-auto-routing").checked =
                    currentConfig.enable_auto_routing !== false;

                // Agent mapping table — 9 sub-agents
                const agentTable =
                    document.getElementById("agent-mapping-body");
                agentTable.innerHTML = "";
                const subAgents = [
                    { name: "database", icon: "🗄️", role: "worker_default" },
                    { name: "tests", icon: "🧪", role: "worker_default" },
                    { name: "bot", icon: "🤖", role: "worker_default" },
                    { name: "api", icon: "🔧", role: "worker_default" },
                    { name: "services", icon: "⚙️", role: "worker_default" },
                    { name: "devops", icon: "🚀", role: "worker_default" },
                    { name: "frontend", icon: "💻", role: "worker_img" },
                    { name: "mobile", icon: "📱", role: "worker_img" },
                    { name: "design", icon: "🎨", role: "worker_img" },
                ];
                for (const { name: agent, icon, role } of subAgents) {
                    const mappedModel = mapping[agent] || "auto";
                    let displayModel = mappedModel;
                    if (mappedModel === "auto") {
                        const m = prettyModel(roleModels[role] || "?");
                        displayModel = "auto (" + m + ")";
                    } else {
                        displayModel = prettyModel(mappedModel);
                    }
                    const tr = document.createElement("tr");
                    tr.innerHTML =
                        "<td>" +
                        icon +
                        " " +
                        agent.charAt(0).toUpperCase() +
                        agent.slice(1) +
                        '<br><span style="font-size:10px;color:#8b949e">' +
                        role +
                        '</span></td><td><select data-agent="' +
                        agent +
                        '" onchange="onAgentChange(this)">' +
                        models +
                        '</select> <span style="font-size:10px;color:#58a6ff">-> ' +
                        displayModel +
                        "</span></td>";
                    tr.querySelector("select").innerHTML = models;
                    applySelectValue(
                        tr.querySelector("select"),
                        mappedModel,
                    );
                    agentTable.appendChild(tr);
                }
            }

            /**
             * <option> для селектов моделей: группы по провайдерам.
             * Значение — составной ключ "provider::model_id" (Phase 2).
             * Текст опции показывает тот же составной ключ, что и value:
             * одна и та же модель у разных провайдеров стоит по-разному,
             * поэтому провайдер виден в каждой строке, а не только в заголовке
             * optgroup (заголовок группы не виден в закрытом селекте).
             */
            function getModelOptionsHtml() {
                let html = '<option value="auto">auto (по роли агента)</option>';
                const names = Object.keys(modelsByProvider).sort();
                names.forEach((name) => {
                    // Не показываем модели выключенных провайдеров
                    if (
                        providersInfo[name] &&
                        providersInfo[name].enabled === false
                    )
                        return;
                    const models = (modelsByProvider[name] || []).slice();
                    models.sort((a, b) =>
                        String(a.id || "").localeCompare(String(b.id || "")),
                    );
                    const opts = models
                        .map((m) => {
                            const spec = `${name}${MODEL_SEPARATOR}${m.id}`;
                            const vision =
                                m.supports_images === true ? " 🖼" : "";
                            const text = `${spec} — ${formatPriceCompact(m)}${vision}`;
                            return `<option value="${escapeHtml(spec)}">${escapeHtml(
                                text,
                            )}</option>`;
                        })
                        .join("");
                    if (!opts) return;
                    html += `<optgroup label="${escapeHtml(
                        providerDisplayName(name),
                    )}">${opts}</optgroup>`;
                });
                return html;
            }

            /**
             * Приводит значение из конфига к составному ключу.
             * BC: старые конфиги хранят голый model_id ("deepseek/x") —
             * ищем провайдера в каталоге (приоритет у default-провайдера).
             */
            function toCompositeSpec(value) {
                if (!value) return value;
                const raw = String(value);
                if (raw === "auto") return raw;
                if (raw.includes(MODEL_SEPARATOR)) return raw;
                const names = Object.keys(modelsByProvider);
                const defaultProv = providersInfo[activeProviderName]
                    ? activeProviderName
                    : names.find((n) => providersInfo[n]?.default);
                const order = defaultProv
                    ? [defaultProv, ...names.filter((n) => n !== defaultProv)]
                    : names;
                for (const name of order) {
                    const hit = (modelsByProvider[name] || []).some(
                        (m) => m.id === raw,
                    );
                    if (hit) return `${name}${MODEL_SEPARATOR}${raw}`;
                }
                return raw;
            }

            function setSelectValue(id, value) {
                const sel = document.getElementById(id);
                if (!sel) return;
                applySelectValue(sel, value);
            }

            /**
             * Ставит значение в <select>. Если значения нет среди опций
             * (модель удалена из каталога) — добавляем его, чтобы
             * конфиг не потерял назначение молча.
             */
            function applySelectValue(sel, value) {
                if (!sel) return;
                const spec = toCompositeSpec(value);
                if (!spec) {
                    sel.value = "";
                    return;
                }
                let exists = false;
                for (const opt of sel.options) {
                    if (opt.value === spec) {
                        exists = true;
                        break;
                    }
                }
                if (!exists) {
                    const opt = document.createElement("option");
                    opt.value = spec;
                    opt.textContent = spec + " (нет в каталоге)";
                    sel.appendChild(opt);
                }
                sel.value = spec;
            }

            function onAgentChange(sel) {
                // individual agent change is handled, no need for extra logic
            }

            async function saveConfig() {
                const saveStatus = document.getElementById("save-status");
                const btn = document.getElementById("btn-save-config");
                btn.disabled = true;
                btn.textContent = "⏳ Saving...";
                saveStatus.className = "save-status";

                // Роли: если селект пуст (каталог не загрузился) —
                // не затираем сохранённое значение.
                const prevRoles = currentConfig.role_models || {};
                const roleModels = {};
                [
                    ["coordinator", "model-coordinator"],
                    ["worker_default", "model-default-worker"],
                    ["worker_img", "model-worker-img"],
                ].forEach(function (pair) {
                    const role = pair[0];
                    const sel = document.getElementById(pair[1]);
                    const val = sel && sel.value ? sel.value : prevRoles[role];
                    roleModels[role] = val ? toCompositeSpec(val) : val;
                });

                const mapping = {};
                document
                    .querySelectorAll("#agent-mapping-body select[data-agent]")
                    .forEach((sel) => {
                        mapping[sel.dataset.agent] = toCompositeSpec(sel.value);
                    });

                const roleFallbacks = {};
                ["coordinator", "worker_default", "worker_img"].forEach(
                    function (role) {
                        roleFallbacks[role] = collectFallbackChain(role);
                    },
                );

                const newConfig = {
                    role_models: roleModels,
                    agent_to_worker_mapping: mapping,
                    enable_auto_routing: document.getElementById(
                        "toggle-auto-routing",
                    ).checked,
                    role_fallbacks: roleFallbacks,
                };

                try {
                    const resp = await fetch("/config", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify(newConfig),
                    });
                    if (!resp.ok) throw new Error("HTTP " + resp.status);
                    const result = await resp.json();
                    currentConfig = result.config;
                    saveStatus.className = "save-status ok";
                    const warns = result.warnings || [];
                    saveStatus.textContent = warns.length
                        ? "⚠️ Saved with warnings: " + warns.join("; ")
                        : "✅ Configuration saved!";
                    displayCurrentConfig();
                } catch (e) {
                    saveStatus.className = "save-status err";
                    saveStatus.textContent = "❌ Error: " + e.message;
                }
                btn.disabled = false;
                btn.textContent = "💾 Save Configuration";
                setTimeout(() => {
                    saveStatus.className = "save-status";
                }, 4000);
            }

            // ========== Logs ==========
            document
                .querySelectorAll(".filter-btn[data-level]")
                .forEach((btn) => {
                    btn.onclick = () => {
                        document
                            .querySelectorAll(".filter-btn[data-level]")
                            .forEach((b) => b.classList.remove("active"));
                        btn.classList.add("active");
                        currentLevel = btn.dataset.level;
                        fetchLogs();
                    };
                });

            document.getElementById("toggle-refresh").onclick = function () {
                autoRefresh = !autoRefresh;
                this.textContent = autoRefresh ? "ON" : "OFF";
                this.classList.toggle("active", autoRefresh);
                if (autoRefresh) fetchLogs();
                else if (refreshTimer) {
                    clearTimeout(refreshTimer);
                    refreshTimer = null;
                }
            };

            function fetchLogs() {
                const params = new URLSearchParams({ limit: 200 });
                if (currentLevel) params.set("level", currentLevel);
                fetch("/logs?" + params.toString())
                    .then((r) => r.json())
                    .then((logs) => {
                        updateStats();
                        const list = document.getElementById("log-list");
                        list.innerHTML = logs
                            .reverse()
                            .map((l) => {
                                let msg = l.message
                                    .replace(
                                        /(?:Agent tag|spawn_agent)/g,
                                        '<span class="hl">$&</span>',
                                    )
                                    .replace(
                                        /(?:маршрутизация|Без изменений|Авто-маршрутизация).*?(?=\)|$)/gi,
                                        '<span class="route">$&</span>',
                                    )
                                    .replace(
                                        /(deepseek\/[\w\/-]+|qwen\/[\w\/-]+)/g,
                                        '<span class="model">$1</span>',
                                    )
                                    .replace(
                                        /(\$\d+\.\d+)|(\bCost\s+\d+(?:\.\d+)?(?:\s+[A-Z]{2,4})?)/gi,
                                        (m) => '<span class="cost">' + m + "</span>",
                                    );
                                return (
                                    '<div class="log-entry"><span class="log-time">' +
                                    l.time +
                                    '</span><span class="log-level ' +
                                    l.level +
                                    '">' +
                                    l.level +
                                    '</span><span class="log-msg">' +
                                    msg +
                                    "</span></div>"
                                );
                            })
                            .join("");
                    })
                    .catch(() => {
                        document.getElementById("log-list").innerHTML =
                            '<div class="log-entry"><span style="color:#f85149">Connection error</span></div>';
                    });
                if (autoRefresh) refreshTimer = setTimeout(fetchLogs, 2000);
            }

            // Базовая валюта для отображения сумм.
            // Приоритет: display.base → base_currency → currency (старый формат).
            function statsBaseCurrency(s) {
                const disp = s && s.display ? s.display : null;
                const raw = (disp && disp.base) || (s && s.base_currency) || (s && s.currency) || 'RUB';
                return String(raw).toUpperCase();
            }

            // Сумма в текущей базе: display.total_cost → total_cost (fallback).
            function statsTotalCost(s) {
                const disp = s && s.display ? s.display : null;
                const raw = disp && disp.total_cost != null ? disp.total_cost : s && s.total_cost;
                return Number(raw || 0);
            }

            function updateStats() {
                fetch("/stats")
                    .then((r) => r.json())
                    .then((s) => {
                        // Базовая валюта из /stats. Fallback — RUB.
                        const base = statsBaseCurrency(s);
                        const cost = statsTotalCost(s).toFixed(4);
                        document.getElementById("s-req").textContent =
                            s.requests || 0;
                        document.getElementById("s-routed").textContent =
                            s.routed_count || 0;
                        document.getElementById("s-notrouted").textContent =
                            s.not_routed_count || 0;
                        document.getElementById("s-cost").textContent =
                            formatMoney(base, cost);
                        document.getElementById("s-cost-label").textContent =
                            "Total Cost (" + base + ")";
                        document.getElementById("sub").textContent =
                            "Requests: " +
                            (s.requests || 0) +
                            " | Cost: " +
                            formatMoney(base, cost);
                        updateCurrencyStats(s, base);
                    })
                    .catch(() => {});
            }

            /**
             * Разбивка затрат по валютам (D1).
             * Источник — GET /stats: by_currency (native-суммы) + usd_equivalent.
             * Эквивалент пересчитывается в базовую валюту через usd_rate.
             */
            function updateCurrencyStats(s, base) {
                const el = document.getElementById("s-currency");
                if (!el) return;
                const baseCode = String(base || "RUB").toUpperCase();
                const byCurrency = s.by_currency || {};
                const usdEq = Number(s.usd_equivalent || 0);
                const usdRate = Number(s.usd_rate || 90.0);
                // NONE — псевдо-валюта бесплатных моделей (Ollama):
                // денег нет, показывать нечего — фильтруем.
                const entries = Object.entries(byCurrency)
                    .map(([cur, amount]) => ({
                        code: String(cur).toUpperCase(),
                        amount: Number(amount || 0),
                    }))
                    .filter((e) => e.code !== "NONE");
                if (!entries.length && !usdEq) {
                    el.textContent =
                        "Cost by currency: нет данных (это нормально до первого запроса)";
                    return;
                }
                const parts = entries.map(
                    (e) => currencyLabel(e.code) + " " + e.amount.toFixed(2),
                );
                // Эквивалент в базовой валюте: usd_rate — курс к базовой валюте
                // (для базы RUB это 90 RUB за 1 USD), для USD-базы — 1:1.
                const baseEquiv = baseCode === "USD" ? usdEq : usdEq * usdRate;
                // «≈» показываем только если в списке есть не-base валюта
                // (иначе он просто дублирует native-сумму).
                const hasForeign = entries.some((e) => e.code !== baseCode);
                if (usdEq && (hasForeign || !entries.length)) {
                    parts.push(
                        "≈ " +
                            formatMoney(baseCode, baseEquiv.toFixed(2)) +
                            " (" +
                            baseCode +
                            ")",
                    );
                }
                el.textContent = "Cost by currency: " + parts.join(" · ");
            }

            // ========== Test Routing ==========
            async function testConfig() {
                const btn = document.getElementById("btn-test-config");
                const resultDiv = document.getElementById("test-result");
                const body = document.getElementById("test-result-body");
                btn.disabled = true;
                btn.textContent = "⏳ Testing...";
                resultDiv.style.display = "block";
                body.innerHTML =
                    "<span style='color:#8b949e'>Sending test request...</span>";

                const testPayload = {
                    model: "SmartAuto",
                    messages: [
                        {
                            role: "system",
                            content:
                                "You are the Zed coding agent. Coordinator (главный агент).",
                        },
                        {
                            role: "user",
                            content:
                                "[AGENT:database] Test routing — simple query",
                        },
                    ],
                    stream: false,
                    max_tokens: 50,
                };

                const startTime = Date.now();
                try {
                    const resp = await fetch("/v1/chat/completions", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify(testPayload),
                    });
                    const elapsed = Date.now() - startTime;
                    const data = await resp.json();

                    if (resp.ok) {
                        const model = data.model || "?";
                        const usage = data.usage || {};
                        body.innerHTML = [
                            "<div style='color:#3fb950;font-weight:600;margin-bottom:8px'>Success</div>",
                            "<div><b>Model used:</b> <span style='color:#79c0ff'>" +
                                model +
                                "</span></div>",
                            "<div><b>Prompt tokens:</b> " +
                                (usage.prompt_tokens || "?") +
                                "</div>",
                            "<div><b>Completion tokens:</b> " +
                                (usage.completion_tokens || "?") +
                                "</div>",
                            "<div><b>Latency:</b> " + elapsed + "ms</div>",
                            "<div><b>Content:</b> " +
                                JSON.stringify(
                                    data.choices?.[0]?.message?.content?.substring(
                                        0,
                                        200,
                                    ) || "?",
                                ) +
                                "</div>",
                        ].join("");
                    } else {
                        body.innerHTML =
                            "<div style='color:#f85149'><b>Error:</b> " +
                            (data.detail || resp.status) +
                            "</div>";
                    }
                } catch (e) {
                    body.innerHTML =
                        "<div style='color:#f85149'><b>Connection error:</b> " +
                        e.message +
                        "</div>";
                }
                btn.disabled = false;
                btn.textContent = "🧪 Test Routing";
            }

            function displayCurrentConfig() {
                fetch("/config")
                    .then((r) => r.json())
                    .then((cfg) => {
                        document.getElementById(
                            "current-config-display",
                        ).textContent = JSON.stringify(cfg, null, 2);
                        currentConfig = cfg;
                    })
                    .catch(() => {
                        document.getElementById(
                            "current-config-display",
                        ).textContent = "Failed to load";
                    });
            }

            // ========== Init ==========
            // "auto" = по роли агента (не принудительно)
            availableModels = ["auto"];

            // ========== Models Tab ==========
            const ROLE_OPTIONS = [
                { value: "coordinator", label: "🧠 Coordinator" },
                { value: "worker_default", label: "⚡ Worker (default)" },
                { value: "worker_img", label: "🖼 Worker Img" },
            ];

            function renderRoleOptionsHtml() {
                return ROLE_OPTIONS.map(
                    (r) => `<option value="${r.value}">${r.label}</option>`,
                ).join("");
            }

            /** Загружает каталог моделей (GET /models/available) в state. */
            async function loadModelCatalog() {
                const resp = await fetch("/models/available");
                const data = await resp.json();
                const providers = data.providers || {};
                modelsByProvider = {};
                modelsFlat = [];
                providerSyncInfo = {};
                Object.keys(providers).forEach((name) => {
                    const list = providers[name].models || [];
                    modelsByProvider[name] = list;
                    providerSyncInfo[name] = {
                        last_sync: providers[name].last_sync || null,
                        count:
                            providers[name].count != null
                                ? providers[name].count
                                : list.length,
                    };
                    list.forEach((m) => modelsFlat.push(m));
                });
                // BC: если providers пуст — берём плоский список
                if (!modelsFlat.length) {
                    (data.models || []).forEach((m) => {
                        const p = m.provider || "unknown";
                        if (!modelsByProvider[p]) modelsByProvider[p] = [];
                        modelsByProvider[p].push(m);
                        modelsFlat.push(m);
                    });
                }
                availableModels = modelsFlat.map(
                    (m) => `${m.provider || "unknown"}${MODEL_SEPARATOR}${m.id}`,
                );
                return data;
            }

            /** Счётчик моделей + время последнего синка по каждому провайдеру. */
            function renderProvidersSummary() {
                const box = document.getElementById("models-providers-summary");
                const names = Object.keys(providerSyncInfo).sort();
                if (!names.length) {
                    box.innerHTML =
                        '<span class="hint">Нет провайдеров с кешем — выполните Sync</span>';
                    return;
                }
                box.innerHTML = names
                    .map((name) => {
                        const info = providerSyncInfo[name];
                        const ls = info.last_sync
                            ? new Date(info.last_sync * 1000).toLocaleString()
                            : "never";
                        return (
                            `<span class="chip">${escapeHtml(
                                providerLabel(name),
                            )} · ${info.count} моделей · синк ${escapeHtml(
                                ls,
                            )}</span>`
                        );
                    })
                    .join("");
            }

            /** Заполняет dropdown провайдеров (Models tab). */
            function renderProviderSelects() {
                const names = Object.keys(providersInfo).sort();
                const sel = document.getElementById("models-provider-select");
                const filter = document.getElementById("models-filter-provider");
                if (sel) {
                    const cur = sel.value;
                    sel.innerHTML =
                        '<option value="">Все провайдеры</option>' +
                        names
                            .filter(function (n) {
                                return (
                                    providersInfo[n] &&
                                    providersInfo[n].enabled !== false
                                );
                            })
                            .map(
                                (n) =>
                                    `<option value="${escapeHtml(n)}">${escapeHtml(
                                        providerLabel(n),
                                    )}</option>`,
                            )
                            .join("");
                    if (names.includes(cur)) sel.value = cur;
                }
                if (filter) {
                    const cur = filter.value;
                    const filterNames = Array.from(
                        new Set(
                            names.concat(Object.keys(modelsByProvider)),
                        ),
                    ).sort();
                    filter.innerHTML =
                        '<option value="">Все провайдеры</option>' +
                        filterNames
                            .map(
                                (n) =>
                                    `<option value="${escapeHtml(n)}">${escapeHtml(
                                        providerLabel(n),
                                    )}</option>`,
                            )
                            .join("");
                    if (filterNames.includes(cur)) filter.value = cur;
                }
            }

            function onModelsFilterChange() {
                modelsFilterProvider = document.getElementById(
                    "models-filter-provider",
                ).value;
                modelsFilterText = document.getElementById("models-search").value;
                renderModelsTable();
            }

            /** Таблица моделей с фильтрами (по провайдеру + поиск). */
            function renderModelsTable() {
                const tbody = document.getElementById("models-list-body");
                let rows = [];
                Object.keys(modelsByProvider).forEach((name) => {
                    (modelsByProvider[name] || []).forEach((m) =>
                        rows.push({ provider: name, model: m }),
                    );
                });
                if (modelsFilterProvider) {
                    rows = rows.filter(
                        (r) => r.provider === modelsFilterProvider,
                    );
                }
                const q = (modelsFilterText || "").trim().toLowerCase();
                if (q) {
                    rows = rows.filter(
                        (r) =>
                            String(r.model.id || "")
                                .toLowerCase()
                                .includes(q) ||
                            String(r.model.name || "")
                                .toLowerCase()
                                .includes(q),
                    );
                }
                // сортировка: сначала провайдер, потом имя модели
                rows.sort((a, b) => {
                    if (a.provider !== b.provider) {
                        return a.provider < b.provider ? -1 : 1;
                    }
                    return String(a.model.id || "").localeCompare(
                        String(b.model.id || ""),
                    );
                });

                const countEl = document.getElementById("models-count");
                if (countEl) {
                    countEl.textContent = `${rows.length} из ${modelsFlat.length}`;
                }

                if (!rows.length) {
                    tbody.innerHTML =
                        '<tr><td colspan="7" style="color:#8b949e;text-align:center">' +
                        (modelsFlat.length
                            ? "Нет моделей по текущему фильтру"
                            : 'Нет моделей в кеше. Нажмите "Sync всех"') +
                        "</td></tr>";
                    return;
                }

                tbody.innerHTML = rows
                    .map((r) => {
                        const m = r.model;
                        const spec = `${r.provider}${MODEL_SEPARATOR}${m.id}`;
                        const mod = (m.input_modalities || []).join(", ") || "—";
                        const vision =
                            m.supports_images === true
                                ? ' <span class="chip vision">🖼 vision</span>'
                                : "";
                        return (
                            "<tr>" +
                            `<td style="font-size:12px">${escapeHtml(
                                providerLabel(r.provider),
                            )}</td>` +
                            `<td style="font-size:12px">${escapeHtml(m.id)}</td>` +
                            `<td>${formatContext(m.context_length)}</td>` +
                            `<td style="font-variant-numeric:tabular-nums">${escapeHtml(
                                formatPrice(m),
                            )}</td>` +
                            `<td>${escapeHtml(m.currency || "—")}</td>` +
                            `<td>${escapeHtml(mod)}${vision}</td>` +
                            '<td class="actions">' +
                            `<select class="role-assign-select" data-spec="${escapeHtml(
                                spec,
                            )}" aria-label="Роль для ${escapeHtml(m.id)}">${renderRoleOptionsHtml()}</select> ` +
                            `<button class="btn btn-primary" style="padding:3px 10px;font-size:11px" data-spec="${escapeHtml(
                                spec,
                            )}" onclick="assignModelToRole(this)">Сохранить</button>` +
                            "</td></tr>"
                        );
                    })
                    .join("");
            }

            function loadModelsList() {
                const tbody = document.getElementById("models-list-body");
                return loadModelCatalog()
                    .then((data) => {
                        renderProvidersSummary();
                        renderProviderSelects();
                        renderModelsTable();
                        const ls = data.last_sync
                            ? new Date(data.last_sync * 1000).toLocaleString()
                            : "never";
                        document.getElementById(
                            "models-last-sync",
                        ).textContent = "Last sync: " + ls;
                    })
                    .catch(() => {
                        tbody.innerHTML =
                            '<tr><td colspan="7" style="color:#f85149;text-align:center">Failed to load models</td></tr>';
                    });
            }

            /**
             * Синк моделей.
             * @param {string|null} providerName - null → синк всех провайдеров
             */
            async function syncModels(providerName) {
                const statusEl = document.getElementById("models-sync-status");
                statusEl.className = "save-status";
                statusEl.textContent = "Syncing...";
                const opts = { method: "POST" };
                if (providerName) {
                    opts.headers = { "Content-Type": "application/json" };
                    opts.body = JSON.stringify({ provider: providerName });
                }
                try {
                    const resp = await fetch("/models/sync", opts);
                    const data = await resp.json().catch(() => ({}));
                    // 502 → {detail: {status, results, ...}}
                    const payload =
                        data && data.results
                            ? data
                            : data && data.detail && typeof data.detail === "object"
                              ? data.detail
                              : data;
                    const results = payload.results || {};
                    const names = Object.keys(results);
                    if (names.length) {
                        const parts = names.map((name) => {
                            const r = results[name] || {};
                            if (r.status === "error") {
                                return `${name}: ❌ ${r.error || "unknown error"}`;
                            }
                            return `${name}: ${r.synced || 0} ✅`;
                        });
                        const hasErr = names.some(
                            (n) => (results[n] || {}).status === "error",
                        );
                        statusEl.className =
                            "save-status " + (hasErr ? "err" : "ok");
                        statusEl.textContent = parts.join(", ");
                    } else if (resp.ok) {
                        statusEl.className = "save-status ok";
                        statusEl.textContent =
                            "Synced " + (payload.synced || 0) + " models";
                    } else {
                        statusEl.className = "save-status err";
                        statusEl.textContent =
                            "Sync failed: " +
                            (typeof data.detail === "string"
                                ? data.detail
                                : "HTTP " + resp.status);
                    }
                } catch (e) {
                    statusEl.className = "save-status err";
                    statusEl.textContent = "Sync failed: " + e.message;
                }
                // Обновляем каталог, сводку и селекты моделей
                await loadModelsList();
                await initModels();
                displayCurrentConfig();
                setTimeout(() => {
                    statusEl.className = "save-status";
                }, 8000);
            }

            /** Назначение модели на роль прямо из таблицы моделей. */
            async function assignModelToRole(btn) {
                const spec = btn.getAttribute("data-spec") || "";
                const select = btn.parentElement.querySelector(
                    ".role-assign-select",
                );
                const role = select ? select.value : "";
                if (!spec || !role) return;
                const statusEl = document.getElementById("models-role-status");
                btn.disabled = true;
                const oldText = btn.textContent;
                btn.textContent = "⏳";
                try {
                    // Мержим с текущими значениями: POST /config заменяет
                    // role_models целиком (shallow update в state.config).
                    const roleModels = Object.assign(
                        {},
                        currentConfig.role_models || {},
                    );
                    roleModels[role] = spec;
                    const resp = await fetch("/config", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ role_models: roleModels }),
                    });
                    const data = await resp.json().catch(() => ({}));
                    if (!resp.ok) {
                        throw new Error(
                            data.detail || "HTTP " + resp.status,
                        );
                    }
                    if (data.config) currentConfig = data.config;
                    statusEl.className = "save-status ok";
                    statusEl.textContent = `Назначено ${role} = ${spec}`;
                    // Обновляем селекты ролей на вкладке Agents
                    renderAgentConfig();
                    displayCurrentConfig();
                } catch (e) {
                    statusEl.className = "save-status err";
                    statusEl.textContent = "Ошибка: " + e.message;
                } finally {
                    btn.disabled = false;
                    btn.textContent = oldText;
                    setTimeout(() => {
                        statusEl.className = "save-status";
                    }, 5000);
                }
            }

            // Load models from API + populate dropdowns
            async function initModels() {
                try {
                    await loadProviders();
                    await loadModelCatalog();
                    renderProvidersSummary();
                    renderProviderSelects();
                } catch (e) {
                    console.warn(
                        "Could not load models from API, using defaults",
                    );
                    // Fallback: load from /roles if API failed
                    try {
                        const r2 = await fetch("/roles");
                        const d2 = await r2.json();
                        Object.values(d2.roles || {}).forEach((r) => {
                            [r.default_model, r.fallback_model].forEach((m) => {
                                if (m && !availableModels.includes(m)) {
                                    availableModels.push(m);
                                }
                            });
                        });
                    } catch (e2) {}
                }
                // Populate all selects
                const modelOpts = getModelOptionsHtml();
                document.querySelectorAll("select").forEach((s) => {
                    if (!s.dataset.agent && !s.id.startsWith("model-")) return;
                    if (!s.querySelector("option")) {
                        s.innerHTML = modelOpts;
                    }
                });
                loadAgentConfig();
            }

            initModels();
            displayCurrentConfig();
            fetchLogs();

            // ========== Providers ==========
            async function loadProviders() {
                try {
                    const resp = await fetch("/providers");
                    const data = await resp.json();
                    providersInfo = data.providers || {};
                    activeProviderName = data.active_provider || "";
                    renderProvidersList();
                    renderProviderSelects();
                } catch (e) {
                    document.getElementById("providers-list").innerHTML =
                        '<div style="color:#f85149;padding:12px">Failed to load providers</div>';
                }
            }

            function renderProvidersList() {
                const list = document.getElementById("providers-list");
                const entries = Object.entries(providersInfo);
                if (entries.length === 0) {
                    list.innerHTML =
                        '<div style="color:#8b949e;padding:12px">No providers configured.</div>';
                    return;
                }
                document.getElementById(
                    "active-provider-name",
                ).textContent = providerLabel(activeProviderName) || "-";
                list.innerHTML =
                    '<table class="agent-table"><thead><tr>' +
                    "<th>Name</th><th>Base URL</th><th>Requires key</th>" +
                    "<th>Pricing mode</th><th>API Key</th><th>Default</th>" +
                    "<th>Enabled</th><th>Test</th><th></th>" +
                    "</tr></thead><tbody>" +
                    entries
                        .map(([name, p]) => {
                            const isDisabled = p.enabled === false;
                            const rowClass = isDisabled
                                ? ' class="provider-row disabled"'
                                : "";
                            const keyStatus = p.has_api_key
                                ? '<span style="color:#3fb950">' +
                                  escapeHtml(p.api_key_masked || "set") +
                                  "</span>" : "";
                            const noKeyBadge = !p.has_api_key
                                ? '<span style="color:#d29922">нет ключа</span>' : "";
                            const reqKey =
                                p.requires_api_key === false
                                    ? '<span style="color:#8b949e">no</span>'
                                    : '<span style="color:#58a6ff">yes</span>';
                            const warningHtml =
                                p.enabled !== false && !p.has_api_key
                                    ? '<br><span class="warning-badge">⚠️ Включён, но без ключа — запросы к нему будут падать с 502</span>'
                                    : "";
                            const removeKeyBtn = p.api_key_env
                                ? '<button class="btn btn-ghost" style="padding:2px 8px;font-size:10px" data-provider="' +
                                  escapeHtml(name) +
                                  '" onclick="removeProviderKey(this.dataset.provider)" title="Удалить ключ провайдера">Remove key</button>'
                                : "";
                            const keyCell =
                                keyStatus + noKeyBadge + warningHtml;
                            const enabledToggle =
                                '<label class="toggle" title="' +
                                escapeHtml(
                                    p.enabled !== false
                                        ? "Выключить"
                                        : "Включить",
                                ) +
                                '"><input type="checkbox" data-provider="' +
                                escapeHtml(name) +
                                '"' +
                                (p.enabled !== false ? " checked" : "") +
                                ' onchange="toggleProviderEnabled(this.dataset.provider, this.checked)">'
                                + '<span class="toggle-slider"></span></label>';
                            return (
                                "<tr" + rowClass + ">" +
                                "<td><strong>" +
                                escapeHtml(p.display_name || name) +
                                '</strong><br><span style="font-size:11px;color:#8b949e">' +
                                escapeHtml(name) +
                                "</span></td>" +
                                '<td style="font-size:12px;word-break:break-all">' +
                                escapeHtml(p.base_url || "") +
                                "</td>" +
                                "<td>" +
                                reqKey +
                                "</td>" +
                                "<td>" +
                                '<span class="chip">' +
                                escapeHtml(p.pricing_mode || "auto") +
                                "</span></td>" +
                                "<td>" +
                                keyCell +
                                "</td>" +
                                "<td>" +
                                (p.default
                                    ? '<span style="color:#58a6ff;font-weight:600">Default</span>'
                                    : "") +
                                "</td>" +
                                '<td class="actions enabled-cell">' +
                                enabledToggle +
                                "</td>" +
                                '<td class="actions">' +
                                '<button class="btn" style="padding:3px 10px;font-size:11px" onclick="testProviderConnection(\'' +
                                escapeHtml(name) +
                                '\')">Test connection</button>' +
                                '<div class="provider-test-result" id="provider-test-' +
                                escapeHtml(name) +
                                '"></div></td>' +
                                '<td class="actions">' +
                                '<button class="btn" style="padding:3px 10px;font-size:11px" onclick="editProvider(\'' +
                                escapeHtml(name) +
                                "')\">Edit</button> " +
                                '<button class="btn" style="padding:3px 10px;font-size:11px" onclick="deleteProvider(\'' +
                                escapeHtml(name) +
                                "')\">Delete</button> " +
                                removeKeyBtn +
                                "</td></tr>"
                            );
                        })
                        .join("") +
                    "</tbody></table>";
            }

            /**
             * Проверка провайдера через бэкенд: POST /providers/{name}/test.
             * Раньше браузер ходил напрямую на models_endpoint, но CORS
             * провайдера блокировал ответ (Failed to fetch), а API-ключ уходил
             * с машины пользователя. Теперь запрос делает локальный роутер.
             */
            async function testProviderConnection(name) {
                const out = document.getElementById("provider-test-" + name);
                if (!out) return;
                out.innerHTML =
                    '<span style="color:#8b949e">⏳ Проверка...</span>';

                // Ключ, ещё не сохранённый на сервере (введён в форме, но не
                // сохранён через Save). Уходит только на локальный роутер —
                // провайдеру из браузера ключ больше не отправляется.
                const body = {};
                let unsavedKey = providerKeys[name];
                if (!unsavedKey) {
                    const keyField = document.getElementById("pf-key");
                    const nameField = document.getElementById("pf-name");
                    if (
                        keyField &&
                        nameField &&
                        nameField.value.trim() === name &&
                        keyField.value.trim()
                    ) {
                        unsavedKey = keyField.value.trim();
                    }
                }
                if (unsavedKey) body.api_key = unsavedKey;

                let resp;
                try {
                    resp = await fetch(
                        "/providers/" + encodeURIComponent(name) + "/test",
                        {
                            method: "POST",
                            headers: { "Content-Type": "application/json" },
                            body: JSON.stringify(body),
                        },
                    );
                } catch (e) {
                    out.innerHTML =
                        '<span style="color:#f85149">❌ Роутер недоступен: ' +
                        escapeHtml(e.message || "network error") +
                        "</span>";
                    return;
                }

                const data = await resp.json().catch(() => null);
                if (!resp.ok) {
                    out.innerHTML =
                        '<span style="color:#f85149">❌ ' +
                        escapeHtml(
                            providerErrorText(data, "HTTP " + resp.status),
                        ) +
                        "</span>";
                    return;
                }
                if (!data) {
                    out.innerHTML =
                        '<span style="color:#f85149">❌ Пустой ответ роутера</span>';
                    return;
                }

                let color = "#f85149";
                let text;
                if (data.status === "ok") {
                    color = "#3fb950";
                    const parts = [];
                    if (data.models_count != null)
                        parts.push(data.models_count + " моделей");
                    if (data.latency_ms != null)
                        parts.push(data.latency_ms + " ms");
                    text =
                        "✅ OK" +
                        (parts.length ? " (" + parts.join(", ") + ")" : "");
                } else if (data.reachable === false) {
                    text = "❌ " + (data.error || "провайдер недоступен");
                } else if (data.auth_ok === false) {
                    text =
                        "❌ Ключ не принят (HTTP " +
                        (data.http_status != null ? data.http_status : "?") +
                        ")";
                } else {
                    text = "❌ " + (data.error || "неизвестная ошибка");
                }
                out.innerHTML =
                    '<span style="color:' + color + '">' +
                    escapeHtml(text) +
                    "</span>";
            }

            let editingProvider = null;
            // Флаг: пользователь осознанно переключил «Enabled» в форме.
            // Пока он не тронут, сохранение формы не должно менять enabled
            // провайдера — иначе Edit молча включал бы выключенного.
            let providerFormEnabledDirty = false;

            function onProviderEnabledInput() {
                providerFormEnabledDirty = true;
            }

            function editProvider(name) {
                editingProvider = name;
                fetch("/providers")
                    .then((r) => r.json())
                    .then((data) => {
                        const p = (data.providers || {})[name];
                        if (!p) return;
                        document.getElementById("pf-name").value = name;
                        document.getElementById("pf-name").readOnly = true;
                        document.getElementById("pf-display").value =
                            p.display_name || "";
                        document.getElementById("pf-url").value =
                            p.base_url || "";
                        document.getElementById("pf-keyenv").value =
                            p.api_key_env || "";
                        document.getElementById("pf-key").value = "";
                        document.getElementById("pf-models").value =
                            p.models_endpoint || "";
                        document.getElementById("pf-ca").value =
                            p.ca_bundle || "";
                        document.getElementById("pf-verify-ssl").checked =
                            p.verify_ssl !== false;
                        document.getElementById("pf-default").checked =
                            p.default || false;
                        document.getElementById("pf-requires-key").checked =
                            p.requires_api_key !== false;
                        document.getElementById("pf-enabled").checked =
                            p.enabled !== false;
                        providerFormEnabledDirty = false;
                        document.getElementById("pf-pricing-mode").value =
                            p.pricing_mode || "auto";
                        document.getElementById("pf-extra-headers").value =
                            p.extra_headers && Object.keys(p.extra_headers).length
                                ? JSON.stringify(p.extra_headers, null, 2)
                                : "";
                        switchTab("providers");
                    });
            }

            function clearProviderForm() {
                editingProvider = null;
                [
                    "pf-name",
                    "pf-display",
                    "pf-url",
                    "pf-keyenv",
                    "pf-key",
                    "pf-models",
                    "pf-ca",
                    "pf-extra-headers",
                ].forEach(function (id) {
                    var el = document.getElementById(id);
                    if (el) {
                        el.value = "";
                        el.readOnly = false;
                    }
                });
                var cb = document.getElementById("pf-default");
                if (cb) cb.checked = false;
                var vs = document.getElementById("pf-verify-ssl");
                if (vs) vs.checked = true;
                var rk = document.getElementById("pf-requires-key");
                if (rk) rk.checked = true;
                var en = document.getElementById("pf-enabled");
                if (en) en.checked = true;
                providerFormEnabledDirty = false;
                var pm = document.getElementById("pf-pricing-mode");
                if (pm) pm.value = "auto";
            }

            function saveProvider() {
                var name = document.getElementById("pf-name").value.trim();
                var display = document
                    .getElementById("pf-display")
                    .value.trim();
                var url = document.getElementById("pf-url").value.trim();
                var keyenv = document.getElementById("pf-keyenv").value.trim();
                var key = document.getElementById("pf-key").value.trim();
                var models = document.getElementById("pf-models").value.trim();
                var ca = document.getElementById("pf-ca").value.trim();
                var verifySsl = document.getElementById("pf-verify-ssl").checked;
                var isDefault = document.getElementById("pf-default").checked;
                var requiresKey =
                    document.getElementById("pf-requires-key").checked;
                var pricingMode = document.getElementById(
                    "pf-pricing-mode",
                ).value;
                // enabled: при создании — дефолт true; при редактировании —
                // текущее состояние провайдера, иначе Edit молча включал бы
                // выключенного провайдера. Пользователь может осознанно
                // изменить флаг в форме (тогда учитывается чекбокс).
                var enabled = true;
                var enabledBox = document.getElementById("pf-enabled");
                if (editingProvider) {
                    var curProvider = providersInfo[editingProvider];
                    var currentEnabled = curProvider
                        ? curProvider.enabled !== false
                        : true;
                    enabled =
                        providerFormEnabledDirty && enabledBox
                            ? enabledBox.checked
                            : currentEnabled;
                } else {
                    enabled = enabledBox ? enabledBox.checked : true;
                }

                if (!name) {
                    showProviderStatus("err", "Name is required");
                    return;
                }
                if (!url) {
                    showProviderStatus("err", "Base URL is required");
                    return;
                }

                // Extra headers — валидный JSON-объект
                var extraHeaders = {};
                var extraRaw = document
                    .getElementById("pf-extra-headers")
                    .value.trim();
                if (extraRaw) {
                    try {
                        extraHeaders = JSON.parse(extraRaw);
                    } catch (e) {
                        showProviderStatus("err", "Invalid JSON in extra headers");
                        return;
                    }
                    if (
                        typeof extraHeaders !== "object" ||
                        extraHeaders === null ||
                        Array.isArray(extraHeaders)
                    ) {
                        showProviderStatus(
                            "err",
                            "Invalid JSON in extra headers",
                        );
                        return;
                    }
                }

                var body = {
                    name: editingProvider || name,
                    display_name: display || name,
                    base_url: url,
                    api_key_env: keyenv || name.toUpperCase() + "_API_KEY",
                    api_key: key,
                    models_endpoint: models,
                    ca_bundle: ca,
                    verify_ssl: verifySsl,
                    default: isDefault,
                    requires_api_key: requiresKey,
                    pricing_mode: pricingMode,
                    extra_headers: extraHeaders,
                    enabled: enabled,
                };

                fetch("/providers", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify(body),
                })
                    .then(function (r) {
                        return r.json();
                    })
                    .then(function (data) {
                        if (data.status === "ok") {
                            // Ключ храним только в памяти вкладки — чтобы
                            // "Test connection" мог авторизоваться из браузера.
                            if (key) providerKeys[body.name] = key;
                            showProviderStatus(
                                "ok",
                                "Saved! Active: " + data.active,
                            );
                            clearProviderForm();
                            loadProviders();
                            setTimeout(function () {
                                document.getElementById(
                                    "provider-save-status",
                                ).className = "save-status";
                            }, 3000);
                        } else {
                            showProviderStatus("err", data.detail || "Error");
                        }
                    })
                    .catch(function (e) {
                        showProviderStatus("err", e.message);
                    });
            }

            function showProviderStatus(cls, msg) {
                var el = document.getElementById("provider-save-status");
                el.className = "save-status " + cls;
                el.textContent = msg;
            }

            function deleteProvider(name) {
                if (!confirm("Delete provider '" + name + "'?")) return;
                fetch("/providers/" + name, { method: "DELETE" })
                    .then(function (r) {
                        return r.json();
                    })
                    .then(function () {
                        loadProviders();
                    })
                    .catch(function (e) {
                        alert("Failed: " + e.message);
                    });
            }

            /** Текст ошибки из ответа API (FastAPI отдаёт detail). */
            function providerErrorText(data, fallback) {
                if (data && typeof data.detail === "string") return data.detail;
                if (data && data.detail) return JSON.stringify(data.detail);
                if (data && typeof data.error === "string") return data.error;
                return fallback || "Error";
            }

            /** Переключает флаг enabled провайдера. */
            function toggleProviderEnabled(name, enabled) {
                var p = providersInfo[name];
                if (!p) return;
                var body = {
                    name: name,
                    display_name: p.display_name || name,
                    base_url: p.base_url || "",
                    api_key_env: p.api_key_env || "",
                    models_endpoint: p.models_endpoint || "",
                    ca_bundle: p.ca_bundle || "",
                    verify_ssl: p.verify_ssl !== false,
                    default: p.default || false,
                    requires_api_key: p.requires_api_key !== false,
                    pricing_mode: p.pricing_mode || "auto",
                    extra_headers: p.extra_headers || {},
                    enabled: enabled,
                };
                fetch("/providers", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify(body),
                })
                    .then(function (r) {
                        return r.json();
                    })
                    .then(function (data) {
                        if (data.status === "ok") {
                            loadProviders();
                        } else {
                            // Например, default_provider выключить нельзя (400).
                            alert(
                                "Не удалось изменить enabled: " +
                                    providerErrorText(data),
                            );
                            // Перерисовка возвращает тумблер в состояние сервера.
                            loadProviders();
                        }
                    })
                    .catch(function (e) {
                        alert("Ошибка: " + e.message);
                        loadProviders();
                    });
            }

            /** Удаляет API-ключ провайдера через DELETE /providers/{name}/key. */
            function removeProviderKey(name) {
                if (
                    !confirm("Удалить API-ключ для провайдера '" + name + "'?")
                )
                    return;
                fetch("/providers/" + encodeURIComponent(name) + "/key", {
                    method: "DELETE",
                })
                    .then(function (r) {
                        return r.json();
                    })
                    .then(function (data) {
                        if (data.status === "ok") {
                            // Ключ мог остаться в памяти вкладки — убираем.
                            delete providerKeys[name];
                            loadProviders();
                        } else {
                            alert(
                                "Не удалось удалить ключ: " +
                                    providerErrorText(data),
                            );
                        }
                    })
                    .catch(function (e) {
                        alert("Ошибка: " + e.message);
                    });
            }

            // ========== Fine Tuning ==========
            let tuningCache = {};
            // A4: meta of the currently rendered role (context_limit / cap / effective)
            let tuningMeta = null;

            function updateSliderVal(sliderId, valId) {
                const slider = document.getElementById(sliderId);
                const val = document.getElementById(valId);
                if (slider && val)
                    val.textContent = parseFloat(slider.value).toFixed(1);
            }

            // ========== System prompt prefix editor ==========
            const PREFIX_EDITOR_FULL_HEIGHT = "calc(100vh - 160px)";

            function formatCharCount(n) {
                if (n >= 1000000) {
                    const m = n / 1000000;
                    const text =
                        m >= 100 ? Math.round(m) + "M" : m.toFixed(1).replace(/\.0$/, "") + "M";
                    return text + " символов";
                }
                if (n > 1000) {
                    const k = n / 1000;
                    const text =
                        k >= 100
                            ? Math.round(k) + "K"
                            : k.toFixed(1).replace(/\.0$/, "") + "K";
                    return text + " символов";
                }
                const mod10 = n % 10;
                const mod100 = n % 100;
                let word = "символов";
                if (mod10 === 1 && mod100 !== 11) {
                    word = "символ";
                } else if (
                    mod10 >= 2 &&
                    mod10 <= 4 &&
                    !(mod100 >= 12 && mod100 <= 14)
                ) {
                    word = "символа";
                }
                return n + " " + word;
            }

            function updatePrefixCount() {
                const ta = document.getElementById("tuning-prefix");
                const out = document.getElementById("tuning-prefix-count");
                if (!ta || !out) return;
                // Count code points, so emoji/surrogate pairs count as one char
                const n = Array.from(ta.value).length;
                out.textContent = formatCharCount(n);
            }

            function togglePrefixFullscreen() {
                const ta = document.getElementById("tuning-prefix");
                const btn = document.getElementById("btn-toggle-prefix-full");
                if (!ta || !btn) return;
                const expanded = btn.getAttribute("aria-expanded") === "true";
                if (expanded) {
                    ta.style.height = "";
                    ta.style.minHeight = "";
                    btn.setAttribute("aria-expanded", "false");
                    btn.textContent = "⛶ Expand";
                    btn.title = "Развернуть редактор на весь экран";
                } else {
                    ta.style.height = PREFIX_EDITOR_FULL_HEIGHT;
                    ta.style.minHeight = PREFIX_EDITOR_FULL_HEIGHT;
                    btn.setAttribute("aria-expanded", "true");
                    btn.textContent = "⛶ Collapse";
                    btn.title = "Свернуть редактор";
                }
                ta.focus();
            }

            async function loadTuning() {
                try {
                    const resp = await fetch("/roles/tuning");
                    tuningCache = await resp.json();
                    renderTuning();
                } catch (e) {
                    document.getElementById("tuning-status").className =
                        "save-status err";
                    document.getElementById("tuning-status").textContent =
                        "Failed to load: " + e.message;
                }
            }

            function onRoleChange() {
                renderTuning();
            }

            function renderTuning() {
                const role = document.getElementById("tuning-role").value;
                const data = tuningCache[role];
                if (!data) return;

                setSlider("tuning-temperature", data.temperature);
                setSlider("tuning-top_p", data.top_p);
                setSlider("tuning-presence_penalty", data.presence_penalty);
                setSlider("tuning-frequency_penalty", data.frequency_penalty);

                document.getElementById("tuning-prefix").value =
                    data.system_prompt_prefix || "";
                updatePrefixCount();

                // Fetch role detail for context_limit / cap / provider
                refreshTuningMeta(role);
            }

            // Group digits with a thin space: 262144 -> "262 144"
            function formatTokens(n) {
                return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, " ");
            }

            // A4b: re-read role meta for the Context / Max Tokens rows
            function refreshTuningMeta(role) {
                fetch("/roles/" + encodeURIComponent(role) + "/tuning")
                    .then((r) => r.json())
                    .then((d) => {
                        // Ignore stale responses if the user already switched role
                        if (
                            document.getElementById("tuning-role").value !==
                            role
                        ) {
                            return;
                        }
                        applyTuningMeta(d);
                    })
                    .catch(() => {
                        if (
                            document.getElementById("tuning-role").value !==
                            role
                        ) {
                            return;
                        }
                        applyTuningMeta({
                            context_limit: null,
                            max_tokens_cap: null,
                            max_tokens_effective: null,
                            max_tokens: null,
                            provider_display_name: "",
                        });
                    });
            }

            function applyTuningMeta(d) {
                tuningMeta = d || {};

                const limit = d.context_limit;
                const cap = d.max_tokens_cap;

                document.getElementById("tuning-context-limit").textContent =
                    limit ? formatTokens(limit) + " tokens" : "unknown";

                document.getElementById(
                    "tuning-context-provider",
                ).textContent = d.provider_display_name
                    ? "· " + d.provider_display_name
                    : "";

                document.getElementById("tuning-max-tokens-cap").textContent =
                    cap == null
                        ? "cap: unknown"
                        : "cap: " + formatTokens(cap) + " (60% of context)";

                // Empty input = "auto" (max_tokens: null on the wire)
                const input = document.getElementById("tuning-max-tokens");
                input.value = d.max_tokens == null ? "" : String(d.max_tokens);
                input.placeholder =
                    d.max_tokens_effective == null
                        ? "auto"
                        : formatTokens(d.max_tokens_effective);

                updateMaxTokensHint();
            }

            // A4: warn if value exceeds cap (saving is not blocked)
            function updateMaxTokensHint() {
                const input = document.getElementById("tuning-max-tokens");
                const warn = document.getElementById("tuning-max-tokens-warn");
                if (!input || !warn) return;

                const raw = input.value.trim();
                const cap = tuningMeta ? tuningMeta.max_tokens_cap : null;
                warn.className = "tuning-hint";

                if (raw === "" || cap == null) {
                    warn.textContent = "";
                    return;
                }

                const val = Number(raw);
                if (!Number.isInteger(val) || val <= 0) {
                    warn.textContent = "must be a positive integer";
                    warn.className = "tuning-hint-warn";
                    return;
                }

                warn.textContent =
                    val > cap ? "будет обрезано до " + formatTokens(cap) : "";
                if (val > cap) warn.className = "tuning-hint-warn";
            }

            function setSlider(id, value) {
                const el = document.getElementById(id);
                if (!el) return;
                el.value = value;
                const valId = "val-" + id.replace("tuning-", "");
                const valEl = document.getElementById(valId);
                if (valEl) valEl.textContent = parseFloat(value).toFixed(1);
            }

            async function saveTuning() {
                const role = document.getElementById("tuning-role").value;
                const status = document.getElementById("tuning-status");
                const btn = document.getElementById("btn-save-tuning");

                // A4: empty input -> null (auto), otherwise a positive integer
                const maxTokensRaw = document
                    .getElementById("tuning-max-tokens")
                    .value.trim();
                let maxTokens = null;
                if (maxTokensRaw !== "") {
                    const parsed = Number(maxTokensRaw);
                    if (!Number.isInteger(parsed) || parsed <= 0) {
                        status.className = "save-status err";
                        status.textContent =
                            "max_tokens must be a positive integer or empty (auto)";
                        return;
                    }
                    maxTokens = parsed;
                }

                const data = {
                    temperature: parseFloat(
                        document.getElementById("tuning-temperature").value,
                    ),
                    top_p: parseFloat(
                        document.getElementById("tuning-top_p").value,
                    ),
                    presence_penalty: parseFloat(
                        document.getElementById("tuning-presence_penalty")
                            .value,
                    ),
                    frequency_penalty: parseFloat(
                        document.getElementById("tuning-frequency_penalty")
                            .value,
                    ),
                    system_prompt_prefix:
                        document.getElementById("tuning-prefix").value,
                    max_tokens: maxTokens,
                };

                btn.disabled = true;
                try {
                    const resp = await fetch("/roles/" + role + "/tuning", {
                        method: "PUT",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify(data),
                    });
                    const result = await resp.json();
                    if (result.status === "ok") {
                        tuningCache[role] = result.tuning;
                        refreshTuningMeta(role);
                        status.className = "save-status ok";
                        status.textContent = "Saved!";
                    } else {
                        status.className = "save-status err";
                        status.textContent = result.detail || "Error";
                    }
                } catch (e) {
                    status.className = "save-status err";
                    status.textContent = e.message;
                } finally {
                    btn.disabled = false;
                    setTimeout(() => {
                        status.className = "save-status";
                        status.textContent = "";
                    }, 3000);
                }
            }

            function resetTuning() {
                const role = document.getElementById("tuning-role").value;
                const defaults = {
                    coordinator: {
                        temperature: 0.7,
                        top_p: 0.9,
                        presence_penalty: 0.0,
                        frequency_penalty: 0.0,
                    },
                    worker_default: {
                        temperature: 0.3,
                        top_p: 0.9,
                        presence_penalty: 0.0,
                        frequency_penalty: 0.0,
                    },
                    worker_img: {
                        temperature: 0.5,
                        top_p: 0.9,
                        presence_penalty: 0.0,
                        frequency_penalty: 0.0,
                    },
                };
                const d = defaults[role] || defaults.coordinator;
                setSlider("tuning-temperature", d.temperature);
                setSlider("tuning-top_p", d.top_p);
                setSlider("tuning-presence_penalty", d.presence_penalty);
                setSlider("tuning-frequency_penalty", d.frequency_penalty);
                document.getElementById("tuning-prefix").value = "";
                updatePrefixCount();
                document.getElementById("tuning-max-tokens").value = "";
                updateMaxTokensHint();

                const status = document.getElementById("tuning-status");
                status.className = "save-status ok";
                status.textContent = "Reset to defaults — click Save to apply";
                setTimeout(() => {
                    status.className = "save-status";
                    status.textContent = "";
                }, 3000);
            }