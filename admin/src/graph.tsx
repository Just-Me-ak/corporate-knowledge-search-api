import { useEffect, useMemo, useState } from "react";
import { createRoot } from "react-dom/client";
import { api, type DocDetail } from "./api.js";
import { date, numberAndDate, typeLabel } from "./format.js";

type Choice = Pick<DocDetail, "id" | "title" | "doc_number"> & { links: number };
type Center = Pick<DocDetail, "id" | "title" | "doc_number" | "doc_date" | "doc_type"
  | "source_id" | "source_name" | "relations" | "referenced_by" | "older_versions"
  | "superseded_by" | "superseded_by_title">;
type Edge = { id: number | null; title: string; label: string; incoming: boolean; meta?: string };
const pageSize = 4;
const graphUrl = (id: number) => "#/graph?doc=" + id;

// Предупреждение для однозначного формата заголовка. Метаданные каталога не меняем.
function conflictingTitle(d: Pick<Center, "title" | "doc_number" | "doc_date">): boolean {
  if (!d.title || d.title.split("№").length !== 2) return false;
  const match = d.title.match(/№\s*([\p{L}\d/.-]+)\s+от\s+(\d{2})\.(\d{2})\.(\d{4})(?!\d)/iu);
  if (!match) return false;
  const [, number, day, month, year] = match;
  return (d.doc_number !== null && d.doc_number.toLowerCase() !== number.toLowerCase())
    || (d.doc_date !== null && d.doc_date !== [year, month, day].join("-"));
}

function edges(d: Center): Edge[] {
  const result: Edge[] = d.relations.map(r => ({
    id: r.target_document_id,
    title: r.target_title || "№ " + r.target_number,
    meta: r.target_title ? numberAndDate({doc_number: r.target_number, doc_date: r.target_date})
      : r.target_date ? "от " + date(r.target_date) : undefined,
    label: r.relation === "revokes" ? "Отменяет" : "Изменяет",
    incoming: false,
  }));
  for (const r of d.referenced_by) {
    result.push({ id: r.id, title: r.title || "Документ #" + r.id, meta: numberAndDate(r),
      label: r.relation === "revokes" ? "Отменён документом" : "Изменён документом", incoming: true });
  }
  if (d.superseded_by !== null) {
    result.push({ id: d.superseded_by, title: d.superseded_by_title || "Документ #" + d.superseded_by,
      label: "Новая редакция", incoming: true });
  }
  for (const v of d.older_versions) {
    result.push({ id: v.id, title: v.title || "Документ #" + v.id,
      meta: date(v.doc_date), label: "Предыдущая редакция", incoming: false });
  }
  return result;
}

function MapView({ doc }: { doc: Center }) {
  const [filter, setFilter] = useState("all");
  const [page, setPage] = useState(0);
  const [selected, select] = useState<Edge | null>(null);
  const all = useMemo(() => edges(doc), [doc]);
  const links = all.filter(e => filter === "all" || (filter === "resolved") === (e.id !== null));
  const visible = links.slice(page * pageSize, (page + 1) * pageSize);
  const count = all.filter(e => e.id !== null).length;
  const conflict = conflictingTitle(doc);
  const title = doc.title || "Документ #" + doc.id;
  const focus = selected || { title, id: doc.id, label: "В центре графа" };
  function move(next: number) {
    setPage(next);
    select(null);
  }

  return <section className="kg-map" aria-label="Связи выбранного документа">
    <div className="kg-bar">
      <h2>Связи с документами · {all.length}</h2>
      <select aria-label="Фильтр связей" value={filter} onChange={e => { setFilter(e.target.value); move(0); }}>
        <option value="all">Все связи</option>
        <option value="resolved">Сопоставлено · {count}</option>
        <option value="missing">Не сопоставлено · {all.length - count}</option>
      </select>
    </div>
    <div className="kg-canvas">
      <div className="kg-source">
        <small>Источник</small>
        <strong title={doc.source_name || undefined}>{doc.source_name || "Источник #" + doc.source_id}</strong>
      </div>
      <div className="kg-line" aria-hidden="true" />
      <button className="kg-center" onClick={() => select(null)} aria-pressed={!selected}>
        <small>{typeLabel(doc.doc_type)} · #{doc.id}</small>
        <strong>{title}</strong>
        {conflict ? <span className="kg-warning">Проверьте реквизиты</span>
          : numberAndDate(doc) !== "—" && <span>{numberAndDate(doc)}</span>}
      </button>
      <svg className="kg-wires" aria-hidden="true" viewBox="0 0 100 100" preserveAspectRatio="none">
        {visible.map((edge, i) => {
          const y = (i + 0.5) * 100 / visible.length;
          return <path key={i} d={`M0 50 C50 50 50 ${y} 100 ${y}`}
            stroke={edge.id === null ? "#b07b30" : "#527797"} strokeDasharray={edge.id === null ? "5 4" : undefined}
            fill="none" vectorEffect="non-scaling-stroke" strokeWidth={1.6} />;
        })}
      </svg>
      <div className="kg-edges">
        {visible.map((edge, i) => <button key={i} onClick={() => select(edge)}
          aria-pressed={edge === selected} className={edge.id === null ? "kg-unmatched" : ""}>
          <small>{edge.incoming ? "←" : "→"} {edge.label}</small>
          <strong>{edge.title}</strong>
          <span>{edge.meta && edge.meta !== "—" ? edge.meta + " · " : ""}{edge.id === null ? "Не сопоставлено" : "#" + edge.id}</span>
        </button>)}
        {!visible.length && <p className="muted small">{all.length ? "Нет связей по этому фильтру." : "Связи с другими документами пока не найдены."}</p>}
      </div>
    </div>
    {links.length > pageSize && <div className="kg-bar">
      <button disabled={page === 0} onClick={() => move(page - 1)}>Назад</button>
      <span>{page + 1} / {Math.ceil(links.length / pageSize)}</span>
      <button disabled={(page + 1) * pageSize >= links.length} onClick={() => move(page + 1)}>Далее</button>
    </div>}
    <div className="kg-detail" aria-live="polite">
      <small>{focus.label}{selected?.meta && selected.meta !== "—" ? " · " + selected.meta : ""}</small>
      <h3>{focus.title}</h3>
      {!selected && conflict && <p className="kg-note">Реквизиты в каталоге ({numberAndDate(doc)}) расходятся с заголовком. Сверьте их с оригиналом.</p>}
      {focus.id === null ? <p>По этим реквизитам документ в базе не сопоставлен. Проверьте ссылку в тексте исходного документа.</p> :
        <div className="row">
          <a href={"#/documents/" + focus.id}>Открыть карточку</a>
          {selected && <a className="btn" href={graphUrl(focus.id)}>В центр графа</a>}
        </div>}
      {focus.id === null && <a href={"#/documents/" + doc.id}>Открыть исходный документ</a>}
    </div>
  </section>;
}

