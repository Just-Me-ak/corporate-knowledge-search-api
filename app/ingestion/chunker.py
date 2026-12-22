"""Нарезка текста на фрагменты с учётом абзацев и предложений и с перекрытием."""

import re

SENTENCE_SPLIT = re.compile(r"(?<=[.!?;:])\s+")


def _split_long(paragraph: str, size: int) -> list[str]:
    pieces: list[str] = []
    cur = ""
    for sent in SENTENCE_SPLIT.split(paragraph):
        while len(sent) > size:  # «предложение» без знаков препинания (таблицы, списки)
            cut = sent.rfind(" ", 0, size)
            cut = cut if cut > size // 2 else size
            pieces.append(sent[:cut].strip())
            sent = sent[cut:].strip()
        if cur and len(cur) + len(sent) + 1 > size:
            pieces.append(cur)
            cur = sent
        else:
            cur = f"{cur} {sent}" if cur else sent
    if cur:
        pieces.append(cur)
    return [p for p in pieces if p]


def _tail(text: str, overlap: int) -> str:
    if overlap <= 0 or len(text) <= overlap:
        return ""
    tail = text[-overlap:]
    space = tail.find(" ")
    return tail[space + 1:] if space != -1 else tail


def chunk_text(text: str, size: int = 1200, overlap: int = 200) -> list[str]:
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks: list[str] = []
    cur = ""
    for para in paragraphs:
        for piece in (_split_long(para, size) if len(para) > size else [para]):
            if not cur:
                cur = piece
            elif len(cur) + len(piece) + 2 <= size:
                cur = f"{cur}\n\n{piece}"
            else:
                chunks.append(cur)
                tail = _tail(cur, overlap)
                cur = f"{tail}\n\n{piece}" if tail else piece
    if cur:
        chunks.append(cur)
    return chunks
