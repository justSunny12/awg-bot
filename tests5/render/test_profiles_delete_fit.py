"""Резка перечней удаления профиля по месту в сообщении: длина — в единицах UTF-16, как считает Telegram (имя из
эмодзи у порога не переводит сообщение за предел); подбор числа имён частичного удаления копит длину, а не собирает
текст заново на каждом шаге (тысячи устройств не держат цикл бота), и показывает столько же имён, сколько прежний
подбор сверху вниз. Подпись резервной копии меряется тем же счётом.

Цена ошибки: Telegram отвергает сообщение — администратор не видит ни подтверждения удаления, ни того, какие
устройства AWG не снял; бот на секунды перестаёт отвечать во всех чатах.
"""
from __future__ import annotations

import time
from datetime import timezone

import pytest

from awgbot.render import backup
from awgbot.render.events import plain
from awgbot.render.profiles import delete as words
from awgbot.render.textfmt import TEXT_MAX
from awgbot.render.textfmt.base import _e

FOX = "🦊"                                          # вне BMP: в UTF-16 — две единицы


def _u16(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _width(marked: str) -> int:
    return _u16(plain(marked))


def _previous(name: str, kept: list[str], limit: int) -> str:
    """Прежний подбор — сверху вниз, пересборкой текста на каждом шаге, тем же мерилом длины."""
    shown = [f"«{_e(x)}»" for x in kept]
    head, tail = words.delete_partial(name, kept, limit=10**9).split(", ".join(shown))

    def text(k: int) -> str:
        names = ", ".join(shown[:k])
        rest = len(kept) - k
        if rest:
            names = f"{names} {words._more(rest)}" if names else words._more(rest)
        return head + names + tail

    k = len(kept)
    while k > 0 and _width(text(k)) > limit:
        k -= 1
    return text(k)


LISTS = [["a"], ["ноут", "b"], [FOX * 3, "x<&>y", "телефон"], [f"d{i}" for i in range(12)],
         [FOX, "z" * 40, FOX * 7, "q", "ww", "e" * 9, "r"]]


@pytest.mark.parametrize("kept", LISTS, ids=[str(len(x)) for x in LISTS])
def test_the_partial_list_shows_as_many_names_as_the_previous_top_down_pick(kept):
    full = _width(words.delete_partial("Ксюша", kept, limit=10**9))
    for limit in range(0, full + 3):
        assert words.delete_partial("Ксюша", kept, limit=limit) == _previous("Ксюша", kept, limit), limit


def test_ten_thousand_long_names_are_picked_fast_and_fit():
    kept = [f"{i:05d}" + "x" * 59 for i in range(10_000)]
    began = time.perf_counter()
    got = words.delete_partial("Ксюша", kept)
    spent = time.perf_counter() - began
    assert spent < 0.2, spent
    assert _width(got) <= TEXT_MAX and kept[0] in got and kept[-1] not in got


def _at_threshold(build, limit: int) -> int:
    """Число элементов, при котором текст влезает по кодовым точкам, но не по единицам UTF-16."""
    n = 1
    while _u16(plain(build(n, 10**9))) <= limit:
        n += 1
    assert len(plain(build(n, 10**9))) <= limit, "порог по кодовым точкам не достигнут"
    return n


def test_emoji_device_names_at_the_threshold_are_cut_by_utf16_units():
    def build(n: int, limit: int) -> str:
        return words.delete_partial("Ксюша", [FOX * 30 + str(i) for i in range(n)], limit=limit)
    n = _at_threshold(build, TEXT_MAX)
    got = build(n, TEXT_MAX)
    assert _width(got) <= TEXT_MAX and got != build(n, 10**9)


def test_emoji_holders_at_the_threshold_are_cut_by_utf16_units():
    def build(n: int, limit: int) -> str:
        lent = [(FOX * 30, 100 + i, "", FOX * 30 + str(i)) for i in range(n)]
        return words.delete_ask("Ксюша", 3, lent, limit=limit)
    n = _at_threshold(build, TEXT_MAX)
    got = build(n, TEXT_MAX)
    assert _width(got) <= TEXT_MAX and got != build(n, 10**9)


def test_a_backup_caption_with_emoji_gateway_names_is_cut_by_utf16_units():
    def build(n: int, limit: int) -> str:
        return backup.caption("01.01.2027", [FOX * 20 + str(i) for i in range(n)], [], tz=timezone.utc, limit=limit)
    n = _at_threshold(build, backup.CAPTION_MAX)
    got = build(n, backup.CAPTION_MAX)
    assert _width(got) <= backup.CAPTION_MAX and got != build(n, 10**9)
