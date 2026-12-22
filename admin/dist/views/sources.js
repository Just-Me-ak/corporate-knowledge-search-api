import { api, ApiError } from "../api.js";
import { h, mount, spinner, toast } from "../dom.js";
import { ago, plural, progress, runTag } from "../format.js";
const lines = (v) => v.split("\n").map((s) => s.trim()).filter(Boolean);
function previewPanel(p) {
    return h("div", { class: "preview" }, h("p", {}, h("b", {}, plural(p.pages.length, "страница", "страницы", "страниц")), " и ", h("b", {}, plural(p.files_total, "файл", "файла", "файлов")), p.limited ? " — это только начало: пробный обход останавливается на 30 страницах." : " — раздел пройден целиком."), p.errors.length ? h("p", { class: "error small" }, `Не открылись: ${p.errors.slice(0, 3).map((e) => e.url).join(", ")}`) : null, h("div", { class: "two" }, h("div", {}, h("h3", {}, "Страницы"), h("ul", { class: "url-list" }, p.pages.slice(0, 30).map((u) => h("li", {}, u)))), h("div", {}, h("h3", {}, "Файлы"), p.files.length
        ? h("ul", { class: "url-list" }, p.files.slice(0, 40).map((f) => h("li", {}, f.title ? h("span", {}, f.title, h("br"), h("span", { class: "muted" }, f.url)) : f.url)))
        : h("p", { class: "muted small" }, "Файлов на этих страницах нет."))));
}
function sourceForm(existing, onDone) {
    const cfg = existing?.config ?? {};
    let kind = existing?.kind ?? "website";
    const starts = cfg.start_urls ?? [];
    const name = h("input", { type: "text", value: existing?.name ?? "", placeholder: "Например, раздел для студентов" });
    const kindSel = h("select", { disabled: existing !== null }, h("option", { value: "website", selected: kind === "website" }, "Раздел сайта"), h("option", { value: "upload", selected: kind === "upload" }, "Файлы, загружаемые вручную"));
    const section = h("input", { type: "text", value: starts[0] ?? "", placeholder: "https://www.example.org/students/" });
    const stay = h("input", { type: "checkbox", checked: cfg.stay_in_section ?? true });
    const moreStarts = h("textarea", { rows: 2, placeholder: "По одному адресу в строке" });
    moreStarts.value = starts.slice(1).join("\n");
    const include = h("textarea", { rows: 2, placeholder: "^https://www\\.example\\.org/students/" });
    include.value = (cfg.include_patterns ?? []).join("\n");
    const exclude = h("textarea", { rows: 2, placeholder: "\\?print=" });
    exclude.value = (cfg.exclude_patterns ?? []).join("\n");
    const maxPages = h("input", { type: "number", min: 1, value: String(cfg.max_pages ?? 300) });
    const maxFiles = h("input", { type: "number", min: 0, value: String(cfg.max_files ?? 500) });
    const depth = h("input", { type: "number", min: 0, max: 10, value: String(cfg.max_depth ?? 3) });
    const sitemap = h("input", { type: "checkbox", checked: cfg.use_sitemap ?? false });
    const err = h("p", { class: "error", hidden: true });
    const previewHost = h("div");
    const submit = h("button", { class: "primary", type: "submit" }, existing ? "Сохранить изменения" : "Добавить источник");
    const collect = () => {
        const urls = [section.value.trim(), ...lines(moreStarts.value)].filter(Boolean);
        if (!urls.length || urls.some((u) => !/^https?:\/\/\S+/.test(u))) {
            err.textContent = "Укажите адрес раздела, начинающийся с http:// или https://.";
            err.hidden = false;
            return null;
        }
        return {
            start_urls: urls,
            stay_in_section: stay.checked,
            include_patterns: lines(include.value),
            exclude_patterns: lines(exclude.value),
            max_pages: Number(maxPages.value) || 300,
            max_files: Number(maxFiles.value) || 0,
            max_depth: Number(depth.value) || 0,
            use_sitemap: sitemap.checked,
        };
    };
    const previewBtn = h("button", {
        type: "button",
        onclick: async () => {
            err.hidden = true;
            const config = collect();
            if (!config)
                return;
            previewBtn.disabled = true;
            mount(previewHost, h("p", { class: "muted" }, spinner(), "  Прохожу первые страницы раздела, это до минуты…"));
            try {
                mount(previewHost, previewPanel(await api("/sources/preview", { json: config })));
            }
            catch (ex) {
                mount(previewHost, h("p", { class: "error" }, ex instanceof Error ? ex.message : String(ex)));
            }
            finally {
                previewBtn.disabled = false;
            }
        },
    }, "Проверить, что попадёт в базу");
    const siteFields = h("div", { class: "stack", style: "gap:14px" }, h("label", {}, "Адрес раздела сайта", section), h("label", { class: "check" }, stay, "Не выходить за пределы этого раздела"), h("p", { class: "hint", style: "margin-top:-8px" }, "Файлы (PDF, DOC, DOCX), на которые ссылаются страницы раздела, скачиваются, даже если лежат в другой папке сайта."), h("details", {}, h("summary", {}, "Дополнительные настройки"), h("div", { class: "grid-form", style: "margin-top:14px" }, h("label", { class: "wide" }, "Ещё начальные адреса", moreStarts), h("label", {}, "Обходить только адреса по шаблонам", include, h("span", { class: "hint" }, "Регулярные выражения, по одному в строке. Если заданы, заменяют «не выходить за пределы раздела».")), h("label", {}, "Пропускать адреса", exclude, h("span", { class: "hint" }, "Например, версии для печати и поиск по сайту.")), h("label", {}, "Максимум страниц", maxPages), h("label", {}, "Максимум файлов", maxFiles), h("label", {}, "Глубина переходов", depth, h("span", { class: "hint" }, "Сколько ссылок подряд можно пройти от начального адреса.")), h("label", { class: "check" }, sitemap, "Добавить адреса из sitemap.xml всего сайта"))), h("div", { class: "row" }, previewBtn), previewHost);
    siteFields.hidden = kind !== "website";
    kindSel.addEventListener("change", () => { kind = kindSel.value; siteFields.hidden = kind !== "website"; });
    return h("form", {
        class: "panel stack",
        onsubmit: async (e) => {
            e.preventDefault();
            err.hidden = true;
            if (!name.value.trim()) {
                err.textContent = "Укажите название источника.";
                err.hidden = false;
                return;
            }
            const config = kind === "website" ? collect() : null;
            if (kind === "website" && !config)
                return;
            submit.disabled = true;
            try {
                const payload = { name: name.value.trim(), ...(config ? { config } : {}) };
                if (existing)
                    await api(`/sources/${existing.id}`, { method: "PATCH", json: payload });
                else
                    await api("/sources", { json: { ...payload, kind } });
                toast(existing ? "Изменения сохранены" : "Источник добавлен");
                onDone();
            }
            catch (ex) {
                err.textContent = ex instanceof ApiError ? ex.message : String(ex);
                err.hidden = false;
            }
            finally {
                submit.disabled = false;
            }
        },
    }, h("h2", {}, existing ? `Настройки: ${existing.name}` : "Новый источник"), h("div", { class: "grid-form" }, h("label", {}, "Название", name), h("label", {}, "Тип", kindSel)), siteFields, err, h("div", { class: "row" }, submit, h("button", { type: "button", onclick: onDone }, "Отмена")));
}
export async function sourcesView(root) {
    let timer;
    const formHost = h("div");
    const render = async () => {
        const sources = await api("/sources");
        clearTimeout(timer);
        if (sources.some((s) => s.last_run?.status === "running")) {
            timer = window.setTimeout(() => void render().catch(() => undefined), 3000);
        }
        const showForm = (src) => {
            mount(formHost, sourceForm(src, () => { mount(formHost); void render(); }));
            formHost.scrollIntoView({ behavior: "smooth", block: "start" });
        };
        const action = async (fn, done) => {
            try {
                await fn();
                toast(done);
                await render();
            }
            catch (e) {
                toast(e instanceof Error ? e.message : String(e), "err");
            }
        };
        const uploadButton = (src) => {
            const input = h("input", {
                type: "file", multiple: true, accept: ".pdf,.docx,.doc,.txt", hidden: true,
                onchange: () => {
                    if (!input.files?.length)
                        return;
                    const form = new FormData();
                    for (const f of Array.from(input.files))
                        form.append("files", f);
                    const n = input.files.length;
                    void action(() => api(`/sources/${src.id}/upload`, { form }), `${plural(n, "файл отправлен", "файла отправлены", "файлов отправлено")} на обработку`);
                },
            });
            return h("span", {}, input, h("button", { onclick: () => input.click() }, "Загрузить файлы"));
        };
        const rows = sources.map((s) => {
            const r = s.last_run;
            const running = r?.status === "running";
            return h("tr", {}, h("td", { class: "doc-cell" }, h("div", { style: "font-weight:500" }, s.name, s.enabled ? null : h("span", { class: "tag", style: "margin-left:8px" }, "выключен")), h("div", { class: "doc-url" }, s.kind === "website" ? (s.config.start_urls ?? []).join(", ") : "Файлы, загруженные вручную")), h("td", { class: "num" }, h("a", { href: `#/documents?source=${s.id}` }, s.documents.toLocaleString("ru-RU"))), h("td", {}, h("div", { class: "row", style: "gap:6px" }, runTag(r), running ? spinner() : null), r ? h("div", { class: "small muted", style: "margin-top:4px" }, running ? progress(r) : ago(r.started_at)) : null, r?.error && !running ? h("div", { class: "error small" }, r.error) : null), h("td", {}, h("div", { class: "row", style: "gap:6px" }, s.kind === "website"
                ? running
                    ? h("button", { disabled: r?.cancel_requested, onclick: () => void action(() => api(`/runs/${r.id}/cancel`, { method: "POST" }), "Обновление остановится после текущего документа") }, "Остановить")
                    : h("button", { disabled: !s.enabled, onclick: () => void action(() => api(`/sources/${s.id}/sync`, { method: "POST" }), "Обновление запущено") }, "Обновить сейчас")
                : uploadButton(s), s.kind === "website" ? h("button", { onclick: () => showForm(s) }, "Настроить") : null, h("button", { onclick: () => void action(() => api(`/sources/${s.id}`, { method: "PATCH", json: { enabled: !s.enabled } }), s.enabled ? "Источник выключен" : "Источник включён") }, s.enabled ? "Выключить" : "Включить"), h("button", {
                class: "danger",
                onclick: () => {
                    if (confirm(`Удалить источник «${s.name}» и все его документы (${s.documents}) из базы?`)) {
                        void action(() => api(`/sources/${s.id}`, { method: "DELETE" }), "Источник удалён");
                    }
                },
            }, "Удалить"))));
        });
        mount(root, h("div", { class: "head" }, h("div", {}, h("h1", {}, "Источники"), h("p", {}, "Откуда система берёт документы. Разделы сайта обновляются каждую ночь автоматически, а также по кнопке.")), h("button", { class: "primary", onclick: () => showForm(null) }, "Добавить источник")), h("div", { class: "stack" }, formHost, sources.length
            ? h("div", { class: "table-wrap" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Источник"), h("th", {}, "Документов"), h("th", {}, "Обновление"), h("th", {}, ""))), h("tbody", {}, rows)))
            : h("div", { class: "panel empty" }, "Источников пока нет. Добавьте раздел сайта организации или источник для загрузки файлов.")));
    };
    await render();
    return () => clearTimeout(timer);
}
