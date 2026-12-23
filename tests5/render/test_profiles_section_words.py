"""Слова раздела профилей: приглашения даты периода показывают записанный момент с секундами (у «:00» — без
них), перечни удаления без предела числом укладываются в сообщение и называют скрытый остаток, а малые перечни —
те же, что и без резки; держатель переданного с привязкой Telegram и без неё — оба в подтверждении.

Цена ошибки: администратор видит «сейчас 12:23», а записано 12:23:37, и «не менять» кажется сдвигом; удаление
профиля с сотнями устройств не открывается вовсе (текст длиннее предела Telegram).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from awgbot.bot.handlers.admin.profiles import delete as delete_handler
from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.events import plain
from awgbot.render.profiles import delete as words
from awgbot.render.profiles import period
from awgbot.render.textfmt import TEXT_MAX

YEKT = timezone(timedelta(hours=5))
CLOCK = Clock(tz=YEKT, now=datetime(2026, 9, 15, 12, 0, tzinfo=YEKT))
LONG = "Я" * 64                           # имя профиля и устройства — предел договора (`Name`, 64 знака)


def test_the_date_prompts_carry_the_seconds_unless_they_are_zero():
    at37, at00 = Moment("2026-09-20T12:23:37+05:00"), Moment("2026-09-20T12:23:00+05:00")
    for prompt in (period.start_prompt, period.end_prompt):
        assert "12:23:37" in prompt(CLOCK, "A", at37)
        assert CLOCK.fmt_input(at00) in prompt(CLOCK, "A", at00) and "12:23:00" not in prompt(CLOCK, "A", at00)


def _hidden(text: str, shown: int, total: int) -> bool:
    return str(total - shown) in text.rsplit("\n", 1)[-1]


def test_the_holders_of_a_delete_fit_the_message_and_the_tail_names_the_hidden():
    lent = [(LONG, 10 ** 9 + i, "", LONG) for i in range(60)]
    text = words.delete_ask(LONG, 260, lent)
    assert len(plain(text)) <= TEXT_MAX
    shown = len(text.split("\n")) - 3                # шапка, строка устройств, хвост
    assert 0 < shown < 60 and _hidden(text, shown, 60)
    few = lent[:2]
    assert words.delete_ask(LONG, 2, few) == words.delete_ask(LONG, 2, few, limit=10 ** 9)


def test_the_kept_devices_of_a_partial_delete_fit_the_message_and_name_the_hidden():
    kept = [f"{LONG[:-3]}{i:03}" for i in range(200)]
    text = words.delete_partial(LONG, kept)
    assert len(plain(text)) <= TEXT_MAX
    shown = sum(1 for k in kept if f"«{k}»" in text)
    assert 0 < shown < 200 and str(200 - shown) in text
    assert words.delete_partial(LONG, kept[:3]) == words.delete_partial(LONG, kept[:3], limit=10 ** 9)


def _lent(bindings: list) -> SimpleNamespace:
    return SimpleNamespace(holder=SimpleNamespace(name="Holder", bindings=bindings),
                           device=SimpleNamespace(name="Dev"))


def test_a_holder_with_and_without_telegram_are_both_in_the_confirmation():
    tg = SimpleNamespace(provider="telegram", subject="4242", handle="", label="Tg")
    mail = SimpleNamespace(provider="email", subject="x@example.org", handle="", label="Mail")
    got = [delete_handler._lent(_lent([mail, tg])), delete_handler._lent(_lent([mail]))]
    assert got == [("Tg", 4242, "", "Dev"), ("Holder", 0, "", "Dev")]
    text = words.delete_ask("A", 2, got)
    assert "tg://user?id=4242" in text and len(text.split("\n")) == 4
