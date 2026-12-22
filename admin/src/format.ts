// Подписи и форматирование — единый словарь интерфейса.

import { h } from "./dom.js";
import type { DocRow, Run } from "./api.js";

export const DOC_TYPES: Record<string, string> = {
  order: "Приказ",
  directive: "Распоряжение",
  regulation: "Положение, порядок",
  template: "Шаблон, форма",
  contacts: "Контакты",
  page: "Страница сайта",
  file: "Файл",
};

export function typeLabel(t: string | null): string {
  return DOC_TYPES[t ?? "file"] ?? t ?? "Файл";
}

export function date(value: string | null | undefined): string {
  if (!value) return "—";
  const d = new Date(value.length === 10 ? `${value}T00:00:00` : value);
  return d.toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit", year: "numeric" });
}

export function dateTime(value: string | null | undefined): string {
  if (!value) return "—";
  return new Date(value).toLocaleString("ru-RU", {
    day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit",
  });
}

export function ago(value: string | null | undefined): string {
  if (!value) return "никогда";
  const s = Math.round((Date.now() - new Date(value).getTime()) / 1000);
  if (s < 60) return "только что";
  if (s < 3600) return `${Math.round(s / 60)} мин назад`;
  if (s < 86400) return `${Math.round(s / 3600)} ч назад`;
  return dateTime(value);
}

export function duration(sec: number | undefined): string {
  if (sec === undefined || sec === null) return "—";
  if (sec < 60) return `${sec} с`;
  return `${Math.floor(sec / 60)} мин ${sec % 60} с`;
}

export function plural(n: number, one: string, few: string, many: string): string {
  const m10 = n % 10, m100 = n % 100;
  const word = m10 === 1 && m100 !== 11 ? one : m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14) ? few : many;
  return `${n.toLocaleString("ru-RU")} ${word}`;
}

export function numberAndDate(d: { doc_number: string | null; doc_date: string | null }): string {
  if (!d.doc_number && !d.doc_date) return "—";
  return [d.doc_number ? `№ ${d.doc_number}` : "", d.doc_date ? `от ${date(d.doc_date)}` : ""].filter(Boolean).join(" ");
}

const LEGAL = new Set(["order", "directive", "regulation"]);

/** Штамп статуса. Для страниц и файлов без юридической силы статус не показываем. */
export function stamp(d: Pick<DocRow, "status" | "excluded" | "removed_at" | "doc_type">, big = false): HTMLElement | null {
  const cls = big ? "stamp big" : "stamp";
  if (d.removed_at) return h("span", { class: `${cls} removed` }, "удалён с сайта");
  if (d.excluded) return h("span", { class: `${cls} excluded` }, "исключён");
  if (d.status === "revoked") return h("span", { class: `${cls} revoked` }, "отменён");
  if (d.status === "superseded") return h("span", { class: `${cls} superseded` }, "есть новая редакция");
  if (LEGAL.has(d.doc_type ?? "")) return h("span", { class: `${cls} active` }, "действует");
  return null;
}

export function runTag(run: Run | null): HTMLElement {
  if (!run) return h("span", { class: "tag" }, "не запускался");
  if (run.status === "running") return h("span", { class: "tag run" }, run.cancel_requested ? "останавливается" : "идёт обновление");
  if (run.status === "failed") return h("span", { class: "tag fail" }, "ошибка");
  if (run.status === "cancelled") return h("span", { class: "tag" }, "остановлено");
  return h("span", { class: "tag ok" }, "готово");
}

/** Прогресс идущего обхода одной строкой. */
export function progress(run: Run): string {
  const s = run.stats ?? {};
  const parts = [`страниц ${s.pages ?? 0}`, `файлов ${s.files ?? 0}`];
  if (s.new) parts.push(`новых ${s.new}`);
  if (s.errors || s.fetch_errors) parts.push(`ошибок ${(s.errors ?? 0) + (s.fetch_errors ?? 0)}`);
  return parts.join(", ");
}

export function statusLabel(s: string): string {
  return ({ active: "Действующие", revoked: "Отменённые", superseded: "Заменённые новой редакцией" } as Record<string, string>)[s] ?? s;
}
