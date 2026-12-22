import { api, type Stats } from "../api.js";
import { h, mount } from "../dom.js";
import { ago, plural, progress, runTag, typeLabel } from "../format.js";

export async function dashboardView(root: HTMLElement): Promise<void> {
  const st = await api<Stats>("/stats");

  const head = h("div", { class: "head" },
    h("div", {}, h("h1", {}, "Обзор"), h("p", {}, "Состояние базы знаний, её обновлений и того, как ей пользуются.")),
  );

  if (st.documents === 0 && !st.last_run) {
    mount(root, head, h("div", { class: "panel empty" },
      h("p", {}, "База пока пустая. Добавьте раздел сайта или загрузите файлы, затем запустите обновление."),
      h("p", { style: "margin-top:14px" }, h("a", { class: "btn", href: "#/sources" }, "Перейти к источникам")),
    ));
    return;
  }

  const fig = (value: number, label: string, cls = "") =>
    h("div", { class: `figure ${cls}` }, h("b", {}, value.toLocaleString("ru-RU")), h("span", {}, label));

  const q = st.queries_7d;
  const answeredPct = q.total ? Math.round((q.answered / q.total) * 100) : 0;
  const figures = h("div", { class: "figures" },
    fig(st.documents, "документов в поиске"),
    fig(st.relations, "связей между документами"),
    fig(st.revoked + st.superseded, "отменено или заменено"),
    fig(q.total, "вопросов за 7 дней"),
    h("div", { class: "figure" }, h("b", {}, q.total ? `${answeredPct} %` : "—"), h("span", {}, "получили подтверждённый ответ")),
    h("div", { class: "figure" }, h("b", {}, q.total ? `${(q.avg_latency_ms / 1000).toFixed(1)} с` : "—"), h("span", {}, "среднее время ответа")),
  );

  const attention: HTMLElement[] = [];
  const item = (n: number, forms: [string, string, string], rest: string, href: string) => {
    if (n > 0) attention.push(h("li", {}, h("a", { href }, h("b", { class: "num" }, plural(n, ...forms)), ` ${rest}`)));
  };
  item(st.recent_errors, ["адрес", "адреса", "адресов"], "не удалось скачать или обработать при последних обновлениях", "#/runs");
  item(q.total - q.answered, ["вопрос", "вопроса", "вопросов"], "за неделю без подтверждённого ответа — возможно, не хватает документов", "#/queries?filter=unanswered");
  item(q.disliked, ["ответ", "ответа", "ответов"], "пользователи оценили как неудачные", "#/queries?filter=disliked");
  item(st.needs_ocr, ["скан", "скана", "сканов"], "без текста — в поиске находятся только по названию", "#/documents?state=needs_ocr");
  item(st.no_number, ["приказ", "приказа", "приказов"], "и распоряжений без распознанного номера", "#/documents?state=no_number");

  const attentionPanel = h("div", { class: "panel attention" },
    h("h2", {}, "Требует внимания"),
    attention.length ? h("ul", {}, attention) : h("p", { class: "muted" }, "Всё в порядке: ошибок нет, на вопросы есть ответы."),
  );

  const types = Object.entries(st.by_type).sort((a, b) => b[1] - a[1]);
  const max = Math.max(1, ...types.map(([, n]) => n));
  const bars = h("div", { class: "panel" },
    h("h2", {}, "Состав базы"),
    h("div", { class: "bars" }, types.map(([t, n]) =>
      h("a", { class: "bar", href: `#/documents?type=${encodeURIComponent(t)}` },
        h("span", {}, typeLabel(t)),
        h("i", { style: `width:${(n / max) * 100}%` }),
        h("em", {}, n.toLocaleString("ru-RU")),
      ),
    )),
    h("p", { class: "hint", style: "margin-top:14px" },
      `${plural(st.chunks, "фрагмент", "фрагмента", "фрагментов")} в индексе, ${plural(st.ocr_used, "документ распознан", "документа распознаны", "документов распознаны")} через OCR.`),
  );

  const run = st.last_run;
  const runPanel = h("div", { class: "panel" },
    h("h2", {}, "Последнее обновление"),
    run
      ? h("div", { class: "stack", style: "gap:10px" },
          h("div", { class: "row" }, runTag(run), h("span", {}, run.source_name ?? ""), h("span", { class: "muted small" }, ago(run.started_at))),
          h("p", { class: "small muted" }, run.status === "running" ? progress(run)
            : `Новых: ${run.stats.new ?? 0}, изменилось: ${run.stats.updated ?? 0}, без изменений: ${(run.stats.unchanged ?? 0) + (run.stats.not_modified ?? 0)}.`),
          run.error ? h("p", { class: "error" }, run.error) : null,
          h("div", { class: "row" }, h("a", { class: "btn", href: "#/runs" }, "История обновлений")),
        )
      : h("p", { class: "muted" }, "Обновлений ещё не было."),
  );

  mount(root, head, h("div", { class: "stack" }, figures, attentionPanel, h("div", { class: "two" }, bars, runPanel)));
}
