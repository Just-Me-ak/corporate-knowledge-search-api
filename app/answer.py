"""Генерация ответа с проверяемыми цитатами.

Модель возвращает не свободный текст, а список утверждений в JSON: текст утверждения,
номер источника и дословную цитату из него. Код проверяет, что цитата действительно
содержится в источнике; утверждения без подтверждения отбрасываются.
Так защита от выдумок обеспечивается кодом, а не только инструкцией в промпте,
и не зависит от того, насколько хорошо конкретная модель следует указаниям.

Побочный результат — метрика «доля подтверждённых утверждений», которая считается
автоматически для каждого ответа."""

import json
import logging
import re
import time

from psycopg.types.json import Jsonb

from app.config import get_settings
from app.models import context_budget_chars, get_chat, get_embedder
from app.query_analysis import QueryAnalysis, analyze_query
from app.search import SearchFilters, search_documents

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """Ты — ассистент корпоративной базы знаний. Отвечай на вопрос, используя ТОЛЬКО раздел КОНТЕКСТ.

Верни строго JSON без пояснений в формате:
{"claims": [{"text": "утверждение", "source": 1, "quote": "дословная цитата из источника 1"}]}

Правила:
- Включи ВСЕ факты из КОНТЕКСТА, которые помогают ответить на вопрос, — не только первый найденный.
- Если подробности в конкретном документе (приказ, порядок, прейскурант), укажи его название и номер.
- Каждое утверждение — один факт.
- "source" — номер источника из КОНТЕКСТА, где написан этот факт.
- "quote" — фрагмент текста источника, скопированный СЛОВО В СЛОВО, 5–30 слов. Не пересказывай.
- Не используй пункты меню и названия разделов как факты.
- Если в КОНТЕКСТЕ нет ответа, верни {"claims": []}.
- Не более 8 утверждений. Пиши по-русски."""

MIN_QUOTE_WORDS = 3
TOKEN_MATCH_THRESHOLD = 0.85


def _normalize(text: str) -> str:
    text = text.lower().replace("ё", "е")
    text = re.sub(r"[«»\"“”„'`]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _tokens(text: str) -> list[str]:
    return re.findall(r"[0-9a-zа-я]+", _normalize(text))


def quote_supported(quote: str, source_text: str) -> bool:
    """Точное вхождение после нормализации; иначе — почти все слова цитаты подряд
    найдены в источнике (допускаем мелкие искажения при копировании: падежи, пунктуацию)."""
    q_tokens = _tokens(quote)
    if len(q_tokens) < MIN_QUOTE_WORDS:
        return False
    if _normalize(quote) in _normalize(source_text):
        return True
    src_tokens = _tokens(source_text)
    n = len(q_tokens)
    best = 0
    q_set = set(q_tokens)
    for i in range(max(len(src_tokens) - n + 1, 1)):
        window = src_tokens[i: i + n + 2]
        best = max(best, len(q_set & set(window)))
        if best == len(q_set):
            break
    return best / len(q_set) >= TOKEN_MATCH_THRESHOLD


def parse_claims(raw: str) -> list[dict] | None:
    raw = raw.strip()
    raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.M).strip()
    match = re.search(r"\{.*\}", raw, re.S)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    claims = data.get("claims")
    return claims if isinstance(claims, list) else None


def verify_claims(claims: list[dict], sources: dict[int, str]) -> tuple[list[dict], list[dict]]:
    verified, rejected = [], []
    for c in claims:
        if not isinstance(c, dict):
            continue
        try:
            n = int(c.get("source"))
        except (TypeError, ValueError):
            n = -1
        quote, text = str(c.get("quote") or ""), str(c.get("text") or "").strip()
        ok = bool(text) and n in sources and quote_supported(quote, sources[n])
        (verified if ok else rejected).append({"text": text, "source": n, "quote": quote})
    return verified, rejected


def _describe(doc: dict) -> str:
    parts = [doc["title"] or "Без названия"]
    if doc.get("doc_number"):
        parts.append(f"№ {doc['doc_number']}")
    if doc.get("doc_date"):
        parts.append(f"от {doc['doc_date']:%d.%m.%Y}")
    return ", ".join(parts)


def _render(verified: list[dict]) -> str:
    return "\n".join(f"• {c['text'].rstrip('.')}. [{c['source']}]" for c in verified)


