"""Извлечение метаданных из распорядительных документов: тип, номер, дата,
а также ссылки на отменяемые/изменяемые документы.

Эвристики на регулярных выражениях — осознанный выбор для MVP: быстро,
прозрачно, тестируемо. Их точность — отдельная метрика в оценке системы;
при необходимости слабые места закрываются LLM-извлечением."""

import re
from dataclasses import dataclass, field
from datetime import date

HEADER_CHARS = 1500

MONTHS = {
    "январ": 1, "феврал": 2, "март": 3, "апрел": 4, "ма": 5, "июн": 6,
    "июл": 7, "август": 8, "сентябр": 9, "октябр": 10, "ноябр": 11, "декабр": 12,
}
MONTH_RE = r"(январ[яь]|феврал[яь]|марта?|апрел[яь]|ма[яй]|июн[яь]|июл[яь]|августа?|сентябр[яь]|октябр[яь]|ноябр[яь]|декабр[яь])"
DATE_NUM = r"(\d{1,2})\.(\d{1,2})\.(\d{4})"
DATE_TXT = rf"«?(\d{{1,2}})»?\s+{MONTH_RE}\s+(\d{{4}})"
DATE_ANY = rf"(?:{DATE_NUM}|{DATE_TXT})"
NUMBER = r"№\s*([0-9A-Za-zА-Яа-яЁё][0-9A-Za-zА-Яа-яЁё/\-.]*)"

TYPE_RULES: list[tuple[str, str]] = [
    ("order", r"\bприказ"),
    ("directive", r"\bраспоряжени"),
    ("regulation", r"\bположени[еяю]\b|\bрегламент|\bинструкци|\bпорядок\b|\bправила\b"),
    ("template", r"\bшаблон|\bобраз(ец|цы)\b|\bформа\b|\bбланк"),
    ("contacts", r"\bконтакт|\bсотрудники\b|\bтелефонн"),
]

REVOKE_RE = re.compile(r"(признать\s+)?утратившим[и]?\s+силу", re.I)
AMEND_RE = re.compile(r"внести\s+(следующие\s+)?изменени[яе]", re.I)


@dataclass
class DocMeta:
    doc_type: str
    doc_number: str | None = None
    doc_date: date | None = None
    relations: list[tuple[str, str, date | None]] = field(default_factory=list)  # (relation, number, date)


def _month(word: str) -> int:
    word = word.lower()
    for stem, num in sorted(MONTHS.items(), key=lambda kv: -len(kv[0])):
        if word.startswith(stem):
            return num
    raise ValueError(word)


def _to_date(groups: tuple) -> date | None:
    """groups: 6 групп DATE_ANY — (d, m, y) числовой формы, затем (d, month, y) текстовой."""
    try:
        if groups[0]:
            return date(int(groups[2]), int(groups[1]), int(groups[0]))
        if groups[3]:
            return date(int(groups[5]), _month(groups[4]), int(groups[3]))
    except ValueError:
        return None
    return None


def parse_date(text: str) -> date | None:
    m = re.search(DATE_ANY, text, re.I)
    return _to_date(m.groups()) if m else None


def normalize_number(num: str) -> str:
    return num.strip().rstrip(".,;-").lower()


def detect_type(title: str, header: str, url: str, is_page: bool = False) -> str:
    # у веб-страницы начало текста — это часто меню и ссылки на приказы,
    # поэтому страницу классифицируем только по заголовку
    for source in ((title,) if is_page else (title, header[:300])):
        for doc_type, pattern in TYPE_RULES:
            if re.search(pattern, source, re.I):
                return doc_type
    return "page" if url.startswith("http") and not re.search(r"\.(pdf|docx|txt)(\?|$)", url, re.I) else "file"


def _find_relations(text: str) -> list[tuple[str, str, date | None]]:
    """Ищет номера документов в окне после «утратившим силу» / «внести изменения»."""
    found: list[tuple[str, str, date | None]] = []
    for relation, rx in (("revokes", REVOKE_RE), ("amends", AMEND_RE)):
        for m in rx.finditer(text):
            # «Признать утратившим силу приказ от 01.02.2024 № 15» — номер может стоять
            # как после, так и перед фразой, поэтому смотрим окно в обе стороны
            window = text[max(0, m.start() - 200): m.end() + 300]
            for nm in re.finditer(NUMBER, window):
                around = window[max(0, nm.start() - 40): nm.end() + 40]
                found.append((relation, normalize_number(nm.group(1)), parse_date(around)))
    # убираем дубликаты, сохраняя порядок
    return list(dict.fromkeys(found))


def extract_metadata(title: str, text: str, url: str, is_page: bool = False) -> DocMeta:
    header = text[:HEADER_CHARS]
    doc_type = detect_type(title, header, url, is_page)
    meta = DocMeta(doc_type=doc_type)
    if doc_type in ("order", "directive", "regulation"):
        num = re.search(NUMBER, header)
        if num:
            meta.doc_number = normalize_number(num.group(1))
            # дата обычно рядом с номером: «от 12.03.2026 № 512» или «№ 512 от 12.03.2026»
            around = header[max(0, num.start() - 60): num.end() + 60]
            meta.doc_date = parse_date(around)
        if meta.doc_date is None:
            meta.doc_date = parse_date(header)
        meta.relations = [r for r in _find_relations(text) if r[1] != meta.doc_number]
    return meta


# --- редакции периодических документов ----------------------------------------------

ACADEMIC_YEAR_RE = re.compile(r"\b(20\d{2})\s*[/–—-]\s*(20\d{2}|\d{2})\b")
CALENDAR_YEAR_RE = re.compile(r"\bна\s+(20\d{2})\s*(?:г\b|г\.|год)", re.I)
TITLE_STOP = {
    "об", "утверждении", "утверждение", "приказ", "приказа", "по", "на", "для", "от", "год", "года",
    "учебный", "учебном", "учебного", "основной", "деятельности", "г",
}


def extract_period(title: str) -> int | None:
    """Период, к которому относится документ: начальный год учебного года («2025/2026» → 2025)
    или календарный год («на 2026 год»). Берётся только из названия — это консервативно:
    годы в тексте часто относятся к упомянутым, а не к самому документу."""
    m = ACADEMIC_YEAR_RE.search(title)
    if m:
        start = int(m.group(1))
        end = m.group(2)
        end_year = int(end) if len(end) == 4 else 2000 + int(end)
        if end_year == start + 1:
            return start
    m = CALENDAR_YEAR_RE.search(title)
    return int(m.group(1)) if m else None


def title_signature(title: str) -> frozenset[str]:
    """Набор основ значимых слов названия без годов, номеров и служебных слов.
    Основа — первые 6 букв: «прейскурантов» и «прейскурант» совпадают."""
    t = title.lower().replace("ё", "е")
    t = re.sub(r"\(.*?приказ.*?\)", " ", t)
    t = re.sub(r"№\s*\S+", " ", t)
    words = re.findall(r"[а-яa-z]{3,}", t)
    return frozenset(w[:6] for w in words if w not in TITLE_STOP)


def same_series(a: frozenset[str], b: frozenset[str]) -> bool:
    """Названия одной серии отличаются лишь годами и номером. У длинных названий общий
    «хвост» доминирует в мерах сходства вроде Жаккара, поэтому считаем именно
    различающиеся слова: их должно быть не больше двух (или 10 % для очень длинных)."""
    if len(a & b) < 4:
        return False
    return len(a ^ b) <= max(2, len(a | b) // 10)


def series_similarity(a: frozenset[str], b: frozenset[str]) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0
