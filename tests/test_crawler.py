from types import SimpleNamespace

from app.ingestion.crawler import Crawler, extract_links

SETTINGS = SimpleNamespace(crawl_max_pages=10, crawl_delay=0, max_file_mb=1, crawl_user_agent="t")

HTML = b"""<html><body>
<a href="/dept/orders/">Orders</a>
<a href="/upload/prikaz_512.pdf">Prikaz o VKR 2026</a>
<a href="https://other.org/page">External</a>
<a href="/img/logo.png">logo</a>
<a href="mailto:a@b.c">mail</a>
<a href="/dept/news/#top">anchor</a>
</body></html>"""


def test_extract_links():
    links = dict(extract_links(HTML, "https://ex.org/dept/"))
    assert "https://ex.org/dept/orders/" in links
    assert links["https://ex.org/upload/prikaz_512.pdf"] == "Prikaz o VKR 2026"
    assert "https://ex.org/img/logo.png" not in links
    assert "https://ex.org/dept/news/" in links  # фрагмент отброшен
    assert not any(u.startswith("mailto") for u in links)


def test_filters():
    c = Crawler({"start_urls": ["https://ex.org/dept/"], "include_patterns": ["^https://ex\\.org/dept/"]}, SETTINGS)
    assert c.page_allowed("https://ex.org/dept/orders/")
    assert not c.page_allowed("https://ex.org/other/")
    assert not c.page_allowed("https://other.org/dept/")
    # вложения вне include-шаблонов разрешены, если домен свой
    assert Crawler.is_attachment("https://ex.org/upload/prikaz_512.pdf")
    assert c.attachment_allowed("https://ex.org/upload/prikaz_512.pdf")


def test_www_and_bare_domain_are_same_site():
    c = Crawler({"start_urls": ["https://www.ex.org/"]}, SETTINGS)
    assert c.page_allowed("https://ex.org/page/")
    assert c.page_allowed("https://WWW.EX.ORG/page/")


def test_doc_is_attachment():
    assert Crawler.is_attachment("https://ex.org/upload/Kvitantsiya.doc")


def test_stay_in_section_builds_pattern():
    import re as _re

    from app.ingestion.crawler import section_pattern
    c = Crawler({"start_urls": ["https://www.ex.org/students/"], "stay_in_section": True}, SETTINGS)
    assert c.page_allowed("https://ex.org/students/pay/")
    assert not c.page_allowed("https://www.ex.org/university/")
    assert _re.search(section_pattern("https://ex.org/a/page.html"), "https://www.ex.org/a/other/")


def test_explicit_patterns_win_over_section():
    c = Crawler({"start_urls": ["https://ex.org/students/"], "stay_in_section": True,
                 "include_patterns": ["/news/"]}, SETTINGS)
    assert c.page_allowed("https://ex.org/news/1")
    assert not c.page_allowed("https://ex.org/students/pay/")