def build_context(docs: list[dict], budget: int) -> tuple[str, dict[int, str], int]:
    """Собирает контекст в пределах бюджета символов: документы по убыванию релевантности,
    внутри — фрагменты по порядку. Возвращает текст, тексты источников и число вошедших документов.
    Без бюджета длинный промпт молча обрезается моделью — теряются инструкции и лучшие источники."""
    parts: list[str] = []
    sources: dict[int, str] = {}
    used = 0
    for i, d in enumerate(docs, 1):
        header = f"[{i}] {_describe(d)}\n"
        taken: list[str] = []
        for chunk in d["chunks"]:
            if used + len(header) + len(chunk) + 8 > budget:
                break
            taken.append(chunk)
            used += len(chunk) + 8
        if not taken:
            break
        used += len(header)
        sources[i] = "\n".join(taken)
        parts.append(header + "\n...\n".join(taken))
    return "\n\n".join(parts), sources, len(sources)


def apply_analysis(filters: SearchFilters | None, qa: QueryAnalysis) -> SearchFilters:
    """Явные фильтры клиента важнее выведенных из запроса."""
    f = filters or SearchFilters()
    return SearchFilters(
        only_current=f.only_current and qa.only_current,
        date_from=f.date_from or qa.date_from,
        source_ids=f.source_ids,
        prefer_types=f.prefer_types or qa.doc_types or None,
    )


def _source_view(n: int, d: dict) -> dict:
    return {
        "n": n,
        "document_id": d["document_id"],
        "title": d["title"],
        "url": d["url"],
        "doc_number": d["doc_number"],
        "doc_date": d["doc_date"].isoformat() if d["doc_date"] else None,
    }


async def _log(pool, channel: str, question: str, qa: QueryAnalysis, result: dict, latency_ms: int,
               error: str | None = None) -> int | None:
    try:
        async with pool.connection() as conn:
            cur = await conn.execute(
                """INSERT INTO queries (channel, question, rewritten, analysis, answer, claims, sources,
                                        verified, total, latency_ms, error)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                (channel, question, qa.query if qa.query != question else None, Jsonb(qa.as_dict()),
                 result.get("answer"), Jsonb(result.get("claims", [])),
                 Jsonb([{"n": s["n"], "document_id": s["document_id"], "title": s["title"]}
                        for s in result.get("sources", [])]),
                 result["verification"]["verified"], result["verification"]["total"], latency_ms, error),
            )
            return (await cur.fetchone())["id"]
    except Exception:
        log.exception("failed to log query")
        return None


def _not_found(docs: list[dict]) -> str:
    hint = get_settings().fallback_hint
    text = "Точного ответа в документах не нашлось."
    if docs:
        text += " Возможно, помогут эти документы:\n" + "\n".join(
            f"[{i}] {_describe(d)}" for i, d in enumerate(docs, 1))
    if hint:
        text += f"\n\n{hint}"
    return text


async def answer_question(
    pool,
    question: str,
    filters: SearchFilters | None = None,
    history: list[dict] | None = None,
    analyze: bool = True,
    channel: str = "api",
    log_query: bool = True,
) -> dict:
    s = get_settings()
    started = time.perf_counter()
    qa = await analyze_query(question, history) if analyze else QueryAnalysis(query=question, source="none")
    filters = apply_analysis(filters, qa)
    docs = await search_documents(pool, get_embedder(), qa.query, filters, limit=s.answer_top_docs)

    result: dict = {"answer": "", "sources": [], "claims": [],
                    "verification": {"total": 0, "verified": 0, "rejected": []},
                    "query_analysis": qa.as_dict(), "context": {"documents": 0, "chars": 0}}
    error = None
    if not docs:
        result["answer"] = _not_found([])
    else:
        context, source_texts, used = build_context(docs, context_budget_chars())
        docs = docs[:used]
        result["context"] = {"documents": used, "chars": len(context)}
        result["sources"] = [_source_view(i, d) for i, d in enumerate(docs, 1)]
        try:
            raw = await get_chat().complete(
                [{"role": "system", "content": SYSTEM_PROMPT},
                 {"role": "user", "content": f"КОНТЕКСТ:\n{context}\n\nВОПРОС: {qa.query}"}],
                json_mode=True,
            )
            claims = parse_claims(raw)
            if claims is None:
                log.warning("model returned non-JSON answer: %.300s", raw)
                claims = []
        except Exception as e:
            log.exception("answer generation failed")
            error, claims = str(e)[:500], []
        verified, rejected = verify_claims(claims, source_texts)
        if rejected:
            log.info("rejected %d unsupported claims: %s", len(rejected), [c["text"] for c in rejected])
        result["claims"] = verified
        result["verification"] = {"total": len(verified) + len(rejected), "verified": len(verified),
                                  "rejected": [c["text"] for c in rejected]}
        result["answer"] = _render(verified) if verified else _not_found(docs)

    latency = int((time.perf_counter() - started) * 1000)
    result["latency_ms"] = latency
    if error:
        result["error"] = error
    result["query_id"] = await _log(pool, channel, question, qa, result, latency, error) if log_query else None
    return result
