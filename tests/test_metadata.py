from datetime import date

from app.ingestion.metadata import extract_metadata, parse_date

ORDER = """ФЕДЕРАЛЬНОЕ ГОСУДАРСТВЕННОЕ ОБРАЗОВАТЕЛЬНОЕ БЮДЖЕТНОЕ УЧРЕЖДЕНИЕ
ПРИКАЗ
12.03.2026 № 0512/о
Москва

О сроках проведения государственной итоговой аттестации

В целях организации ГИА приказываю:
1. Утвердить график защиты выпускных квалификационных работ.
2. Признать утратившим силу приказ от 14.03.2025 № 0433/о.
3. Внести изменения в приказ № 101/о от 01.02.2026.
"""


def test_order_number_and_date():
    meta = extract_metadata("Приказ о сроках ГИА", ORDER, "https://x.org/a.pdf")
    assert meta.doc_type == "order"
    assert meta.doc_number == "0512/о"
    assert meta.doc_date == date(2026, 3, 12)


def test_relations():
    meta = extract_metadata("Приказ о сроках ГИА", ORDER, "https://x.org/a.pdf")
    revokes = {(n, d) for r, n, d in meta.relations if r == "revokes"}
    amends = {n for r, n, _ in meta.relations if r == "amends"}
    assert ("0433/о", date(2025, 3, 14)) in revokes
    assert "101/о" in amends
    assert all(n != "0512/о" for _, n, _ in meta.relations)


def test_textual_date():
    assert parse_date("от «5» сентября 2025 г. № 77") == date(2025, 9, 5)
    assert parse_date("от 1 мая 2024 года") == date(2024, 5, 1)
    assert parse_date("31.02.2024") is None  # некорректная дата не ломает разбор


def test_type_detection():
    assert extract_metadata("Положение о курсовых работах", "текст", "https://x.org/p.pdf").doc_type == "regulation"
    assert extract_metadata("Шаблон титульного листа", "текст", "https://x.org/t.docx").doc_type == "template"
    assert extract_metadata("Контакты деканата", "текст", "https://x.org/contacts/").doc_type == "contacts"
    assert extract_metadata("Новости", "текст", "https://x.org/news/1").doc_type == "page"


def test_html_page_not_classified_by_body():
    body = "Меню: Приказы. Стоимость утверждена приказом от 02.04.2026 № 0869/о. Способы оплаты..."
    meta = extract_metadata("Оплата обучения и общежития", body, "https://x.org/for-students/oplata/", is_page=True)
    assert meta.doc_type == "page"
    assert meta.doc_number is None


def test_detect_doc_kind():
    from app.ingestion.parsers import detect_kind
    assert detect_kind("https://x.org/a/Kvitantsiya.doc", "", b"\xd0\xcf\x11\xe0") == "doc"
    assert detect_kind("https://x.org/a/file.docx", "", b"PK") == "docx"
