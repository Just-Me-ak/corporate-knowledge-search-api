"""Синтетические образцы. Запуск описан в docs/parser-evaluation.md."""

import argparse
from pathlib import Path

import pdfplumber
from docx import Document
from openpyxl import Workbook, load_workbook
from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.util import Inches
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

ROWS = [
    ["Программа", "2025", "2026"],
    ["Аналитика", "310000", "325000"],
    ["Управление", "340000", "355000"],
]


def office_samples(path: Path) -> None:
    doc = Document()
    for label, value in [("Первый раздел", "325000"), ("Второй раздел", "355000")]:
        doc.add_heading(label, level=1)
        row = doc.add_table(rows=1, cols=2).rows[0]
        row.cells[0].text, row.cells[1].text = "Стоимость", value
    doc.save(path / "order.docx")

    book = Workbook()
    sheet = book.active
    sheet.title = "Тарифы"
    sheet.merge_cells("A1:C1")
    sheet["A1"] = "Стоимость обучения, руб."
    for row in ROWS:
        sheet.append(row)
    book.save(path / "prices.xlsx")

    slides = Presentation()
    slide = slides.slides.add_slide(slides.slide_layouts[6])
    table = slide.shapes.add_table(3, 3, Inches(1), Inches(1), Inches(8), Inches(3)).table
    for i, row in enumerate(ROWS):
        for j, value in enumerate(row):
            table.cell(i, j).text = value
    slides.save(path / "prices.pptx")

    blocks = Document(path / "order.docx").iter_inner_content()
    order = [block.text if hasattr(block, "text") else block.cell(0, 1).text for block in blocks]
    assert order == ["Первый раздел", "325000", "Второй раздел", "355000"]
    saved_sheet = load_workbook(path / "prices.xlsx")["Тарифы"]
    assert saved_sheet["C3"].value == "325000" and "A1:C1" in saved_sheet.merged_cells
    assert Presentation(path / "prices.pptx").slides[0].shapes[0].table.cell(1, 2).text == "325000"
    print("Office: порядок DOCX, C3 и объединение A1:C1 в XLSX, значение PPTX проверены")


def pdf_samples(path: Path, font: str) -> None:
    pdfmetrics.registerFont(TTFont("Body", font))
    for filename, rows in [("grid.pdf", ROWS), ("numbers.pdf", [["2024", "2025", "2026"],
                                                                  ["300000", "310000", "325000"],
                                                                  ["330000", "340000", "355000"]])]:
        pdf = Canvas(str(path / filename), invariant=1)
        pdf.setFont("Body", 16)
        pdf.grid([50, 210, 370, 530], [570, 620, 670, 720])
        for i, row in enumerate(rows):
            for j, value in enumerate(row):
                pdf.drawString(58 + j * 160, 686 - i * 50, value)
        pdf.save()
        with pdfplumber.open(path / filename) as parsed:
            assert parsed.pages[0].extract_table() == rows
            print(filename, "pdfplumber: 9/9")

    image = Image.new("RGB", (1800, 450), "white")
    draw = ImageDraw.Draw(image)
    draw.multiline_text((60, 65), "Приложение к договору об обучении\nСтоимость обучения составляет 325000 рублей.\n"
                        "Оплата производится один раз в год.", font=ImageFont.truetype(font, 58),
                        fill="black", spacing=30)
    image.save(path / "scan.png")
    for filename in ("scan.pdf", "mixed.pdf"):
        pdf = Canvas(str(path / filename), invariant=1)
        if filename == "mixed.pdf":
            pdf.setFont("Body", 15)
            pdf.drawString(60, 730, "Положение об организации образовательного процесса.")
            pdf.drawString(60, 700, "Документ определяет порядок заключения договора.")
            pdf.drawString(60, 670, "Суммы указаны в приложении на следующей странице.")
            pdf.showPage()
        pdf.drawImage(str(path / "scan.png"), 40, 545, width=510, height=127.5)
        pdf.save()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    parser.add_argument("--font", required=True, help="Файл TTF с кириллицей")
    args = parser.parse_args()
    args.path.mkdir(parents=True, exist_ok=False)
    office_samples(args.path)
    pdf_samples(args.path, args.font)
