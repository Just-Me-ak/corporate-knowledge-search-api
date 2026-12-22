from datetime import date

from app.answer import build_context
from app.models import _ollama_root, _openai_base
from app.query_analysis import needs_llm


def _doc(i, chunks):
    return {"document_id": i, "title": f"Документ {i}", "doc_number": None, "doc_date": date(2026, 1, 1),
            "chunks": chunks}


def test_context_respects_budget_and_numbering():
    docs = [_doc(1, ["а" * 900, "б" * 900]), _doc(2, ["в" * 900]), _doc(3, ["г" * 900])]
    text, sources, used = build_context(docs, budget=2800)
    assert len(text) <= 2800 + 200  # заголовки источников
    assert used == 2 and set(sources) == {1, 2}
    assert "[1] Документ 1" in text and "[3]" not in text


def test_context_empty_when_first_chunk_too_big():
    text, sources, used = build_context([_doc(1, ["x" * 5000])], budget=1000)
    assert used == 0 and sources == {} and text == ""


def test_base_url_normalization():
    assert _ollama_root("http://ollama:11434/v1") == "http://ollama:11434"
    assert _ollama_root("http://ollama:11434/") == "http://ollama:11434"
    assert _openai_base("https://api.example.com") == "https://api.example.com/v1"
    assert _openai_base("https://api.example.com/v1/") == "https://api.example.com/v1"


def test_llm_analysis_only_for_follow_ups():
    history = [{"role": "user", "content": "Сколько стоит обучение?"}, {"role": "assistant", "content": "..."}]
    assert not needs_llm("Сколько стоит обучение в бакалавриате?", None)
    assert needs_llm("а для магистратуры?", history)
    assert needs_llm("где его взять?", history)
    assert not needs_llm("Порядок предоставления рассрочки оплаты за обучение", history)
