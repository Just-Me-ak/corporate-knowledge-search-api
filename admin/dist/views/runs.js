import { api } from "../api.js";
import { h, mount, toast } from "../dom.js";
import { dateTime, duration, runTag } from "../format.js";
const STAGE = { fetch: "загрузка", parse: "разбор", index: "индексация" };
export async function runsView(root) {
    let timer;
    const open = new Set();
    const render = async () => {
        const runs = await api("/runs?limit=50");
        clearTimeout(timer);
        if (runs.some((r) => r.status === "running"))
            timer = window.setTimeout(() => void render().catch(() => undefined), 4000);
        const n = (v) => h("td", { class: "num" }, v ? v.toLocaleString("ru-RU") : "—");
        const rows = [];
        for (const r of runs) {
            const s = r.stats ?? {};
            const errCell = h("td", { class: "num" }, r.error_count
                ? h("button", { class: "link", onclick: () => { open.has(r.id) ? open.delete(r.id) : open.add(r.id); void render(); } }, `${r.error_count} ${open.has(r.id) ? "▴" : "▾"}`)
                : "—");
            rows.push(h("tr", {}, h("td", {}, r.source_name ?? `#${r.source_id}`), h("td", { style: "white-space:nowrap" }, dateTime(r.started_at)), h("td", { class: "num" }, duration(r.duration_s)), h("td", {}, h("div", { class: "row", style: "gap:6px" }, runTag(r), r.status === "running" && !r.cancel_requested
                ? h("button", { class: "link", onclick: async () => {
                        try {
                            await api(`/runs/${r.id}/cancel`, { method: "POST" });
                            toast("Обновление остановится после текущего документа");
                            void render();
                        }
                        catch (e) {
                            toast(e instanceof Error ? e.message : String(e), "err");
                        }
                    } }, "остановить")
                : null)), n(s.pages), n(s.files), n(s.new), n(s.updated), n((s.unchanged ?? 0) + (s.not_modified ?? 0)), n(s.ocr), n(s.removed), errCell));
            if (r.error)
                rows.push(h("tr", {}, h("td", { colspan: 12, class: "error small" }, r.error)));
            if (open.has(r.id)) {
                const cell = h("td", { colspan: 12 }, h("p", { class: "muted small" }, "Загрузка…"));
                rows.push(h("tr", { class: "detail-row" }, cell));
                void api(`/runs/${r.id}/errors`).then((errs) => {
                    const list = errs.map((e) => h("tr", {}, h("td", { class: "small" }, STAGE[e.stage] ?? e.stage), h("td", { class: "small", style: "word-break:break-all" }, h("a", { href: e.url, target: "_blank", rel: "noopener" }, e.url)), h("td", { class: "small error" }, e.message)));
                    mount(cell, h("table", { class: "inner" }, h("tbody", {}, list)));
                });
            }
        }
        mount(root, h("div", { class: "head" }, h("div", {}, h("h1", {}, "Обновления"), h("p", {}, "История обходов источников. Пока обновление идёт, таблица обновляется сама. Нажмите на число ошибок, чтобы увидеть адреса."))), runs.length
            ? h("div", { class: "table-wrap" }, h("table", {}, h("thead", {}, h("tr", {}, ["Источник", "Начато", "Длилось", "Статус", "Страниц", "Файлов", "Новых", "Изменено", "Без изменений", "OCR", "Убрано", "Ошибок"].map((t) => h("th", {}, t)))), h("tbody", {}, rows)))
            : h("div", { class: "panel empty" }, "Обновлений ещё не было. Запустите его на странице источников."));
    };
    await render();
    return () => clearTimeout(timer);
}
