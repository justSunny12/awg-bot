"""Вопрос удаления профиля слоем: сколько устройств уходит вместе с ним (ни одного, одно, несколько), кто из держателей
потеряет переданное — ссылкой на Telegram, когда аккаунт известен, и просто именем, когда нет; перечень держателей
ограничен числом строк (`LENT_MAX`), остаток — счётом; имена экранированы. Подпись резервной копии с именами шлюзов из
эмодзи режется по единицам UTF-16, как считает Telegram.

Цена ошибки: администратор удаляет профиль, не зная, что друзья потеряют переданные устройства; перечень из сотни
держателей вытягивает вопрос за экран; имя с «<» ломает разметку сообщения, и вопрос не приходит вовсе; подпись копии
длиннее предела Telegram — копия не уходит.
"""
from __future__ import annotations

from datetime import timezone

import pytest

from awgbot.render import backup
from awgbot.render.events import plain
from awgbot.render.person import Person
from awgbot.render.profiles import delete as words

FOX = "🦊"                                          # вне BMP: в UTF-16 — две единицы


def _lines(text: str) -> list[str]:
    return text.removeprefix("<p>").removesuffix("</p>").split("<br>")


def _lent(n: int) -> list[tuple[Person, str]]:
    return [(Person(f"h{i:03}", str(1000 + i), ""), f"d{i:03}") for i in range(n)]


def test_no_devices_and_no_holders_is_the_question_alone():
    assert len(_lines(words.ask("N", 0, []))) == 1


def test_one_and_several_devices_are_said_apart():
    one, two = words.ask("N", 1, []), words.ask("N", 2, [])
    assert len(_lines(one)) == len(_lines(two)) == 2
    assert one != two.replace("2", "1"), "одно устройство — единственным числом"
    assert "2" in _lines(two)[1]


@pytest.mark.parametrize("n", range(0, 3 * words.LENT_MAX))
def test_the_holders_never_take_more_than_their_lines_and_the_rest_is_counted(n):
    lent = _lent(n)
    rows = _lines(words.ask("N", 3, lent))[2:]                 # вопрос и строка устройств
    assert len(rows) == min(n, words.LENT_MAX), rows
    named = [d for _, d in lent if any(f"«{d}»" in r for r in rows)]
    assert named == [d for _, d in lent[:len(named)]], "держатели — по порядку ответа"
    if n <= words.LENT_MAX:
        assert len(named) == n
    else:
        assert len(named) == words.LENT_MAX - 1 and str(n - len(named)) in rows[-1], rows[-1]
        assert not any(f"«{d}»" in rows[-1] for _, d in lent)


def test_a_holder_with_a_telegram_account_is_a_link_and_without_it_is_a_plain_name():
    text = words.ask("N", 2, [(Person("Tg", "4242", ""), "a"), (Person("Hold", "", ""), "b"),
                              (Person("Nick", "77", "@nick"), "c")])
    rows = _lines(text)[2:]
    assert 'href="tg://user?id=4242"' in rows[0]
    assert "Hold" in rows[1] and "<a " not in rows[1]
    assert 'href="https://t.me/nick"' in rows[2], "короткое имя — ссылкой, которую видят все"


def test_names_with_markup_are_escaped():
    text = words.ask("A&B<i>", 1, [(Person("x<y", "", ""), "d<b>")])
    assert "A&amp;B&lt;i&gt;" in text and "x&lt;y" in text and "d&lt;b&gt;" in text
    assert "<i>" not in text and "<b>d" not in text


def test_the_devices_line_ends_with_a_semicolon_only_before_the_holders():
    assert not _lines(words.ask("N", 2, []))[1].endswith(";")
    assert _lines(words.ask("N", 2, _lent(1)))[1].endswith(";")


def _u16(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def test_a_backup_caption_with_emoji_gateway_names_is_cut_by_utf16_units():
    def build(n: int, limit: int) -> str:
        return backup.caption("01.01.2027", [FOX * 20 + str(i) for i in range(n)], [], tz=timezone.utc, limit=limit)
    n = 1
    while _u16(plain(build(n, 10**9))) <= backup.CAPTION_MAX:
        n += 1
    assert len(plain(build(n, 10**9))) <= backup.CAPTION_MAX, "порог по кодовым точкам не достигнут"
    got = build(n, backup.CAPTION_MAX)
    assert _u16(plain(got)) <= backup.CAPTION_MAX and got != build(n, 10**9)
