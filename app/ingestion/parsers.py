"""Извлечение текста из HTML, PDF, DOCX и TXT.

PDF без текстового слоя (сканы, фотографии страниц) и PDF с нечитаемым текстом
(«сломанные» шрифты) распознаются через ocrmypdf + tesseract с автоповоротом
и выравниванием страниц. Качество результата проверяется: мусор в индекс не попадает,
документ остаётся с флагом needs_ocr и виден в админке."""

import io
import logging
import re
from dataclasses import dataclass

import trafilatura
from bs4 import BeautifulSoup

log = logging.getLogger(__name__)

MIN_CHARS_PER_PAGE = 40
MIN_QUALITY = 0.6

_WORD = re.compile(r"\w+")
_GOOD_WORD = re.compile(r"[А-ЯЁ]?[а-яё]{2,}|[А-ЯЁ]{3,}|[A-Z]?[a-z]{2,}")
_VOWELS = set("аеёиоуыэюяaeiouy")


def text_quality(text: str) -> float:
    """Доля «правдоподобных» слов: из букв одного алфавита, с нормальной долей гласных.
    Перевёрнутая страница или сломанная кодировка дают 0.2–0.3, обычный текст — 0.8–1.0."""
    tokens = [t for t in _WORD.findall(text) if len(t) >= 3 and not t.isdigit()]
    if not tokens:
        return 0.0
    good = 0
    for t in tokens:
        if _GOOD_WORD.fullmatch(t):
            share = sum(c.lower() in _VOWELS for c in t) / len(t)
            if 0.2 <= share <= 0.65:
                good += 1
    return good / len(tokens)


@dataclass
class Parsed:
    title: str
    text: str
    mime: str
    needs_ocr: bool = False
    ocr_used: bool = False
    ocr_error: str | None = None
    quality: float | None = None


@dataclass
class OcrOptions:
    enabled: bool = False
    max_pages: int = 40
    languages: str = "rus+eng"


def detect_kind(url: str, content_type: str, content: bytes) -> str | None:
    path = url.lower().split("?")[0]
    if content[:5] == b"%PDF-" or content_type == "application/pdf" or path.endswith(".pdf"):
        return "pdf"
    if "wordprocessingml" in content_type or path.endswith(".docx"):
        return "docx"
    if content_type == "application/msword" or path.endswith(".doc"):
        return "doc"
    if content_type.startswith("text/plain") or path.endswith(".txt"):
        return "txt"
    head = content.lstrip()[:200].lower()
    if "html" in content_type or head.startswith((b"<!doctype html", b"<html")):
        return "html"
    return None


def clean_text(text: str) -> str:
    text = text.replace("\xa0", " ").replace("\r", "")
    text = re.sub(r"-\n(?=[а-яёa-z])", "", text)  # переносы слов в PDF
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _first_line(text: str) -> str:
    for line in text.splitlines():
        line = line.strip()
        if len(line) > 3:
            return line[:200]
    return ""


def _html(content: bytes) -> Parsed:
    soup = BeautifulSoup(content, "lxml")
    h1 = soup.find("h1")
    title = (h1.get_text(" ", strip=True) if h1 else "") or (soup.title.get_text(strip=True) if soup.title else "")
    text = trafilatura.extract(content, include_tables=True, include_links=False, favor_precision=True) or ""
    return Parsed(title=title, text=clean_text(text), mime="text/html")


def ocr_pdf(content: bytes, languages: str, timeout: int = 900) -> str:
    """Распознаёт PDF через ocrmypdf; текст пишется в sidecar-файл.
    --force-ocr: распознаём все страницы (вызывается, только если своего текста нет или он нечитаем);
    --rotate-pages: поворот по ориентации текста (фотографии часто сняты боком или вверх ногами);
    --deskew: выравнивание перекоса."""
    import shutil
    import subprocess
    import tempfile
    from pathlib import Path

    if not shutil.which("ocrmypdf"):
        raise RuntimeError("ocrmypdf не установлен")
    with tempfile.TemporaryDirectory() as tmp:
        src, dst, txt = Path(tmp) / "in.pdf", Path(tmp) / "out.pdf", Path(tmp) / "out.txt"
        src.write_bytes(content)
        proc = subprocess.run(
            ["ocrmypdf", "-l", languages, "--force-ocr", "--rotate-pages", "--rotate-pages-threshold", "5",
             "--deskew", "--optimize", "0", "--sidecar", str(txt), str(src), str(dst)],
            capture_output=True, timeout=timeout,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"ocrmypdf exit {proc.returncode}: {proc.stderr.decode(errors='ignore')[-300:]}")
        return txt.read_text(encoding="utf-8", errors="ignore") if txt.exists() else ""


def parse_rotation(osd: str) -> int:
    """Из вывода `tesseract --psm 0` берёт угол, на который надо повернуть страницу (по часовой)."""
    rot = re.search(r"Rotate:\s*(\d+)", osd)
    conf = re.search(r"Orientation confidence:\s*([\d.]+)", osd)
    if not rot or (conf and float(conf.group(1)) < 1.5):
        return 0
    return int(rot.group(1)) % 360


