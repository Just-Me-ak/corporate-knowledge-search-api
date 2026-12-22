import { api, type QueryRow } from "../api.js";
import { h, mount } from "../dom.js";
import { dateTime, plural } from "../format.js";

const PAGE = 50;
const FILTERS: Record<string, string> = {
  all: "Все вопросы",
  unanswered: "Без подтверждённого ответа",
  disliked: "Оценены как неудачные",
  liked: "Оценены как полезные",
};
const CHANNELS: Record<string, string> = { telegram: "Telegram", mcp: "ИИ-ассистент", admin: "Проверка", api: "API" };

function detail(r: QueryRow): HTMLElement {
  const sources = new Map((r.sources ?? []).map((s) => [s.n, s]));
  return h("div", { class: "stack", style: "gap:10px;padding:6px 0" },
    r.rewritten ? h("p", { class: "small muted" }, `Понят как: «${r.rewritten}»`) : null,
    r.claims?.length
      ? h("div", {}, r.claims.map((c) => {
          const src = sources.get(c.source);
          return h("div", { class: "claim" },
            h("p", {}, c.text, " ", src ? h("a", { href: `#/documents/${src.document_id}` }, `[${c.source}]`) : `[${c.source}]`),
            h("blockquote", {}, `«${c.quote}»`));
        }))
      : h("p", { class: "small", style: "white-space:pre-wrap" }, r.answer ?? ""),
    r.error ? h("p", { class: "error small" }, r.error) : null,
    h("div", { class: "row" },
      h("a", { class: "btn", href: `#/search?q=${encodeURIComponent(r.question)}` }, "Разобрать в проверке поиска")),
  );
}

export async function queriesView(root: HTMLElement, params: URLSearchParams): Promise<void> {
  const filter = params.get("filter") ?? "all";
  const q = params.get("q") ?? "";
  const page = Math.max(0, Number(params.get("page") ?? 0));
  const go = (patch: Record<string, string>) => {
    const next = new URLSearchParams({ filter, q, ...patch });
    for (const [k, v] of Array.from(next.entries())) if (!v || (k === "filter" && v === "all")) next.delete(k);
    location.hash = `#/queries${next.toString() ? "?" + next.toString() : ""}`;
  };

  const query = new URLSearchParams({ filter, limit: String(PAGE), offset: String(page * PAGE) });
  if (q) query.set("q", q);
  const { items, total } = await api<{ items: QueryRow[]; total: number }>(`/queries?${query}`);

  const search = h("input", { type: "search", value: q, placeholder: "Текст вопроса" });
  const open = new Set<number>();
  const tbody = h("tbody");

  const renderRows = () => {
    mount(tbody, items.flatMap((r) => {
      const main = h("tr", { class: "click", onclick: () => { open.has(r.id) ? open.delete(r.id) : open.add(r.id); renderRows(); } },
        h("td", { style: "white-space:nowrap" }, dateTime(r.created_at)),
        h("td", { class: "doc-cell" }, h("div", {}, r.question)),
        h("td", {}, r.verified
          ? h("span", { class: "tag ok" }, `подтверждено ${r.verified} из ${r.total}`)
          : h("span", { class: "tag fail" }, r.error ? "ошибка" : "нет ответа")),
        h("td", {}, r.feedback === 1 ? "👍" : r.feedback === -1 ? "👎" : ""),
        h("td", { class: "small muted opt" }, CHANNELS[r.channel] ?? r.channel),
        h("td", { class: "num opt" }, r.latency_ms ? `${(r.latency_ms / 1000).toFixed(1)} с` : "—"),
      );
      return open.has(r.id) ? [main, h("tr", { class: "detail-row" }, h("td", { colspan: 6 }, detail(r)))] : [main];
    }));
  };
  renderRows();

  mount(root,
    h("div", { class: "head" }, h("div", {}, h("h1", {}, "Вопросы"),
      h("p", {}, "Что спрашивают пользователи и что получают в ответ. Вопросы без ответа подсказывают, каких документов не хватает в базе."))),
    h("form", { class: "filters", style: "grid-template-columns:2fr 1fr", onsubmit: (e: Event) => { e.preventDefault(); go({ q: search.value.trim(), page: "" }); } },
      h("label", {}, "Поиск по вопросам", search),
      h("label", {}, "Показать",
        h("select", { onchange: (e: Event) => go({ filter: (e.target as HTMLSelectElement).value, page: "" }) },
          Object.entries(FILTERS).map(([k, v]) => h("option", { value: k, selected: k === filter }, v))))),
    items.length
      ? h("div", { class: "table-wrap" }, h("table", {},
          h("thead", {}, h("tr", {}, h("th", {}, "Когда"), h("th", {}, "Вопрос"), h("th", {}, "Результат"), h("th", {}, "Оценка"),
            h("th", { class: "opt" }, "Откуда"), h("th", { class: "opt" }, "Время"))),
          tbody))
      : h("div", { class: "panel empty" }, filter === "all" && !q ? "Вопросов пока не было." : "Таких вопросов нет."),
    h("div", { class: "pager" },
      h("span", {}, total ? plural(total, "вопрос", "вопроса", "вопросов") : ""),
      total > PAGE ? h("div", { class: "row" },
        h("button", { disabled: page === 0, onclick: () => go({ page: String(page - 1) }) }, "Назад"),
        h("button", { disabled: (page + 1) * PAGE >= total, onclick: () => go({ page: String(page + 1) }) }, "Дальше")) : null),
  );
}
