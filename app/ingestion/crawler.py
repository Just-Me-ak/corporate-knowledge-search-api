"""Обход сайта: sitemap + обход ссылок в ширину, с учётом robots.txt.
Страницы и вложения (PDF/DOCX/TXT) отдаются наружу по одной — индексатор
обрабатывает их потоково, не дожидаясь конца обхода."""

import asyncio
import logging
import re
from collections import deque
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from urllib import robotparser
from urllib.parse import urldefrag, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

log = logging.getLogger(__name__)

ATTACH_EXT = (".pdf", ".docx", ".doc", ".txt")
SKIP_EXT = (
    ".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".ico", ".css", ".js",
    ".zip", ".rar", ".7z", ".mp3", ".mp4", ".avi", ".mov",
    ".xls", ".xlsx", ".ppt", ".pptx",  # TODO: поддержать таблицы и презентации
)


@dataclass
class CrawlItem:
    url: str
    content_type: str
    content: bytes
    title_hint: str | None = None  # текст ссылки, по которой нашли документ
    etag: str | None = None
    last_modified: str | None = None
    not_modified: bool = False     # файл не менялся с прошлого обхода (HTTP 304)


def section_pattern(url: str) -> str:
    """Шаблон «не выходить за пределы раздела»: всё, что начинается с адреса раздела
    (без учёта www)."""
    p = urlparse(url)
    host = p.netloc.lower()
    host = host[4:] if host.startswith("www.") else host
    path = p.path if p.path.endswith("/") else p.path.rsplit("/", 1)[0] + "/"
    return rf"^https?://(www\.)?{re.escape(host)}{re.escape(path)}"


def _path(url: str) -> str:
    return urlparse(url).path.lower()


def normalize(url: str) -> str:
    return urldefrag(url)[0].strip()


def extract_links(html: bytes | str, base_url: str) -> Iterator[tuple[str, str | None]]:
    soup = BeautifulSoup(html, "lxml")
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        url = normalize(urljoin(base_url, href))
        if not url.startswith(("http://", "https://")) or _path(url).endswith(SKIP_EXT):
            continue
        text = a.get_text(" ", strip=True)[:300] or None
        yield url, text


