from app.ingestion.parsers import MIN_QUALITY, text_quality

# реальные результаты OCR перевёрнутых фотографий страниц с fa.ru
UPSIDE_DOWN = ("6b-7S-6b7 (96) [+ 41H3N DIVLHOX золэ1чикнеф vedoatt ха ину ззцерпззелпзпу ALNVLHONE nuivey eywiord "
               "— nsrey иинэниА1оц о оно о е1ээи эчнлеци ен хитоецА1оц иинеизивее о EEL - BO'ST зохэиио хчноЧАхнох ки")
UPSIDE_DOWN_2 = ("6-25-65 (96%) i+dLH3N-LYVLHOX so1ereuAned wedostt xieiiadxio ин sjuepnyseinyny® 3LIVLHONE еж "
                 "иинаиуцА1роц о ондо9 |1 иинеиэиьее о восехиди эинешеи gO'TE ээнИеоц эн едово.ю эинэношуе")
NORMAL = ("Федеральное государственное образовательное бюджетное учреждение высшего образования «Финансовый "
          "университет при Правительстве Российской Федерации» (Финансовый университет) ПРИКАЗ «Af » сева. 202.5 Г")
BROKEN_FONT = "Ïðèêàç î ñòîèìîñòè îáó÷åíèÿ â áàêàëàâðèàòå íà 2026 ãîä"


def test_garbage_is_rejected():
    assert text_quality(UPSIDE_DOWN) < MIN_QUALITY
    assert text_quality(UPSIDE_DOWN_2) < MIN_QUALITY


def test_broken_font_is_rejected():
    assert text_quality(BROKEN_FONT) < MIN_QUALITY


def test_normal_text_passes_despite_handwriting_noise():
    assert text_quality(NORMAL) >= 0.9


def test_english_and_empty():
    assert text_quality("The regulation applies to all students of the university") >= MIN_QUALITY
    assert text_quality("") == 0.0


def test_rotation_from_tesseract_osd():
    from app.ingestion.parsers import parse_rotation
    osd = "Page number: 0\nOrientation in degrees: 180\nRotate: 180\nOrientation confidence: 7.21\nScript: Cyrillic\n"
    assert parse_rotation(osd) == 180
    assert parse_rotation(osd.replace("7.21", "0.40")) == 0  # не уверен — не поворачиваем
    assert parse_rotation("Too few characters. Skipping this page") == 0
