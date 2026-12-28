"""Выбор из готовых значений и своя запись раздела — общие правила: кнопка пишет слово, которое несёт, и только из
объявленных; без слова открывает слой; отказ-вопрос спрашивает; отказ записи, после которого вводить нечего, закрывает
ввод.

Цена ошибки: кнопка прежнего выпуска пишет значение, которого уже не предлагают; после «порт меняет другая программа»
бот продолжает ждать порт и принимает за него следующее сообщение.
"""
from __future__ import annotations

import pytest

from awgbot.agent.settings.model import UNWRITABLE
from awgbot.agent.subscription.model import CODE_LEN, MAIL_POLL_S
from awgbot.bot import screens
from awgbot.bot.callbacks import SetCB
from awgbot.bot.keyboards.settings import terms as kb
from awgbot.bot.settings import section, values
from awgbot.render.gateways import terms as gw
from awgbot.render.settings import terms
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import Toast, toast_cap
from tests5.bot.profiles import _card
from tests5.bot.settings._stand import stand

SEC, ROW, CODE = "probe", "опрос", "код"
LAYER = "выбери"
LEFT = [f"<code>w{i}</code> — нет" for i in range(gw.SHOWN + 2)]
DONE: list[object] = []


async def _seen(link):
    return await values.read(link, MAIL_POLL_S, CODE_LEN)


def _parts(v, _gateways):
    return terms.page(kb.path(), "🔧 Проба", [(ROW, kb.picks(SEC, MAIL_POLL_S, str(v.num(MAIL_POLL_S)))),
                                             (CODE, kb.value(SEC, CODE_LEN, str(v.num(CODE_LEN))))], "слова"), None


async def _put(_link, _ref, word):
    if word == 6:
        raise section.Bad("занято")
    if word == 9:
        raise section.Partly("не всё", LEFT, title="остаток", marks=ROW)
    if word == 7:
        raise section.Shut("не здесь")
    DONE.append(word)
    return (ROW,)


async def _after(data):
    DONE.append("after")
    return {}


@pytest.fixture(autouse=True)
def probe(monkeypatch):
    monkeypatch.setattr(section, "_SECTIONS", dict(section._SECTIONS))
    monkeypatch.setattr(screens, "_BUILDERS", dict(screens._BUILDERS))
    DONE.clear()
    section.declare(section.Section(
        SEC, kb.kind(SEC), _seen, _parts,
        fields=(section.Field(CODE_LEN, CODE, lambda _: (rich.para("код?"),), int, _put, after=_after),),
        picks=(section.Pick(MAIL_POLL_S, ROW, frozenset({"300", kb.NONE}), lambda was, now: f"{was} → {now}",
                            layer=lambda _: (rich.para(LAYER),), asks={"no_mailbox": lambda: (rich.para("вопрос"),)},
                            after=_after),)))


async def test_a_pick_without_a_word_opens_its_layer_and_with_one_writes_it(sockdir):
    async with stand(sockdir) as h:
        await h.press(SetCB(sec=SEC, act="pick", key=MAIL_POLL_S.key))
        assert LAYER in h.shown and h.written == []
        await h.press(SetCB(sec=SEC, act="pick", key=MAIL_POLL_S.key, val="300"))
        assert h.written == [(MAIL_POLL_S.key, "300")] and h.answers[-1] == ("60 → 300", False)
        assert LAYER not in h.shown and "300" in h.shown and DONE == ["after"]


async def test_the_word_for_no_value_of_its_own_writes_an_empty_one(sockdir):
    async with stand(sockdir) as h:
        await h.press(SetCB(sec=SEC, act="pick", key=MAIL_POLL_S.key, val=kb.NONE))
        assert h.written == [(MAIL_POLL_S.key, "")]


@pytest.mark.parametrize("key,val", [(MAIL_POLL_S.key, "900"), (CODE_LEN.key, "300"), (CODE_LEN.key, ""), ("a.b", "")])
async def test_a_word_that_is_not_offered_is_a_stale_button(sockdir, key, val):
    async with stand(sockdir) as h:
        await h.press(SetCB(sec=SEC, act="pick", key=key, val=val))
        assert h.answers == [(Toast.stale, True)] and h.written == [] and _card.bodies(h.s) == []


@pytest.mark.parametrize("why,asked", [("no_mailbox", True), (UNWRITABLE, False)])
async def test_a_refused_pick_asks_its_question_or_says_why(sockdir, why, asked):
    async with stand(sockdir) as h:
        h.settings.reset("set")
        h.settings.refuse("set", "failed", {"why": why})
        await h.press(SetCB(sec=SEC, act="pick", key=MAIL_POLL_S.key, val="300"))
        assert ("вопрос" in h.shown) if asked else (h.answers == [(toast_cap(terms.unwritable("", 0)), True)])
        assert DONE == [], "без записи показ не меняется"


@pytest.mark.parametrize("said,why,waits", [("6", "занято", True), ("7", "не здесь", False)])
async def test_a_write_that_refuses_keeps_the_input_or_closes_it(sockdir, said, why, waits):
    async with stand(sockdir) as h:
        await h.press(SetCB(sec=SEC, act="edit", key=CODE_LEN.key))
        await h.say(said)
        assert why[1:] in h.shown and await h.waiting() is waits and DONE == []
        assert ("код?" in h.shown) is waits


async def test_what_was_taken_is_marked_and_what_was_not_is_named_and_the_rest_is_a_door_away(sockdir):
    async with stand(sockdir) as h:
        await h.press(SetCB(sec=SEC, act="edit", key=CODE_LEN.key))
        await h.say("9")
        assert await h.waiting() and "код?" in h.shown and all(row in h.shown for row in LEFT[:gw.SHOWN])
        assert h.shown.partition(ROW)[2].startswith('</td><td align="right"><mark>')
        assert gw.rest(len(LEFT)) in h.shown
        await h.press(next(d for d in _card.datas(h.shown) if d.startswith("go:")))
        assert f"<code>w{len(LEFT) - 1}</code>" in h.shown, "не поместившееся — в списке за дверью"


async def test_a_write_names_the_rows_it_changed(sockdir):
    async with stand(sockdir) as h:
        await h.press(SetCB(sec=SEC, act="edit", key=CODE_LEN.key))
        await h.say("8")
        row = h.shown.partition(ROW)[2]
        assert row.startswith('</td><td align="right"><mark>') and DONE == [8, "after"] and not await h.waiting()
