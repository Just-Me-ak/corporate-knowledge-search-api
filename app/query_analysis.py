"""Анализ запроса перед поиском.

1. Переформулировка с учётом диалога: «а для магистратуры?» → «стоимость обучения в магистратуре».
2. Извлечение намерений: тип документа («приказ», «шаблон»), нужна ли только действующая
   редакция, период («за 2025 год»).

Тип документа применяется как мягкое предпочтение (boost), а не как фильтр: если
классификатор документа ошибся, нужный документ всё равно останется в выдаче.

Два слоя: правила (детерминированы, мгновенны) и LLM (понимает контекст диалога).
В режиме auto модель вызывается только для вопросов, которые без истории непонятны
(«а для магистратуры?», «где его взять?») — это экономит один вызов модели на запрос."""

import json
import logging
import re
from dataclasses import asdict, dataclass, field
from datetime import date

from app.config import get_settings
from app.models import get_chat

log = logging.getLogger(__name__)

DOC_TYPES = {"order", "directive", "regulation", "template", "contacts"}

TYPE_RULES: list[tuple[str, str]] = [
    ("order", r"\bприказ"),
    ("directive", r"\bраспоряжени"),
    ("regulation", r"\bположени[еяюи]|\bрегламент|\bинструкци|\bпорядо?к|\bправил"),
    ("template", r"\bшаблон|\bобраз(ец|цы|ца)|\bбланк|\bформ[ауы]\b"),
    ("contacts", r"\bконтакт|\bтелефон|\bпочт[ауы]\b|\be-?mail|\bкабинет\b|\bкто отвечает|\bк кому обращ"),
]
ARCHIVE_RE = re.compile(r"\bстар(ый|ые|ых|ая)|\bпрошл|\bархив|\bотмен[её]нн|\bутративш|\bпредыдущ", re.I)
YEAR_RE = re.compile(r"\b(?:за|в|с)\s+(20\d{2})\s*(?:год|г\.?)?", re.I)
# признаки вопроса, который опирается на предыдущие реплики
ELLIPTIC_RE = re.compile(
    r"^\s*(а|и|ещё|еще|тогда|то есть|а если|а что|а как|а где|а кто)\b"
    r"|\b(он|она|оно|они|его|её|ее|их|ему|ней|нему|этот|эта|это|эти|этого|этой|этих|такой|там|туда|тот|та|те)\b",
    re.I,
)

PROMPT = """Ты разбираешь вопрос пользователя к базе знаний организации. Сегодня {today}.
Верни строго JSON:
{{"query": "...", "doc_types": [], "only_current": true, "date_from": null}}

- query: самодостаточный поисковый запрос. Если вопрос опирается на ИСТОРИЮ диалога
  («а для магистратуры?», «а где его взять?»), подставь недостающее из истории.
  Сохрани ключевые слова, номера и аббревиатуры (ВКР, ГИА, ДПО). Не отвечай на вопрос.
- doc_types: только если пользователь явно ищет документ определённого вида:
  order — приказ, directive — распоряжение, regulation — положение/порядок/регламент/правила,
  template — шаблон/образец/бланк/форма, contacts — контакты/телефон/кто отвечает. Иначе [].
- only_current: false, только если спрашивают про старые, прошлые, архивные или отменённые документы.
- date_from: "ГГГГ-ММ-ДД", только если в вопросе явно указан период. Иначе null."""


@dataclass
class QueryAnalysis:
    query: str
    doc_types: list[str] = field(default_factory=list)
    only_current: bool = True
    date_from: date | None = None
    source: str = "rules"  # rules | llm | none

    def as_dict(self) -> dict:
        d = asdict(self)
        d["date_from"] = self.date_from.isoformat() if self.date_from else None
        return d


def analyze_rules(question: str) -> QueryAnalysis:
    types = [t for t, rx in TYPE_RULES if re.search(rx, question, re.I)]
    year = YEAR_RE.search(question)
    return QueryAnalysis(
        query=question.strip(),
        doc_types=types,
        only_current=not ARCHIVE_RE.search(question),
        date_from=date(int(year.group(1)), 1, 1) if year else None,
    )


def _parse_llm(raw: str, fallback: QueryAnalysis) -> QueryAnalysis | None:
    m = re.search(r"\{.*\}", raw or "", re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    query = str(data.get("query") or "").strip()
    if len(query) < 2:
        return None
    types = [t for t in (data.get("doc_types") or []) if t in DOC_TYPES]
    date_from = None
    if data.get("date_from"):
        try:
            date_from = date.fromisoformat(str(data["date_from"])[:10])
        except ValueError:
            date_from = fallback.date_from
    return QueryAnalysis(
        query=query,
        # правила надёжнее ловят явные слова «приказ», «шаблон» — объединяем
        doc_types=sorted(set(types) | set(fallback.doc_types)),
        only_current=bool(data.get("only_current", True)) and fallback.only_current,
        date_from=date_from,
        source="llm",
    )


def _format_history(history: list[dict] | None) -> str:
    if not history:
        return "(пусто)"
    lines = []
    for msg in history[-6:]:
        who = "Пользователь" if msg.get("role") == "user" else "Ассистент"
        lines.append(f"{who}: {str(msg.get('content', ''))[:500]}")
    return "\n".join(lines)


def needs_llm(question: str, history: list[dict] | None) -> bool:
    """Модель нужна, если есть история и вопрос без неё непонятен."""
    if not history:
        return False
    return bool(ELLIPTIC_RE.search(question)) or len(re.findall(r"\w+", question)) <= 4


async def analyze_query(question: str, history: list[dict] | None = None) -> QueryAnalysis:
    rules = analyze_rules(question)
    settings = get_settings()
    mode = settings.query_analysis
    if not settings.rag_enabled or mode == "off" or (mode == "auto" and not needs_llm(question, history)):
        return rules
    try:
        raw = await get_chat().complete(
            [
                {"role": "system", "content": PROMPT.format(today=date.today().isoformat())},
                {"role": "user", "content": f"ИСТОРИЯ:\n{_format_history(history)}\n\nВОПРОС: {question}"},
            ],
            json_mode=True,
        )
        parsed = _parse_llm(raw, rules)
    except Exception:
        log.exception("query analysis failed, falling back to rules")
        parsed = None
    return parsed or rules
