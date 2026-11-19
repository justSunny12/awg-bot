"""Боевая цена растяжения фразы в ключ: копия, снятая прежним выпуском, раскрывается той же фразой.

Автофикстура каталога удешевляет растяжение до наименьшего, поэтому здесь подмена снимается внутри теста. Образец
ниже — файл формата копии (подпись, режим фразы, соль, шифротекст), запечатанный фразой стенда кодом выпуска 4.2.0
с его параметрами растяжения (argon2id «moderate»); внутри — не архив, поэтому успешная расшифровка видна по
отказу осмотра `not_backup`, а неподошедший ключ — по `wrong_phrase`.

Цена ошибки: параметры растяжения сменились между выпусками — ключ из той же фразы выходит другим, и все копии,
снятые прежде (единственная страховка данных сервера и настроек шлюзов), перестают раскрываться: администратор
вводит верную фразу и слышит «не та фраза».
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError

from ._make import PHRASE, Bk, why

# Запечатано фразой PHRASE кодом выпуска 4.2.0 (OPSLIMIT_MODERATE / MEMLIMIT_MODERATE); внутри —
# b"DUMMY sealed by release 4.2.0, not an archive"
SEALED_BY_420 = bytes.fromhex(
    "415747424b31508cbcdd89e846797077d5f4d5966f614e11211f1da7992039c83d2c197a73b352b53afbe384189094"
    "c4b9fb847d71a294c022fe35d9f7e8abb0a82bb3ed3014a1773b3cd94c9cca9ef1fcffea10fcb7753bf4145a5a6dda"
    "49f7c84e76c01d1b0ce175b848fe"
)


def test_a_file_sealed_by_the_previous_release_opens_with_the_same_phrase(tmp_path, monkeypatch):
    """Подмена каталога снята до сборки стенда: осмотр растягивает фразу боевыми параметрами (один раз на файл)."""
    monkeypatch.undo()
    b = Bk(tmp_path, monkeypatch)
    b.phrase(PHRASE)
    with pytest.raises(ApiError) as e:
        b.api.inspect(b.blob(SEALED_BY_420), "awg-backup.tar.gpg")
    assert why(e) == ("failed", "not_backup"), (
        f"файл прежнего выпуска не расшифрован той же фразой — отказ {e.value.data!r}: ключ из фразы стал другим")


def test_the_sample_does_not_open_with_other_stretching_parameters(b):
    """Обратная сторона: при иных параметрах растяжения (дешёвых, автофикстура каталога) тот же файл той же фразой
    не раскрывается — образец действительно закрепляет параметры, а не проходит при любых."""
    b.phrase(PHRASE)
    with pytest.raises(ApiError) as e:
        b.api.inspect(b.blob(SEALED_BY_420), "awg-backup.tar.gpg")
    assert why(e) == ("failed", "wrong_phrase"), f"образец раскрылся при иных параметрах — отказ {e.value.data!r}"
