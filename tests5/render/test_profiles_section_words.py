"""Слова слоёв правки профиля: приглашения даты периода показывают записанный момент в форме ввода — с секундами, только
когда они есть, без метки пояса, и введённое обратно даёт тот же момент; нет значения — своими словами. Держатель
переданного — подписью аккаунта Telegram, когда он привязан, иначе именем профиля. Продление: точка отсчёта на каждом
варианте и долг отсрочки; бессрочную отсылают к строке периода. Имя, лимиты, блокировка: имена экранированы, у вопроса
блокировки — строка о сроке только у подписи со сроком.

Цена ошибки: администратор видит «сейчас 12:23», а записано 12:23:37, и «не менять» кажется сдвигом; скопированное
значение не принимается вводом; держатель с Telegram показан без ссылки; продление обещает «от конца», а считает от
сегодня; подсказка называет строку карточки, которой нет; имя с «<» ломает разметку слоя.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from awgbot.bot import reads
from awgbot.proto.types import Moment
from awgbot.render import blocks
from awgbot.render import moment as _m
from awgbot.render.clock import INFINITY, Clock
from awgbot.render.person import Person
from awgbot.render.profiles import card, edit, extend, period, terms
from awgbot.render.timeutil import left_brief
from awgbot.render.units import volume

YEKT = timezone(timedelta(hours=5))
CLOCK = Clock(tz=YEKT, now=datetime(2026, 9, 15, 12, 0, tzinfo=YEKT))


def _at(dt: datetime) -> Moment:
    """Момент, как его пишет агент: в поясе хранения."""
    return Moment(dt.astimezone(_m.STORE_TZ).isoformat(timespec="seconds"))


AT37, AT00 = _at(datetime(2026, 9, 20, 12, 23, 37, tzinfo=YEKT)), _at(datetime(2026, 9, 20, 12, 23, tzinfo=YEKT))
GB = 1024 ** 3


def _typed(prompt: tuple[str, ...]) -> str:
    """Что скопирует человек касанием: моноширинная часть первой строки слоя."""
    got = re.findall(r"<code>(.*?)</code>", prompt[0])
    assert len(got) == 1, prompt[0]
    return got[0]


@pytest.mark.parametrize("prompt", [period.start, period.end])
def test_the_date_prompts_carry_the_seconds_only_when_they_are_there(prompt):
    assert _typed(prompt(CLOCK, AT37)).endswith(":37")
    assert _typed(prompt(CLOCK, AT00)).count(":") == 1


@pytest.mark.parametrize("prompt", [period.start, period.end])
@pytest.mark.parametrize("at", [AT37, AT00, _at(datetime(2025, 1, 1, tzinfo=YEKT))])
def test_the_value_of_a_date_prompt_typed_back_is_the_same_moment(prompt, at):
    shown = prompt(CLOCK, at)
    assert CLOCK.parse_input(_typed(shown)) == at
    assert CLOCK.label() not in shown[0], "метки пояса в вводимой строке нет"


def test_a_date_prompt_without_a_value_says_so_and_copies_nothing():
    start, end = period.start(CLOCK, None), period.end(CLOCK, None)
    assert "<code>" not in start[0] and "<code>" not in end[0]
    assert start[0] != end[0]
    forever = card.SubFacts(kind=None, start=None, end=None, expired=False, left_s=0, warned=False, pause_mode=None,
                            pause_until=None)
    assert end[0].removesuffix("</p>").endswith(card.period_value(CLOCK, forever)), "конца нет — тем словом, что и в строке «Период»"
    assert start[1:] == period.start(CLOCK, AT00)[1:] and end[1:] == period.end(CLOCK, AT00)[1:], "подсказка формата — та же"


def _party(bindings: list) -> SimpleNamespace:
    return SimpleNamespace(name="Holder", bindings=bindings)


def test_a_holder_with_and_without_telegram():
    tg = SimpleNamespace(provider=reads.TELEGRAM, subject="4242", handle="", label="Tg")
    mail = SimpleNamespace(provider="email", subject="x@example.org", handle="", label="Mail")
    bare = SimpleNamespace(provider=reads.TELEGRAM, subject="7", handle="nick", label="")
    assert reads.person(_party([mail, tg])) == Person("Tg", "4242", "")
    assert reads.person(_party([mail])) == Person("Holder", "", "")
    assert reads.person(_party([bare])) == Person("Holder", "7", "nick"), "подписи нет — имя профиля"


# продление

def _ask(**over) -> str:
    base = dict(end=Moment("2026-09-20T18:00:00+05:00"), expired=False, left_s=5 * 86400, debt_days=0, keep=True)
    return extend.ask(CLOCK, "N", **{**base, **over})


def test_every_starting_point_of_extending_differs():
    said = [_ask(), _ask(keep=False), _ask(expired=True)]
    assert len(set(said)) == 3
    assert _ask(expired=True) == _ask(expired=True, keep=False), "у истёкшей тумблер остатка ничего не меняет"


def test_keeping_the_rest_counts_from_the_end_without_a_label_and_burning_it_says_how_much():
    end = Moment("2026-09-20T18:00:00+05:00")
    assert CLOCK.end_bare(end) in _ask() and CLOCK.label() not in _ask()
    assert left_brief(5 * 86400) in _ask() and left_brief(5 * 86400) in _ask(keep=False)
    assert CLOCK.end_bare(end) not in _ask(keep=False)
    assert CLOCK.date(end) in _ask(expired=True)


def test_the_debt_of_a_grace_is_a_line_only_when_there_is_one():
    plain, debt = _ask(), _ask(debt_days=3)
    assert debt.count("<br>") == plain.count("<br>") + 1 and "3" in debt.split("<br>")[-1]
    assert _ask(debt_days=-1) == plain


def test_a_forever_subscription_points_to_the_period_row_of_the_card():
    assert terms.PERIOD in extend.EXTEND_FOREVER_TOAST and terms.PERIOD in extend.TO_PERIOD
    assert extend.EXTEND_FOREVER_TOAST in extend.forever("N")


def test_the_names_of_the_layers_are_escaped():
    name = "A&B<i>"
    for said in (extend.forever(name), extend.ask(CLOCK, name, end=Moment("2026-09-20T18:00:00+05:00"), expired=False,
                                                  left_s=1, debt_days=0, keep=True),
                 "".join(edit.name(name)), blocks.block_profile_ask(name, pause=None)):
        assert "A&amp;B&lt;i&gt;" in said and "<i>" not in said, said


# имя, лимиты, блокировка

def test_the_limit_layers_show_infinity_for_none_and_the_used_seats():
    assert INFINITY in edit.devices_pick(0, 2) and "2" in edit.devices_pick(0, 2)
    assert edit.devices_pick(3, 2) != edit.devices_pick(0, 2)
    assert INFINITY in edit.traffic_pick(0) and volume(50 * GB) in edit.traffic_pick(50 * GB)
    assert INFINITY in edit.devices_number(0)[0] and INFINITY in edit.traffic_number(0)[0]


def test_the_block_question_speaks_of_the_term_only_when_there_is_one():
    none, on, off = (blocks.block_profile_ask("N", pause=p) for p in (None, True, False))
    assert len({none, on, off}) == 3
    assert on.count("<br>") == off.count("<br>") == none.count("<br>") + 1
    assert blocks.PAUSE_ON_BLOCK_LINE in on and blocks.PAUSE_ON_BLOCK_LINE not in off + none


def test_every_manual_block_has_a_short_label():
    assert set(blocks.MANUAL_SHORT) >= {blocks.SILENT, blocks.NOTIFIED}
    assert len(set(blocks.MANUAL_SHORT.values())) == len(blocks.MANUAL_SHORT)


def test_the_more_line_of_the_devices_counts_them():
    assert card.more(7) != card.more(8) and "7" in card.more(7)
