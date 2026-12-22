from app.answer import parse_claims, quote_supported, verify_claims

SOURCE = """Оплата обучения производится в личном кабинете обучающегося банковской картой
или по квитанции в любом отделении банка. Стоимость обучения на 2026/2027 учебный год
утверждена приказом ректора."""


def test_exact_quote_supported():
    assert quote_supported("производится в личном кабинете обучающегося банковской картой", SOURCE)


def test_quote_tolerates_case_quotes_and_spacing():
    assert quote_supported("«Оплата  обучения производится в Личном кабинете»", SOURCE)


def test_invented_quote_rejected():
    assert not quote_supported("можно оплатить через электронные кошельки", SOURCE)


def test_too_short_quote_rejected():
    assert not quote_supported("оплата", SOURCE)


def test_parse_claims_handles_code_fence():
    raw = '```json\n{"claims": [{"text": "a", "source": 1, "quote": "b"}]}\n```'
    assert parse_claims(raw) == [{"text": "a", "source": 1, "quote": "b"}]
    assert parse_claims("не json") is None


def test_verify_claims_filters_hallucinations():
    claims = [
        {"text": "Оплатить можно картой в личном кабинете", "source": 1,
         "quote": "в личном кабинете обучающегося банковской картой"},
        {"text": "Можно платить электронными кошельками", "source": 1,
         "quote": "оплата через электронные кошельки поддерживается"},
        {"text": "Ссылка на несуществующий источник", "source": 7,
         "quote": "в личном кабинете обучающегося банковской картой"},
    ]
    verified, rejected = verify_claims(claims, {1: SOURCE})
    assert [c["text"] for c in verified] == ["Оплатить можно картой в личном кабинете"]
    assert len(rejected) == 2
