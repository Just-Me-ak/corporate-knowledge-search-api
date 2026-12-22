"""MCP-сервер: инструменты базы знаний для любых ИИ-агентов
(Telegram-бот, Claude, корпоративный ассистент). Транспорт — streamable HTTP, путь /mcp.
Запуск: python -m app.mcp_server"""

from datetime import date, datetime

from mcp.server.fastmcp import FastMCP

from app.answer import answer_question
from app.db import get_pool
from app.models import get_embedder
from app.search import SearchFilters, search_documents

mcp = FastMCP(
    "knowledge-base",
    instructions=(
        "Корпоративная база знаний: приказы, распоряжения, положения, шаблоны документов, контакты, "
        "страницы сайта. Для поиска документов используй search_documents, для полного текста — "
        "get_document, для готового ответа со ссылками — ask_knowledge_base. "
        "По умолчанию возвращаются только действующие документы."
    ),
    host="0.0.0.0",
    port=8001,
)


def _plain(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


@mcp.tool(name="search_documents")
async def search_documents_tool(
    query: str,
    doc_type: str | None = None,
    only_current: bool = True,
    date_from: str | None = None,
    limit: int = 5,
) -> list[dict]:
    """Ищет документы по смыслу запроса.

    Args:
        query: запрос на естественном языке, например «приказ о сроках защиты ВКР».
        doc_type: предпочтительный вид документа: order (приказ), directive (распоряжение),
            regulation (положение/регламент), template (шаблон/форма), contacts. Не указывай, если не уверен.
        only_current: исключить отменённые и заменённые новой редакцией документы.
        date_from: только документы не старше даты, формат YYYY-MM-DD.
        limit: число документов (1–10).
    """
    filters = SearchFilters(
        only_current=only_current,
        date_from=date.fromisoformat(date_from) if date_from else None,
        prefer_types=[doc_type] if doc_type else None,
    )
    docs = await search_documents(await get_pool(), get_embedder(), query, filters, min(max(limit, 1), 10))
    for d in docs:
        d["snippet"] = d.pop("chunks")[0][:600]
    return _plain(docs)


@mcp.tool()
async def get_document(document_id: int, max_chars: int = 8000) -> dict:
    """Возвращает метаданные и текст документа по id из результатов поиска."""
    async with (await get_pool()).connection() as conn:
        cur = await conn.execute(
            "SELECT id, title, url, doc_type, doc_number, doc_date, status, superseded_by, text "
            "FROM documents WHERE id = %s AND NOT excluded",
            (document_id,),
        )
        doc = await cur.fetchone()
    if doc is None:
        return {"error": f"document {document_id} not found"}
    text = doc["text"] or ""
    doc["truncated"] = len(text) > max_chars
    doc["text"] = text[:max_chars]
    return _plain(doc)


@mcp.tool()
async def ask_knowledge_base(question: str) -> dict:
    """Отвечает на вопрос по базе знаний и возвращает список источников с номерами ссылок."""
    result = await answer_question(await get_pool(), question, channel="mcp")
    return _plain({k: result[k] for k in ("answer", "claims", "sources", "verification")})


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
