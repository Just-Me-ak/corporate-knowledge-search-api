from app.search import build_tsquery, group_by_document


def test_tsquery_or_and_dedup():
    assert build_tsquery("Найди приказы по ВКР, приказы!") == "найди | приказы | по | вкр"
    assert build_tsquery("?!") is None


def test_group_by_document():
    base = {"title": "t", "url": "u", "doc_type": "order", "doc_number": None, "doc_date": None, "status": "active"}
    hits = [
        {**base, "document_id": 1, "text": "a", "score": 0.9},
        {**base, "document_id": 2, "text": "b", "score": 0.8},
        {**base, "document_id": 1, "text": "c", "score": 0.7},
    ]
    docs = group_by_document(hits)
    assert [d["document_id"] for d in docs] == [1, 2]
    assert docs[0]["chunks"] == ["a", "c"]
