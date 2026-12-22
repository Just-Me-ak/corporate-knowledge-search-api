import { api, type AskResponse, type QueryAnalysis, type SearchResult } from "../api.js";
import { h, mount, spinner, toast } from "../dom.js";
import { date, numberAndDate, plural, stamp, typeLabel } from "../format.js";

function analysisLine(qa: QueryAnalysis | null, ms: number, extra?: string): HTMLElement {
  return h("div", { class: "analysis" },
    qa ? [
      h("span", {}, "Запрос понят как:"), h("b", { style: "color:var(--text);font-weight:500" }, `«${qa.query}»`),
      qa.doc_types.map((t) => h("span", { class: "tag" }, typeLabel(t))),
      h("span", { class: "tag" }, qa.only_current ? "только действующие" : "включая отменённые"),
      qa.date_from ? h("span", { class: "tag" }, `с ${date(qa.date_from)}`) : null,
      h("span", {}, qa.source === "llm" ? "(разбор моделью)" : qa.source === "rules" ? "(разбор правилами)" : ""),
    ] : null,
    h("span", { style: "margin-left:auto" }, [extra, `${(ms / 1000).toFixed(1)} с`].filter(Boolean).join(" · ")),
  );
}

/** Кнопка «Верный документ»: добавляет пару «вопрос — документ» в эталонный набор. */
function goldenButton(question: string, docId: number, marked: Set<number>, onlyCurrent: boolean): HTMLElement {
  const btn = h("button", { class: "mark", type: "button" });
  const sync = () => {
    const on = marked.has(docId);
    btn.textContent = on ? "★ Верный документ" : "☆ Верный документ";
    btn.classList.toggle("on", on);
    btn.setAttribute("aria-pressed", String(on));
  };
  btn.addEventListener("click", async (e) => {
    e.preventDefault();
    try {
      const r = await api<{ document_ids: number[] }>("/golden/toggle", {
        json: { question, document_id: docId, only_current: onlyCurrent },
      });
      marked.clear();
      r.document_ids.forEach((i) => marked.add(i));
      sync();
      toast(marked.has(docId) ? "Добавлено в эталонный набор" : "Убрано из эталонного набора");
    } catch (ex) {
      toast(ex instanceof Error ? ex.message : String(ex), "err");
    }
  });
  sync();
  return btn;
}

function renderAsk(question: string, data: AskResponse, ms: number, marked: Set<number>, onlyCurrent: boolean): HTMLElement {
  const byN = new Map(data.sources.map((s) => [s.n, s]));
  const claims = data.claims.map((c) => {
    const src = byN.get(c.source);
    return h("div", { class: "claim" },
      h("p", {}, c.text, " ", src ? h("a", { href: `#/documents/${src.document_id}` }, `[${c.source}]`) : `[${c.source}]`),
      h("blockquote", {}, `«${c.quote}»`),
    );
  });
  const rejected = data.verification.rejected.map((t) => h("div", { class: "claim rejected" }, h("p", {}, t)));
  const ctx = data.context?.documents ? `в контексте ${plural(data.context.documents, "документ", "документа", "документов")}` : "";

  return h("div", { class: "stack" },
    analysisLine(data.query_analysis, ms, ctx),
    data.error ? h("div", { class: "panel" }, h("p", { class: "error" }, `Модель не ответила: ${data.error}`)) : null,
    h("div", { class: "panel" },
      h("h2", {}, "Ответ"),
      claims.length ? h("div", { class: "answer" }, claims) : h("p", { class: "answer", style: "white-space:pre-wrap" }, data.answer),
      h("p", { class: "hint", style: "margin-top:6px" },
        `Проверку цитатами прошли ${data.verification.verified} из ${data.verification.total} утверждений.`),
    ),
    rejected.length
      ? h("div", { class: "panel" }, h("h2", {}, "Отброшено проверкой"),
          h("p", { class: "hint", style: "margin-bottom:12px" }, "Модель предложила эти утверждения, но приложенной цитаты нет в источнике."),
          rejected)
      : null,
    data.sources.length
      ? h("div", { class: "panel" }, h("h2", {}, "Источники"),
          h("ul", { class: "rel-list" }, data.sources.map((s) =>
            h("li", { class: "row", style: "justify-content:space-between;flex-wrap:nowrap" },
              h("span", {}, h("span", { class: "muted num" }, `[${s.n}] `), h("a", { href: `#/documents/${s.document_id}` }, s.title ?? "Без названия"),
                h("span", { class: "muted small" }, numberAndDate(s) === "—" ? "" : ` ${numberAndDate(s)}`)),
              goldenButton(question, s.document_id, marked, onlyCurrent)))))
      : null,
  );
}

