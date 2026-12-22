import { api, type EvalResult, type EvalRunSummary, type Golden, type ModeMetrics } from "../api.js";
import { h, mount, spinner, toast } from "../dom.js";
import { dateTime, plural } from "../format.js";

const MODES: Record<string, string> = { fts: "Полнотекстовый", vector: "Векторный", hybrid: "Гибридный" };
const METRICS: [keyof ModeMetrics, string, string][] = [
  ["hit", "Hit@k", "доля вопросов, где правильный документ попал в первые k"],
  ["recall", "Recall@k", "доля найденных правильных документов"],
  ["mrr", "MRR", "насколько высоко первый правильный документ (1 — всегда первым)"],
  ["ms", "мс на запрос", "время поиска без генерации ответа"],
];

function metricsTable(modes: Record<string, ModeMetrics>): HTMLElement {
  const best = (m: keyof ModeMetrics) => {
    const values = Object.values(modes).map((x) => x[m]);
    return m === "ms" ? Math.min(...values) : Math.max(...values);
  };
  return h("div", { class: "table-wrap" }, h("table", {},
    h("thead", {}, h("tr", {}, h("th", {}, "Режим поиска"), METRICS.map(([, label, hint]) => h("th", { title: hint }, label)))),
    h("tbody", {}, Object.entries(modes).map(([mode, m]) => h("tr", {},
      h("td", {}, MODES[mode] ?? mode),
      METRICS.map(([key]) => h("td", { class: `num${m[key] === best(key) ? " best" : ""}` },
        key === "ms" ? String(m[key]) : m[key].toFixed(3))))))));
}

function detailsTable(r: EvalResult): HTMLElement {
  const rank = (v: number | null) => h("td", { class: `num${v === 1 ? " best" : ""}` }, v ? String(v) : "—");
  return h("div", { class: "table-wrap" }, h("table", {},
    h("thead", {}, h("tr", {}, h("th", {}, "Вопрос"), Object.keys(MODES).map((m) => h("th", {}, `Место: ${MODES[m].toLowerCase()}`)))),
    h("tbody", {}, r.details.map((d) => h("tr", {},
      h("td", { class: "doc-cell" }, d.question), Object.keys(MODES).map((m) => rank(d.ranks[m] ?? null)))))));
}

export async function qualityView(root: HTMLElement): Promise<void> {
  const [golden, runs] = await Promise.all([api<Golden[]>("/golden"), api<EvalRunSummary[]>("/eval/runs")]);
  const out = h("div", { class: "stack" });
  const k = h("select", {}, [3, 5, 10].map((v) => h("option", { value: v, selected: v === 5 }, `k = ${v}`)));

  const showResult = (r: EvalResult) => mount(out,
    h("h2", {}, `Результат на ${plural(r.questions, "вопросе", "вопросах", "вопросах")}`),
    metricsTable(r.modes),
    h("p", { class: "hint" }, "Лучшее значение в каждом столбце выделено. Наведите на заголовок, чтобы увидеть, что означает метрика."),
    detailsTable(r));

  const runBtn = h("button", {
    class: "primary", disabled: golden.length === 0,
    onclick: async () => {
      runBtn.disabled = true;
      mount(out, h("p", { class: "muted" }, spinner(), "  Прогоняю вопросы через три режима поиска…"));
      try { showResult(await api<EvalResult>(`/eval/run?k=${k.value}`, { method: "POST" })); toast("Оценка готова"); }
      catch (e) { mount(out, h("p", { class: "error" }, e instanceof Error ? e.message : String(e))); }
      finally { runBtn.disabled = false; }
    },
  }, "Запустить оценку");

  const goldenRows = golden.map((g) => h("tr", {},
    h("td", { class: "doc-cell" }, g.question, g.only_current ? null : h("span", { class: "tag", style: "margin-left:6px" }, "включая отменённые")),
    h("td", {}, h("ul", { class: "rel-list" }, g.documents.map((d) => h("li", {}, h("a", { href: `#/documents/${d.id}` }, d.title ?? `#${d.id}`))))),
    h("td", {}, h("button", {
      class: "danger",
      onclick: async () => {
        if (!confirm("Убрать вопрос из эталонного набора?")) return;
        await api(`/golden/${g.id}`, { method: "DELETE" });
        toast("Вопрос убран");
        void qualityView(root);
      },
    }, "Убрать")),
  ));

  mount(root,
    h("div", { class: "head" }, h("div", {}, h("h1", {}, "Качество поиска"),
      h("p", {}, "Эталонный набор — вопросы с заранее известными правильными документами. Отмечайте их в «Проверке поиска» кнопкой «Верный документ», затем сравнивайте режимы поиска по метрикам."))),
    h("div", { class: "stack" },
      h("div", { class: "panel" },
        h("div", { class: "row", style: "justify-content:space-between;margin-bottom:14px" },
          h("h2", {}, `Эталонный набор: ${plural(golden.length, "вопрос", "вопроса", "вопросов")}`),
          h("div", { class: "row" }, k, runBtn)),
        golden.length
          ? h("div", { class: "table-wrap" }, h("table", {},
              h("thead", {}, h("tr", {}, h("th", {}, "Вопрос"), h("th", {}, "Правильные документы"), h("th", {}, ""))),
              h("tbody", {}, goldenRows)))
          : h("p", { class: "muted" }, "Набор пуст. Откройте «Проверку поиска», задайте типичный вопрос и отметьте правильные документы. Для выводов нужно 30–50 вопросов."),
      ),
      out,
      runs.length
        ? h("div", { class: "panel" }, h("h2", {}, "История оценок"),
            h("div", { class: "table-wrap" }, h("table", {},
              h("thead", {}, h("tr", {}, h("th", {}, "Когда"), h("th", {}, "Вопросов"), h("th", {}, "k"),
                Object.values(MODES).map((m) => h("th", {}, `MRR: ${m.toLowerCase()}`)), h("th", {}, ""))),
              h("tbody", {}, runs.map((r) => h("tr", {},
                h("td", {}, dateTime(r.created_at)), h("td", { class: "num" }, r.questions), h("td", { class: "num" }, r.k),
                Object.keys(MODES).map((m) => h("td", { class: "num" }, r.modes[m]?.mrr.toFixed(3) ?? "—")),
                h("td", {}, h("button", { class: "link", onclick: async () => {
                  const row = await api<{ results: EvalResult }>(`/eval/runs/${r.id}`);
                  showResult(row.results);
                  out.scrollIntoView({ behavior: "smooth" });
                } }, "Подробнее"))))))))
        : null,
    ),
  );
}
