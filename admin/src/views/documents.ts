import { api, type DocDetail, type DocRow } from "../api.js";
import { h, mount, toast } from "../dom.js";
import { DOC_TYPES, date, dateTime, numberAndDate, plural, stamp, statusLabel, typeLabel } from "../format.js";

const PAGE = 50;

const STATES: Record<string, string> = {
  indexed: "В поиске",
  needs_ocr: "Сканы без текста",
  no_number: "Приказы без номера",
  excluded: "Исключены вручную",
  removed: "Пропали с сайта",
  all: "Все",
};

export async function documentsView(root: HTMLElement, params: URLSearchParams): Promise<void> {
  const q = params.get("q") ?? "";
  const type = params.get("type") ?? "";
  const state = params.get("state") ?? "indexed";
  const status = params.get("status") ?? "";
  const source = params.get("source") ?? "";
  const page = Math.max(0, Number(params.get("page") ?? 0));

  const go = (patch: Record<string, string>) => {
    const next = new URLSearchParams({ q, type, state, status, source, ...patch });
    for (const [k, v] of Array.from(next.entries())) if (!v || (k === "state" && v === "indexed")) next.delete(k);
    location.hash = `#/documents${next.toString() ? "?" + next.toString() : ""}`;
  };

  const query = new URLSearchParams({ state, limit: String(PAGE), offset: String(page * PAGE) });
  if (q) query.set("q", q);
  if (type) query.set("doc_type", type);
  if (status) query.set("status", status);
  if (source) query.set("source_id", source);
  const { items, total } = await api<{ items: DocRow[]; total: number }>(`/documents?${query}`);

  const search = h("input", { type: "search", value: q, placeholder: "Название, номер или адрес" });
  const filters = h("form", {
    class: "filters",
    onsubmit: (e: Event) => { e.preventDefault(); go({ q: search.value.trim(), page: "" }); },
  },
    h("label", {}, "Поиск по реестру", search),
    h("label", {}, "Вид документа",
      h("select", { onchange: (e: Event) => go({ type: (e.target as HTMLSelectElement).value, page: "" }) },
        h("option", { value: "" }, "Все виды"),
        Object.entries(DOC_TYPES).map(([k, v]) => h("option", { value: k, selected: k === type }, v)))),
    h("label", {}, "Статус",
      h("select", { onchange: (e: Event) => go({ status: (e.target as HTMLSelectElement).value, page: "" }) },
        h("option", { value: "" }, "Любой"),
        ["active", "superseded", "revoked"].map((v) => h("option", { value: v, selected: status === v }, statusLabel(v))))),
    h("label", {}, "Показать",
      h("select", { onchange: (e: Event) => go({ state: (e.target as HTMLSelectElement).value, page: "" }) },
        Object.entries(STATES).map(([k, v]) => h("option", { value: k, selected: k === state }, v)))),
  );

  const rows = items.map((d) =>
    h("tr", { class: "click", onclick: () => { location.hash = `#/documents/${d.id}`; } },
      h("td", { class: "doc-cell" }, h("div", { class: "doc-title" }, d.title || "Без названия"), h("div", { class: "doc-url" }, d.url)),
      h("td", {}, typeLabel(d.doc_type)),
      h("td", { class: "num", style: "white-space:nowrap" }, numberAndDate(d)),
      h("td", {}, stamp(d), d.ocr_used ? h("span", { class: "tag ocr" }, "OCR") : null,
        d.needs_ocr ? h("span", { class: "tag ocr" }, "нет текста") : null),
      h("td", { class: "num opt" }, d.chunks),
    ));

  const from = total ? page * PAGE + 1 : 0;
  const to = Math.min(total, (page + 1) * PAGE);

  mount(root,
    h("div", { class: "head" },
      h("div", {}, h("h1", {}, "Документы"),
        h("p", {}, "Всё, что система нашла и проиндексировала. Откройте документ, чтобы проверить извлечённый текст, связи и статус.")),
      state === "needs_ocr"
        ? h("button", {
            class: "primary",
            onclick: async () => {
              try {
                const r = await api<{ queued: number }>("/documents/reocr", { method: "POST" });
                toast(r.queued ? `${plural(r.queued, "документ поставлен", "документа поставлены", "документов поставлено")} на распознавание — это займёт время` : "Распознавать нечего");
              } catch (e) { toast(e instanceof Error ? e.message : String(e), "err"); }
            },
          }, "Распознать заново")
        : null,
    ),
    filters,
    items.length
      ? h("div", { class: "table-wrap" }, h("table", {},
          h("thead", {}, h("tr", {}, h("th", {}, "Документ"), h("th", {}, "Вид"), h("th", {}, "Номер и дата"), h("th", {}, "Статус"), h("th", { class: "opt" }, "Фрагменты"))),
          h("tbody", {}, rows)))
      : h("div", { class: "panel empty" }, q || type || status ? "По этим условиям ничего не нашлось. Сбросьте часть фильтров." : "Документов пока нет."),
    total > PAGE
      ? h("div", { class: "pager" },
          h("span", { class: "num" }, `Показаны ${from}–${to} из ${total.toLocaleString("ru-RU")}`),
          h("div", { class: "row" },
            h("button", { disabled: page === 0, onclick: () => go({ page: String(page - 1) }) }, "Назад"),
            h("button", { disabled: to >= total, onclick: () => go({ page: String(page + 1) }) }, "Дальше")))
      : h("div", { class: "pager" }, h("span", {}, total ? plural(total, "документ", "документа", "документов") : "")),
  );
}

