from app.ingestion.chunker import chunk_text


def test_short_text_single_chunk():
    assert chunk_text("Один абзац.\n\nВторой абзац.", size=200) == ["Один абзац.\n\nВторой абзац."]


def test_respects_size_with_overlap():
    text = "\n\n".join(f"Абзац номер {i}. " + "слово " * 40 for i in range(20))
    chunks = chunk_text(text, size=500, overlap=100)
    assert len(chunks) > 5
    assert all(len(c) <= 500 + 100 + 2 for c in chunks)
    # перекрытие: начало следующего фрагмента встречается в конце предыдущего
    assert chunks[1].split("\n\n")[0][-30:] in chunks[0]


def test_long_paragraph_without_punctuation():
    text = "ячейка " * 1000  # таблица из PDF без знаков препинания
    chunks = chunk_text(text, size=300, overlap=0)
    assert all(len(c) <= 300 for c in chunks)
    assert "".join(chunks).replace(" ", "") == text.replace(" ", "")
