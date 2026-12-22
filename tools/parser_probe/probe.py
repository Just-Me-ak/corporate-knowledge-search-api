"""Сравнение с парсером приложения без обращения к БД и моделям."""

from io import BytesIO
from pathlib import Path
from sys import argv

from pypdf import PdfReader, PdfWriter

from app.ingestion.parsers import OcrOptions, parse

for sample in sorted(Path(argv[1]).iterdir()):
    item = parse(sample.name, "", sample.read_bytes(), ocr=OcrOptions(enabled=True))
    if item is None:
        print(sample.name, "unsupported")
        continue
    print(sample.name, "OCR:", item.ocr_used, "needs_ocr:", item.needs_ocr, "325000:", "325000" in item.text,
          "text:", repr(item.text[:230]), "error:", item.ocr_error)

# Повторяем опыт, изменяя только единицу принятия решения об OCR.
for number, page in enumerate(PdfReader(Path(argv[1]) / "mixed.pdf").pages, start=1):
    output = BytesIO()
    writer = PdfWriter()
    writer.add_page(page)
    writer.write(output)
    parsed = parse("page.pdf", "application/pdf", output.getvalue(), ocr=OcrOptions(enabled=True))
    assert parsed is not None
    print("mixed.pdf", number, "OCR:", parsed.ocr_used, "325000:", "325000" in parsed.text)
    if number == 2:
        assert "325000" in parsed.text, "Контрольное число не распознано на второй странице"
