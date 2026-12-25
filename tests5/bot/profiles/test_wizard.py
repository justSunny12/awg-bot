"""Мастер нового профиля шаг за шагом над подставным агентом: какой вопрос следующий, «изменить», «Отмена» на экран,
откуда начали, негодный ввод тем же вопросом с причиной, отказ чтения сроков — прежний вопрос жив.

Цена ошибки: «изменить» теряет прочие ответы или заводит профиль с прежним; «Отмена» уводит не туда; число, присланное
вместо кнопки, пропадает; повторное касание числа сбивает мастер.
"""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.bot import dialog, screens
from awgbot.bot.callbacks import CancelCB, Menu, PeriodCB, PresetCB
from awgbot.bot.handlers.admin.profiles import create
from awgbot.bot.inputs import NAME_MAX
from awgbot.bot.keyboards.profiles import create as kb
from awgbot.bot.keyboards.profiles import roster
from awgbot.bot.middleware import ADMIN
from awgbot.bot.profiles import wizard
from awgbot.render import chat
from awgbot.render.profiles import create as words
from awgbot.render.profiles import terms
from awgbot.render.textfmt.rich import HR
from tests5.bot._agent import sockdir  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.bot.profiles._card import bodies, datas
from tests5.bot.profiles.test_create import KINDS, UID, _alerts, _dialog, _dp, _press, _section, _wizard, mains  # noqa: F401

DEVS3, GB100 = PresetCB(kind=kb.DEVICES, val=3), PresetCB(kind=kb.TRAFFIC, val=100)
OTHER = -1


def _host(s: Any) -> str:
    return bodies(s)[-1].split(HR)[0]


def _layer(s: Any) -> str:
    return bodies(s)[-1].split(HR)[1]


def _asks(s: Any, question: tuple[str, ...]) -> bool:
    return "".join(question) in _layer(s)


async def _says(s: Any, dp: Any, text: str) -> None:
    await dp.feed_update(s.bot, s.says(UID, text))


@pytest.mark.parametrize("got,at", [
    ({}, kb.NAME), ({"name": "M"}, kb.DEVICES), ({"name": "M", "limit": 0}, kb.TRAFFIC),
    ({"name": "M", "traffic_gb": 5}, kb.DEVICES), ({"name": "M", "limit": 0, "traffic_gb": 0}, wizard.TERM)])
def test_the_next_question_is_the_first_unanswered_and_zero_is_an_answer(got, at):
    assert wizard.step(got) == at
    assert (wizard.answers(got) is not None) is (at == wizard.TERM)


async def test_the_questions_go_one_by_one_over_the_answers_given(sockdir, monkeypatch):
    async with entry(sockdir) as s:
        await _section(s, monkeypatch)
        dp = _dp(s)
        await _press(s, dp, Menu(action=roster.NEW))
        assert _asks(s, words.ask_name()) and "<table" not in _host(s)
        await _says(s, dp, "M")
        assert _asks(s, words.pick_devices()) and datas(_host(s))[-1:] == [Menu(action=kb.NAME).pack()]
        await _press(s, dp, DEVS3)
        assert _asks(s, words.pick_traffic()) and terms.devices(3) in _host(s)
        await _press(s, dp, GB100)
        assert _asks(s, words.pick_term())
        assert datas(_host(s))[-3:] == [Menu(action=a).pack() for a in (kb.NAME, kb.DEVICES, kb.TRAFFIC)]
        assert [d for d in datas(_layer(s)) if d.startswith("p:")] == [
            PeriodCB(kind=k.kind, ctx=kb.CREATE, keep=int(k.kind != "never")).pack() for k in KINDS]


@pytest.mark.parametrize("step,change,want", [
    (kb.NAME, "N", ("N", 3, 100)), (kb.DEVICES, 5, ("M", 5, 100)), (kb.TRAFFIC, 0, ("M", 3, 0))])
