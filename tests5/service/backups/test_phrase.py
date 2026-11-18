"""Ключевая фраза копий: задать, сменить, короткая — отказ; фразы нет ни в одном ответе, отказе и событии.

Цена ошибки: фраза, которой шифруются все копии с ключами сервера, уходит в чат, журнал действий или данные
отказа — у того, кто их видит, все копии сервера открыты; фраза из семи знаков принята — копию подбирают.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError

from ._make import PHRASE, why


def test_without_a_phrase_there_is_no_encryption(b):
    assert b.api.state().encryption is False, "раздел говорит «фраза задана» до того, как её задали"


def test_a_phrase_set_turns_the_encryption_on(b):
    assert b.api.phrase_set(PHRASE) is None, "ответ phrase_set несёт что-то, кроме «ничего»"
    assert b.api.state().encryption is True


@pytest.mark.parametrize("short", ["1234567", "       1234567       ", "   "])
def test_a_phrase_shorter_than_eight_is_refused_and_not_kept(b, short):
    """Пробелы по краям не в счёт: «    1234567    » — семь знаков."""
    with pytest.raises(ApiError) as e:
        b.api.phrase_set(short)
    assert why(e) == ("failed", "short")
    if short.strip():
        assert short.strip() not in repr(e.value.data), "фраза ушла в данные отказа"
    assert b.api.state().encryption is False, "короткая фраза всё же записана"


def test_exactly_eight_characters_after_trimming_are_enough(b):
    b.api.phrase_set("  12345678  ")
    assert b.api.state().encryption is True


def test_a_short_phrase_does_not_replace_the_one_already_set(b):
    b.api.phrase_set(PHRASE)
    with pytest.raises(ApiError):
        b.api.phrase_set("short")
    assert b.api.state().encryption is True, "отказ короткой фразы снял заданную"


def test_the_phrase_is_in_no_answer_and_no_event(b):
    """Фраза только принимается: ни состояние, ни копия, ни её событие её не несут."""
    b.api.phrase_set(PHRASE)
    made = b.api.make()
    seen = repr(b.api.state()) + repr(made)
    for kind, _ in b.events.kinds():
        seen += repr([e.fields for e in b.events.of(kind)])
    assert PHRASE not in seen, "ключевая фраза ушла в ответ или событие"


def test_the_phrase_is_not_in_the_refusal_of_a_wrong_phrase(b):
    b.api.phrase_set(PHRASE)
    made = b.api.make()
    data = b.copy_bytes(made.names[0])
    b.api.phrase_set("DUMMY-other-phrase")
    with pytest.raises(ApiError) as e:
        b.api.inspect(b.blob(data), "copy.tar.gpg")
    assert why(e) == ("failed", "wrong_phrase")
    assert PHRASE not in repr(e.value.data) and "DUMMY-other-phrase" not in repr(e.value.data)


def test_the_phrase_is_not_written_into_the_copy_in_clear(b):
    """Копия — шифрованный файл: открытая фраза и открытый ключ конфига в ней не видны."""
    b.api.phrase_set(PHRASE)
    made = b.api.make()
    data = b"".join(b.copy_bytes(n) for n in made.names)
    assert PHRASE.encode() not in data, "фраза лежит в копии открытым текстом"
    from ._make import CONF_BYTES
    assert CONF_BYTES not in data, "конфиг с закрытым ключом лежит в копии открытым"