const RELATION: Record<string, string> = { revokes: "Отменяет", amends: "Изменяет" };
const BACK_RELATION: Record<string, string> = { revokes: "Отменён документом", amends: "Изменён документом" };

export async function documentView(root: HTMLElement, id: string): Promise<void> {
  const d = await api<DocDetail>(`/documents/${id}`);

  const act = async (fn: () => Promise<unknown>, done: string) => {
    try { await fn(); toast(done); await documentView(root, id); } catch (e) { toast(e instanceof Error ? e.message : String(e), "err"); }
  };

  const isHttp = /^https?:\/\//.test(d.url);
  const original = isHttp ? d.url : `/files/${d.id}`;
  const meta = h("dl", { class: "meta" },
    h("dt", {}, "Вид"), h("dd", {}, typeLabel(d.doc_type)),
    h("dt", {}, "Номер и дата"), h("dd", { class: "num" }, numberAndDate(d)),
    h("dt", {}, "Источник"), h("dd", {}, d.source_name ?? "—"),
    h("dt", {}, "Адрес"), h("dd", {}, h("a", { href: original, target: "_blank", rel: "noopener" }, isHttp ? d.url : "загружен вручную — скачать")),
    d.period ? [h("dt", {}, "Период"), h("dd", {}, `${d.period}/${d.period + 1}`)] : null,
    h("dt", {}, "Фрагментов в индексе"), h("dd", { class: "num" }, d.chunks),
    h("dt", {}, "Обновлён в базе"), h("dd", {}, dateTime(d.updated_at)),
    d.ocr_used ? [h("dt", {}, "Распознавание"), h("dd", {}, "Текст получен через OCR — возможны опечатки")] : null,
  );

  const relItems = [
    ...d.relations.map((r) => h("li", {},
      h("span", { class: "muted" }, `${RELATION[r.relation] ?? r.relation}: `),
      r.target_document_id
        ? h("a", { href: `#/documents/${r.target_document_id}` }, r.target_title ?? `№ ${r.target_number}`)
        : `№ ${r.target_number}${r.target_date ? ` от ${date(r.target_date)}` : ""} (нет в базе)`)),
    ...d.referenced_by.map((r) => h("li", {},
      h("span", { class: "muted" }, `${BACK_RELATION[r.relation] ?? r.relation}: `),
      h("a", { href: `#/documents/${r.id}` }, r.title ?? `№ ${r.doc_number}`))),
  ];

  const text = d.text ?? "";
  mount(root,
    h("p", { style: "margin-bottom:18px" }, h("a", { href: "#/documents" }, "Все документы")),
    h("div", { class: "doc-head", style: "margin-bottom:22px" },
      h("h1", {}, d.title || "Без названия"),
      stamp(d, true),
    ),
    h("div", { class: "row", style: "margin-bottom:22px" },
      h("a", { class: "btn", href: `#/graph?doc=${d.id}` }, "Граф связей"),
      h("a", { class: "btn", href: original, target: "_blank", rel: "noopener" }, "Открыть оригинал"),
      h("button", { onclick: () => void act(() => api(`/documents/${id}/reindex`, { method: "POST" }), "Документ поставлен на переиндексацию") }, "Переиндексировать"),
      d.excluded
        ? h("button", { onclick: () => void act(() => api(`/documents/${id}`, { method: "PATCH", json: { excluded: false } }), "Документ снова участвует в поиске") }, "Вернуть в поиск")
        : h("button", { class: "danger", onclick: () => void act(() => api(`/documents/${id}`, { method: "PATCH", json: { excluded: true } }), "Документ исключён из поиска") }, "Исключить из поиска"),
    ),
    h("div", { class: "stack" },
      d.status === "superseded" && d.superseded_by
        ? h("div", { class: "panel notice" }, "Это прошлая редакция. Действующая: ",
            h("a", { href: `#/documents/${d.superseded_by}` }, d.superseded_by_title ?? "новая редакция"),
            ". По умолчанию поиск показывает только действующую.")
        : null,
      d.needs_ocr || !text.trim()
        ? h("div", { class: "panel", style: "border-color:var(--ochre)" },
            h("p", {}, d.needs_ocr
              ? "Текст документа не удалось получить: это скан или фотографии страниц, и распознавание не дало читаемого текста. В поиске документ находится только по названию."
              : "Текст из документа извлечь не удалось."),
            d.ocr_error ? h("p", { class: "small muted", style: "margin-top:6px" }, `Причина: ${d.ocr_error}`) : null)
        : null,
      h("div", { class: "panel" }, h("h2", {}, "Сведения"), meta),
      relItems.length ? h("div", { class: "panel" }, h("h2", {}, "Связанные документы"), h("ul", { class: "rel-list" }, relItems)) : null,
      d.older_versions.length
        ? h("div", { class: "panel" }, h("h2", {}, "Прошлые редакции"),
            h("ul", { class: "rel-list" }, d.older_versions.map((v) => h("li", {},
              h("a", { href: `#/documents/${v.id}` }, v.title ?? "Без названия"),
              v.period ? h("span", { class: "muted" }, ` — ${v.period}/${v.period + 1}`) : null))))
        : null,
      text.trim()
        ? h("div", { class: "panel" },
            h("h2", {}, "Извлечённый текст"),
            h("p", { class: "hint", style: "margin-bottom:12px" }, `Так документ видит поиск. ${plural(text.length, "символ", "символа", "символов")}.`),
            h("div", { class: "text-preview" }, text.slice(0, 30000)))
        : null,
    ),
  );
}