def ocr_pdf_fallback(content: bytes, languages: str, timeout_per_page: int = 180) -> str:
    """Запасной путь, если ocrmypdf не справился (например, Ghostscript не смог растеризовать файл):
    страницы рендерятся PDFium, ориентация определяется tesseract OSD, затем распознаётся каждая страница."""
    import subprocess
    import tempfile
    from pathlib import Path

    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(content)
    texts: list[str] = []
    try:
        with tempfile.TemporaryDirectory() as tmp:
            for i in range(len(pdf)):
                img = pdf[i].render(scale=300 / 72).to_pil().convert("L")
                png = Path(tmp) / f"p{i}.png"
                img.save(png)
                osd = subprocess.run(["tesseract", str(png), "-", "--psm", "0"],
                                     capture_output=True, timeout=timeout_per_page)
                angle = parse_rotation(osd.stdout.decode(errors="ignore"))
                if angle:
                    img.rotate(-angle, expand=True).save(png)  # PIL вращает против часовой
                proc = subprocess.run(["tesseract", str(png), "-", "-l", languages, "--psm", "1"],
                                      capture_output=True, timeout=timeout_per_page)
                if proc.returncode != 0:
                    raise RuntimeError(f"tesseract: {proc.stderr.decode(errors='ignore')[-300:]}")
                texts.append(proc.stdout.decode("utf-8", errors="ignore"))
    finally:
        pdf.close()
    return "\n\n".join(texts)


def _pdf(content: bytes, ocr: OcrOptions | None = None) -> Parsed:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(content))
    pages = [(p.extract_text() or "") for p in reader.pages]
    text = clean_text("\n\n".join(pages))
    quality = text_quality(text)
    too_short = len(text) < MIN_CHARS_PER_PAGE * max(len(pages), 1)
    needs_ocr = too_short or quality < MIN_QUALITY
    meta_title = (reader.metadata.title if reader.metadata else None) or ""
    # заголовки вида "Microsoft Word - prikaz.docx" бесполезны
    if meta_title.lower().startswith("microsoft") or meta_title.lower().endswith((".doc", ".docx")):
        meta_title = ""
    parsed = Parsed(title=meta_title, text=text, mime="application/pdf", needs_ocr=needs_ocr, quality=quality)

    if needs_ocr and ocr and ocr.enabled:
        if len(pages) > ocr.max_pages:
            parsed.ocr_error = f"{len(pages)} стр. — больше лимита OCR_MAX_PAGES={ocr.max_pages}"
        else:
            ocr_text, errors = None, []
            for engine in (ocr_pdf, ocr_pdf_fallback):
                try:
                    ocr_text = clean_text(engine(content, ocr.languages))
                    if text_quality(ocr_text) >= MIN_QUALITY:
                        break
                except Exception as e:
                    msg = str(e).strip().splitlines()[-1] if str(e).strip() else type(e).__name__
                    errors.append(f"{engine.__name__}: {msg[:200]}")
                    log.warning("OCR engine %s failed: %s", engine.__name__, e)
            if ocr_text is None:
                parsed.ocr_error = "; ".join(errors)
            else:
                ocr_quality = text_quality(ocr_text)
                if ocr_quality >= MIN_QUALITY and len(ocr_text) >= MIN_CHARS_PER_PAGE:
                    parsed.text, parsed.quality, parsed.ocr_used = ocr_text, ocr_quality, True
                    parsed.needs_ocr = False
                else:
                    parsed.ocr_error = f"распознанный текст нечитаем (качество {ocr_quality:.2f})"

    if parsed.needs_ocr and quality < MIN_QUALITY:
        parsed.text = ""  # мусор не индексируем: документ найдётся по названию
    return parsed


def _docx(content: bytes) -> Parsed:
    import docx

    d = docx.Document(io.BytesIO(content))
    parts = [p.text for p in d.paragraphs if p.text.strip()]
    for table in d.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells]
            if any(cells):
                parts.append(" | ".join(cells))
    mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    return Parsed(title=d.core_properties.title or "", text=clean_text("\n\n".join(parts)), mime=mime)


def _doc(content: bytes) -> Parsed:
    """Старый бинарный Word (.doc) — через утилиту catdoc (ставится в Dockerfile)."""
    import shutil
    import subprocess
    import tempfile

    if not shutil.which("catdoc"):
        raise RuntimeError("для .doc нужна утилита catdoc")
    with tempfile.NamedTemporaryFile(suffix=".doc") as f:
        f.write(content)
        f.flush()
        out = subprocess.run(["catdoc", "-w", "-d", "utf-8", f.name], capture_output=True, timeout=60)
    return Parsed(title="", text=clean_text(out.stdout.decode("utf-8", "ignore")), mime="application/msword")


def _txt(content: bytes) -> Parsed:
    for enc in ("utf-8", "cp1251"):
        try:
            return Parsed(title="", text=clean_text(content.decode(enc)), mime="text/plain")
        except UnicodeDecodeError:
            continue
    return Parsed(title="", text=clean_text(content.decode("utf-8", "ignore")), mime="text/plain")


PARSERS = {"html": _html, "pdf": _pdf, "docx": _docx, "doc": _doc, "txt": _txt}


def parse(url: str, content_type: str, content: bytes, title_hint: str | None = None,
          ocr: OcrOptions | None = None) -> Parsed | None:
    kind = detect_kind(url, content_type, content)
    if kind is None:
        return None
    parsed = _pdf(content, ocr) if kind == "pdf" else PARSERS[kind](content)
    # для файлов текст ссылки («Приказ о ВКР 2026») обычно информативнее метаданных
    if kind != "html" and title_hint and len(title_hint) > 5:
        parsed.title = title_hint
    if not parsed.title:
        parsed.title = _first_line(parsed.text) or url.rsplit("/", 1)[-1]
    return parsed