function renderSearch(question: string, results: SearchResult[], qa: QueryAnalysis | null, ms: number,
                      marked: Set<number>, onlyCurrent: boolean): HTMLElement {
  return h("div", { class: "stack" },
    analysisLine(qa, ms),
    h("div", { class: "panel" },
      results.length
        ? results.map((r, i) => h("div", { class: "result" },
            h("div", { class: "row", style: "justify-content:space-between;align-items:flex-start;flex-wrap:nowrap" },
              h("div", {},
                h("a", { class: "doc-title", href: `#/documents/${r.document_id}` }, `${i + 1}. ${r.title ?? "Без названия"}`),
                h("div", { class: "small muted" }, `${typeLabel(r.doc_type)} ${numberAndDate(r) === "—" ? "" : numberAndDate(r)}`)),
              h("div", { class: "row", style: "gap:4px;flex-wrap:nowrap" },
                stamp({ status: r.status, excluded: false, removed_at: null, doc_type: r.doc_type }),
                h("span", { class: "score" }, r.score.toFixed(4)))),
            h("p", { class: "snippet" }, (r.chunks[0] ?? "").slice(0, 360) + ((r.chunks[0] ?? "").length > 360 ? "…" : "")),
            h("div", { style: "margin-top:8px" }, goldenButton(question, r.document_id, marked, onlyCurrent)),
          ))
        : h("p", { class: "empty" }, "Ничего не найдено."),
    ),
  );
}

export async function playgroundView(root: HTMLElement, params: URLSearchParams): Promise<void> {
  const input = h("input", { type: "text", value: params.get("q") ?? "", placeholder: "Например: сколько стоит обучение в бакалавриате" });
  const { rag_enabled: ragEnabled } = await api<{ rag_enabled: boolean }>("/capabilities");
  const kind = h("select", { disabled: !ragEnabled },
    ragEnabled && h("option", { value: "ask" }, "Ответ с проверкой цитат"),
    h("option", { value: "search" }, "Только поиск документов"));
  const mode = h("select", {},
    h("option", { value: "hybrid" }, "Гибридный поиск"),
    h("option", { value: "vector" }, "Только векторный"),
    h("option", { value: "fts" }, "Только полнотекстовый"));
  const analyze = h("input", { type: "checkbox", checked: true });
  const current = h("input", { type: "checkbox", checked: true });
  const out = h("div");
  const button = h("button", { class: "primary", type: "submit" }, "Спросить");

  const sync = () => { mode.disabled = kind.value === "ask"; button.textContent = kind.value === "ask" ? "Спросить" : "Найти"; };
  kind.addEventListener("change", sync);

  const run = async () => {
    const text = input.value.trim();
    if (text.length < 2) { input.focus(); return; }
    button.disabled = true;
    mount(out, h("p", { class: "muted" }, spinner(), kind.value === "ask" ? "  Ищу документы и готовлю ответ…" : "  Ищу…"));
    const t0 = performance.now();
    try {
      const lookup = api<{ document_ids: number[] }>(`/golden/lookup?question=${encodeURIComponent(text)}`);
      if (kind.value === "ask") {
        const data = await api<AskResponse>("/ask", {
          json: { question: text, analyze: analyze.checked, only_current: current.checked, channel: "admin" },
        });
        mount(out, renderAsk(text, data, performance.now() - t0, new Set((await lookup).document_ids), current.checked));
      } else {
        const data = await api<{ results: SearchResult[]; query_analysis: QueryAnalysis | null }>("/search", {
          json: { query: text, mode: mode.value, analyze: analyze.checked, only_current: current.checked, limit: 10 },
        });
        mount(out, renderSearch(text, data.results, data.query_analysis, performance.now() - t0,
          new Set((await lookup).document_ids), current.checked));
      }
    } catch (ex) {
      mount(out, h("div", { class: "panel" }, h("p", { class: "error" }, ex instanceof Error ? ex.message : String(ex))));
    } finally {
      button.disabled = false;
    }
  };

  const form = h("form", { class: "panel", onsubmit: (e: Event) => { e.preventDefault(); void run(); } },
    h("div", { class: "ask-box" }, input, button),
    h("div", { class: "options" },
      kind, mode,
      !ragEnabled && h("span", { class: "muted" }, "Генерация ответов отключена"),
      h("label", { class: "check" }, analyze, "Понимать запрос"),
      h("label", { class: "check" }, current, "Только действующие"),
    ),
  );
  sync();

  mount(root,
    h("div", { class: "head" }, h("div", {}, h("h1", {}, "Проверка поиска"),
      h("p", {}, "Задайте вопрос так, как его задаст сотрудник. Видно, как система поняла запрос, что нашла и что подтвердилось цитатами. Отмечайте правильные документы — так собирается эталонный набор для оценки качества."))),
    h("div", { class: "stack" }, form, out),
  );
  input.focus();
  if (params.get("q")) void run();
}