function Graph({ initial }: { initial: number | null }) {
  const [query, setQuery] = useState("");
  const [choices, setChoices] = useState<Choice[] | null>(null);
  const [id, setId] = useState(initial);
  const [doc, setDoc] = useState<Center | null>(null);
  const [listError, setListError] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    setChoices(null);
    setListError("");
    const timer = setTimeout(async () => {
      try {
        const options = await api<Choice[]>("/graph/documents?q=" + encodeURIComponent(query.trim()));
        if (!active) return;
        setChoices(options);
        setId(prev => prev ?? options[0]?.id ?? null);
      } catch (e) {
        if (active) setListError((e as Error).message);
      }
    }, query ? 250 : 0);
    return () => { active = false; clearTimeout(timer); };
  }, [query]);
  useEffect(() => {
    if (id === null) return;
    let active = true;
    api<Center>("/documents/" + id + "?compact=true").then(data => {
      if (active) setDoc(data);
    }).catch(e => { if (active) setError(e.message); });
    return () => { active = false; };
  }, [id]);

  return <div className="kg">
    <div className="head"><h1>Граф связей</h1></div>
    <div className="kg-controls">
      <label>Поиск документа
        <input type="search" maxLength={200} placeholder="Название, номер или ID" value={query}
          onChange={e => setQuery(e.target.value)} />
      </label>
      <label>Документ в центре
        <select value={choices?.some(c => c.id === id) ? String(id) : ""}
          disabled={!choices?.length} onChange={e => { location.hash = graphUrl(Number(e.target.value)); }}>
          <option disabled value="">{listError ? "Список недоступен" : !choices ? "Загрузка…" : choices.length ? "Выберите документ из результатов" : "Ничего не найдено"}</option>
          {choices?.map(c => <option key={c.id} value={c.id}>
            #{c.id} · {c.title || (c.doc_number ? "№ " + c.doc_number : "Без названия")} ({c.links})
          </option>)}
        </select>
      </label>
    </div>
    {listError && <p role="alert" className="error">{listError}</p>}
    {error && <p role="alert" className="error">{error}</p>}
    {doc && <><MapView doc={doc} />
      <p className="small muted">Связи извлечены автоматически. Пунктир означает, что ссылка найдена в тексте, но документ по ней не определён. Выберите узел для просмотра.</p></>}
    {id && !doc && !error && <p role="status">Загрузка графа…</p>}
    {!id && choices?.length === 0 && <p role="status">{query ? "Измените запрос." : "В базе ещё нет документов."}</p>}
  </div>;
}

export function graphView(view: HTMLElement, params: URLSearchParams): () => void {
  const id = Number(params.get("doc"));
  view.replaceChildren();
  const root = createRoot(view);
  root.render(<Graph initial={Number.isSafeInteger(id) && id > 0 ? id : null} />);
  return () => root.unmount();
}