async def test_a_changed_answer_keeps_the_others_and_returns_to_the_term(sockdir, monkeypatch, step, change, want):
    async with entry(sockdir) as s:
        people, _ = await _section(s, monkeypatch)
        dp = _dp(s)
        await _wizard(s, dp)
        await _press(s, dp, Menu(action=step))
        await (_says(s, dp, str(change)) if step == kb.NAME else _press(s, dp, PresetCB(kind=step, val=change)))
        assert _asks(s, words.pick_term())
        await _press(s, dp, PeriodCB(kind="year", ctx=kb.CREATE))
        (made,) = people.calls_of("create")
        assert (made["name"], made["device_limit"], made["traffic_limit"] // 2 ** 30) == want


@pytest.mark.parametrize("action,back", sorted(kb.HOSTS.items()))
async def test_cancel_of_every_question_leads_where_the_wizard_was_started(sockdir, monkeypatch, action, back):
    assert (back, ADMIN) in screens._BUILDERS or (back, None) in screens._BUILDERS
    async with entry(sockdir) as s:
        await _section(s, monkeypatch)
        dp = _dp(s)
        cancel = CancelCB(kind=back).pack()
        await _press(s, dp, Menu(action=action))
        assert datas(_layer(s)) == [cancel]
        await _says(s, dp, " ")
        assert datas(_layer(s)) == [cancel]                        # и у вопроса с причиной
        await _says(s, dp, "M")
        for data in (PresetCB(kind=kb.DEVICES, val=OTHER), DEVS3, PresetCB(kind=kb.TRAFFIC, val=OTHER), GB100):
            assert datas(_layer(s))[-1] == cancel
            await _press(s, dp, data)
        assert datas(_layer(s))[-1] == cancel


@pytest.mark.parametrize("said,why", [("  ", chat.NAME_EMPTY), ("Я" * (NAME_MAX + 1), chat.name_long(NAME_MAX))])
async def test_a_bad_name_is_the_same_question_with_the_reason(sockdir, monkeypatch, said, why):
    async with entry(sockdir) as s:
        await _section(s, monkeypatch)
        dp = _dp(s)
        await _press(s, dp, Menu(action=roster.NEW))
        await _says(s, dp, said)
        assert why in _layer(s) and _asks(s, words.ask_name())
        await _says(s, dp, "M")
        assert _asks(s, words.pick_devices()) and why not in _layer(s)


@pytest.mark.parametrize("step,why,ask", [(kb.DEVICES, terms.BAD_DEVICES, words.ask_devices),
                                          (kb.TRAFFIC, terms.BAD_TRAFFIC, words.ask_traffic)])
@pytest.mark.parametrize("other", [False, True])
async def test_a_number_may_be_typed_with_and_without_the_other_button(sockdir, monkeypatch, step, why, ask, other):
    async with entry(sockdir) as s:
        await _section(s, monkeypatch)
        dp = _dp(s)
        await _wizard(s, dp)
        await _press(s, dp, Menu(action=step))
        if other:
            await _press(s, dp, PresetCB(kind=step, val=OTHER))
            assert _asks(s, ask())
        await _says(s, dp, "x")
        assert why in _layer(s) and _asks(s, ask())
        await _says(s, dp, "7")
        assert _asks(s, words.pick_term()) and (await _dialog(s, dp))[1][wizard.KEYS[step]] == 7


async def test_a_second_tap_of_a_number_shows_the_same_next_question(sockdir, monkeypatch):
    async with entry(sockdir) as s:
        await _section(s, monkeypatch)
        dp = _dp(s)
        await _press(s, dp, Menu(action=roster.NEW))
        await _says(s, dp, "M")
        await _press(s, dp, DEVS3)
        shown = bodies(s)[-1]
        await _press(s, dp, DEVS3)
        assert bodies(s)[-1] == shown and _alerts(s) == []


async def test_unread_terms_leave_the_question_of_the_traffic_alive(sockdir, monkeypatch):
    async with entry(sockdir) as s:
        await _section(s, monkeypatch)
        s.subs.reset("kinds").refuse("kinds", "unavailable", {}).refuse("kinds", "unavailable", {}).answer("kinds", KINDS)
        dp = _dp(s)
        await _wizard(s, dp)
        assert (await _dialog(s, dp))[1].get("traffic_gb") is None and len(_alerts(s)) == 1
        await _says(s, dp, "100")
        assert (await _dialog(s, dp))[1].get("traffic_gb") is None
        await _press(s, dp, GB100)
        assert _asks(s, words.pick_term()) and (await _dialog(s, dp))[1]["traffic_gb"] == 100


async def test_a_new_wizard_remembers_nothing_of_the_previous_one(sockdir, monkeypatch, mains):
    """Кнопка срока прежнего мастера при новом, который ещё спрашивает имя, — устаревшая: профиля нет."""
    async with entry(sockdir) as s:
        people, _ = await _section(s, monkeypatch)
        dp = _dp(s)
        await _wizard(s, dp)
        await _press(s, dp, Menu(action=roster.NEW))
        assert not {*wizard.KEYS.values()} & {k for k, v in (await _dialog(s, dp))[1].items() if v is not None}
        await _press(s, dp, PeriodCB(kind="year", ctx=kb.CREATE))
        assert people.calls_of("create") == [] and mains == [UID] and await _dialog(s, dp) == (None, {})


@pytest.mark.parametrize("data", [DEVS3, GB100, Menu(action=kb.NAME), Menu(action=kb.DEVICES)])
async def test_the_buttons_of_a_closed_wizard_are_stale(sockdir, monkeypatch, data):
    async with entry(sockdir) as s:
        await _section(s, monkeypatch)
        dp = _dp(s)
        await _press(s, dp, data)
        assert (await _dialog(s, dp))[1].get(dialog.KEY) is None and bodies(s) == []
        assert [m.text for m in s.tg.sent if m.__api_method__ == "answerCallbackQuery"] == [chat.STALE_MENU]


def test_every_way_into_the_wizard_is_routed():
    assert set(kb.HOSTS) == {roster.NEW, *roster.NEW_FROM.values()} and create.make_router().name
