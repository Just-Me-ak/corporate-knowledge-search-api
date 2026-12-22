from datetime import date

from app.query_analysis import _parse_llm, analyze_rules


def test_rules_detect_types_and_current():
    qa = analyze_rules("Найди актуальные приказы по ВКР")
    assert qa.doc_types == ["order"]
    assert qa.only_current is True


def test_rules_archive_and_year():
    qa = analyze_rules("старый порядок оплаты за 2024 год")
    assert "regulation" in qa.doc_types
    assert qa.only_current is False
    assert qa.date_from == date(2024, 1, 1)


def test_rules_template_and_contacts():
    assert analyze_rules("шаблон титульного листа").doc_types == ["template"]
    assert analyze_rules("кто отвечает за практику").doc_types == ["contacts"]


def test_llm_output_validated_and_merged_with_rules():
    rules = analyze_rules("а приказ для магистратуры?")
    raw = '{"query": "приказ о стоимости обучения в магистратуре", "doc_types": ["order", "bogus"], "only_current": true, "date_from": "не дата"}'
    qa = _parse_llm(raw, rules)
    assert qa is not None and qa.source == "llm"
    assert qa.query == "приказ о стоимости обучения в магистратуре"
    assert qa.doc_types == ["order"]          # неизвестный тип отброшен
    assert qa.date_from is None               # некорректная дата не ломает разбор


def test_llm_garbage_falls_back():
    assert _parse_llm("не json", analyze_rules("вопрос")) is None
    assert _parse_llm('{"query": ""}', analyze_rules("вопрос")) is None


def test_rules_win_on_archive_intent():
    rules = analyze_rules("отменённые приказы о стоимости")
    qa = _parse_llm('{"query": "приказы о стоимости", "doc_types": [], "only_current": true}', rules)
    assert qa.only_current is False
    assert qa.doc_types == ["order"]