class Crawler:
    def __init__(self, cfg: dict, settings, validators: dict[str, tuple[str | None, str | None]] | None = None,
                 preview: bool = False) -> None:
        self.start_urls = [normalize(u) for u in cfg["start_urls"]]
        self.validators = validators or {}  # url -> (etag, last_modified) для условных запросов
        self.preview = preview              # пробный обход: страницы читаем, файлы только собираем
        self.discovered_files: list[tuple[str, str | None]] = []
        self.visited_pages: list[str] = []
        self.errors: list[tuple[str, str, str]] = []  # (url, stage, message)
        self.failed_urls: set[str] = set()
        # fa.ru и www.fa.ru — один сайт
        self.allowed_domains: set[str] = set()
        for d in cfg.get("allowed_domains") or [urlparse(u).netloc for u in self.start_urls]:
            d = d.lower()
            base = d[4:] if d.startswith("www.") else d
            self.allowed_domains |= {base, "www." + base}
        include = list(cfg.get("include_patterns") or [])
        if cfg.get("stay_in_section") and not include:
            include = [section_pattern(u) for u in self.start_urls]
        self.include = [re.compile(p) for p in include]
        self.exclude = [re.compile(p) for p in cfg.get("exclude_patterns", [])]
        self.max_pages = int(cfg.get("max_pages", settings.crawl_max_pages))
        self.max_files = int(cfg.get("max_files", settings.crawl_max_pages))
        self.max_depth = int(cfg.get("max_depth", 3))
        self.use_sitemap = bool(cfg.get("use_sitemap", True))
        self.delay = float(cfg.get("delay", settings.crawl_delay))
        self.max_bytes = settings.max_file_mb * 1024 * 1024
        self.user_agent = settings.crawl_user_agent
        self._robots: dict[str, robotparser.RobotFileParser] = {}
        self.pages_fetched = 0
        self.files_fetched = 0
        self.exhausted = False  # True — обошли всё доступное, а не упёрлись в лимит

    @property
    def fetched(self) -> int:
        return self.pages_fetched + self.files_fetched

    # --- фильтры ---------------------------------------------------------
    def _domain_ok(self, url: str) -> bool:
        return urlparse(url).netloc.lower() in self.allowed_domains and not any(p.search(url) for p in self.exclude)

    def page_allowed(self, url: str) -> bool:
        return self._domain_ok(url) and (not self.include or any(p.search(url) for p in self.include))

    def attachment_allowed(self, url: str) -> bool:
        # вложения часто лежат в /upload/ и т.п., поэтому include-шаблоны к ним не применяем
        return self._domain_ok(url)

    @staticmethod
    def is_attachment(url: str) -> bool:
        return _path(url).endswith(ATTACH_EXT)

    # --- сеть ------------------------------------------------------------
    async def _robots_ok(self, client: httpx.AsyncClient, url: str) -> bool:
        p = urlparse(url)
        base = f"{p.scheme}://{p.netloc}"
        if base not in self._robots:
            rp = robotparser.RobotFileParser()
            try:
                r = await client.get(base + "/robots.txt")
                rp.parse(r.text.splitlines() if r.status_code == 200 else [])
            except httpx.HTTPError:
                rp.parse([])
            self._robots[base] = rp
        return self._robots[base].can_fetch(self.user_agent, url)

    async def _fetch(self, client: httpx.AsyncClient, url: str, is_file: bool) -> CrawlItem | None:
        headers = {}
        if is_file and url in self.validators:
            etag, last_modified = self.validators[url]
            if etag:
                headers["If-None-Match"] = etag
            if last_modified:
                headers["If-Modified-Since"] = last_modified
        async with client.stream("GET", url, headers=headers) as r:
            if r.status_code == 304:
                return CrawlItem(url=url, content_type="", content=b"", not_modified=True)
            if r.status_code != 200:
                self._error(url, "fetch", f"HTTP {r.status_code}")
                return None
            length = r.headers.get("content-length")
            if length and length.isdigit() and int(length) > self.max_bytes:
                self._error(url, "fetch", f"файл больше {self.max_bytes // 1024 // 1024} МБ")
                return None
            buf = bytearray()
            async for part in r.aiter_bytes():
                buf.extend(part)
                if len(buf) > self.max_bytes:
                    self._error(url, "fetch", f"файл больше {self.max_bytes // 1024 // 1024} МБ")
                    return None
            ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
            return CrawlItem(url=normalize(str(r.url)), content_type=ctype, content=bytes(buf),
                             etag=r.headers.get("etag"), last_modified=r.headers.get("last-modified"))

    def _error(self, url: str, stage: str, message: str) -> None:
        self.errors.append((url, stage, message[:500]))
        self.failed_urls.add(url)

    async def _sitemap_urls(self, client: httpx.AsyncClient, limit: int = 5000) -> list[str]:
        todo = list({f"{urlparse(u).scheme}://{urlparse(u).netloc}/sitemap.xml" for u in self.start_urls})
        done: set[str] = set()
        urls: list[str] = []
        while todo and len(urls) < limit:
            sm = todo.pop()
            if sm in done:
                continue
            done.add(sm)
            try:
                r = await client.get(sm)
            except httpx.HTTPError:
                continue
            if r.status_code != 200:
                continue
            soup = BeautifulSoup(r.content, "xml")
            for loc in soup.find_all("loc"):
                u = loc.get_text(strip=True)
                if loc.parent is not None and loc.parent.name == "sitemap":
                    todo.append(u)  # вложенный sitemap index
                else:
                    urls.append(normalize(u))
        return urls

    # --- обход -----------------------------------------------------------
    async def crawl(self) -> AsyncIterator[CrawlItem]:
        """Две очереди: вложения обрабатываются сразу после страницы, на которой найдены,
        и имеют собственный лимит. Иначе обход в ширину тратит весь лимит на пункты меню,
        а документы (самое ценное) остаются в хвосте очереди."""
        pages: deque[tuple[str, int, str | None]] = deque((u, 0, None) for u in self.start_urls)
        files: deque[tuple[str, int, str | None]] = deque()
        seen: set[str] = set()
        headers = {"User-Agent": self.user_agent}
        async with httpx.AsyncClient(headers=headers, follow_redirects=True, timeout=30) as client:
            if self.use_sitemap:
                pages.extend((u, 1, None) for u in await self._sitemap_urls(client))

            while True:
                if files and (self.preview or self.files_fetched < self.max_files):
                    url, depth, hint = files.popleft()
                    is_file = True
                elif pages and self.pages_fetched < self.max_pages:
                    url, depth, hint = pages.popleft()
                    is_file = False
                else:
                    self.exhausted = not pages and not files
                    break

                if url in seen:
                    continue
                seen.add(url)
                if not (self.attachment_allowed(url) if is_file else self.page_allowed(url)):
                    continue
                if is_file and self.preview:
                    self.discovered_files.append((url, hint))
                    continue
                if not await self._robots_ok(client, url):
                    continue
                try:
                    item = await self._fetch(client, url, is_file)
                except httpx.HTTPError as e:
                    self._error(url, "fetch", f"{type(e).__name__}: {e}")
                    continue
                finally:
                    await asyncio.sleep(self.delay)
                if item is None:
                    continue
                seen.add(item.url)  # после редиректа
                if is_file:
                    self.files_fetched += 1
                else:
                    self.pages_fetched += 1
                    self.visited_pages.append(item.url)
                item.title_hint = hint
                yield item

                if item.content_type == "text/html" and depth < self.max_depth:
                    for link, text in extract_links(item.content, item.url):
                        if link not in seen:
                            (files if self.is_attachment(link) else pages).append((link, depth + 1, text))
