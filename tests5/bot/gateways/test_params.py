"""«⚙️ Параметры РФ-доступа» над подставным агентом: числа автомата — со слов агента, без самопроверки обвязки; доступ
выключен — одна строка без действий; четыре параметра — выбором слоем из перечня объявления ключа; обновление списков —
один поход наружу на сообщение, исход по ответу (все источники, часть, ни одного), поздний исход — подсветкой строки;
выключение — вопросом, «да» исполняется один раз; отказы службы хоста и неизвестный исход говорит вход.

Цена ошибки: экран пересчитывает порог сам и показывает «5 из 10», когда автомат переключает после четырёх неудач; слой
не предлагает значение, которое настройка принимает; два касания «обновить» дважды ходят наружу; половина источников не
ответила, а всплывашка говорит «обновлены»; второе «да» выключает ещё раз, кнопка прежнего сообщения выключает без
вопроса.
"""
from __future__ import annotations

import asyncio
import dataclasses
import threading

import pytest

from awgbot.agent.routing.model import ENABLED, LISTS_HOURS, MIN_AVAIL, PROBE_SECONDS, WINDOW, Lists, Source
from awgbot.bot import errors
from awgbot.bot.callbacks import SetCB
from awgbot.bot.keyboards.gateways import params as keys
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.keyboards.settings import terms as sections
from awgbot.render import chat
from awgbot.render.gateways import params as words
from awgbot.render.textfmt.atoms import Toast
from tests5.bot._agent import until
from tests5.bot.gateways._stand import AT, WORKING, stand
from tests5.bot.profiles import _card
from tests5.bot.settings._stand import FEEDS, MONITOR

OPEN = SetCB(sec=kb.PARAMS)
ON = {ENABLED.key: "true"}
REFRESH, ASK, YES = (kb.do(kb.PARAMS, key).pack() for key in (keys.LISTS, keys.OFF, keys.OFF_YES))
CANCEL = f"x:{keys.KIND}:0"
PARAMS = (PROBE_SECONDS, WINDOW, MIN_AVAIL, LISTS_HOURS)
STALE = (chat.STALE_MENU, False)                 # кнопку не разобрал ни один экран: главная новым сообщением
SILENT = {"via": "core", "op": "route.sets_put", "code": "failed", "why": "", "detail": ""}


def _lists(count: int, *bad: str | None) -> Lists:
    return Lists(count=count, updated_at=AT, sources=[Source(url=u, count=count, bad=b) for u, b in zip(FEEDS, bad)])


def _datas(h) -> list[str]:
    return _card.datas(h.shown)


def _slow(answer: object) -> tuple[threading.Event, threading.Event, object]:
    """Действие, которое ждёт отмашки теста: `entered` — поход начался, `release` — отпустить."""
    entered, release = threading.Event(), threading.Event()

    def refresh():
        entered.set()
        assert release.wait(10)
        return answer
    return entered, release, refresh


async def test_the_automaton_numbers_are_the_agents_and_the_screen_reads_once(sockdir):
    async with stand(sockdir, **ON, **{MIN_AVAIL.key: "50"}) as h:
        rt = h.modules["routing"]
        rt.reset("monitor").answer("monitor", dataclasses.replace(MONITOR, window=12, need=4))
        await h.press(OPEN)
        assert words.limit(50, 4, 12) in h.shown and words.checks(12) in h.shown and words.NEVER in h.shown
        assert len(rt.calls_of("monitor")) == len(rt.calls_of("lists")) == 1 and rt.calls_of("engine") == []
        assert all(sections.choice(kb.PARAMS, s).pack() in _datas(h) for s in PARAMS)
        assert REFRESH in _datas(h) and ASK in _datas(h)


async def test_a_zero_period_gets_no_sentence_of_its_own(sockdir):
    async with stand(sockdir, **ON) as h:
        h.modules["routing"].reset("monitor").answer("monitor", dataclasses.replace(MONITOR, idle_probe=0, standby_probe=0))
        await h.press(OPEN)
        full, short = (words.note(5, 600, idle, idle, 2).split("\n") for idle in (300, 0))
        assert all(line in h.shown for line in short) and full[1] not in h.shown and len(short) == len(full) - 1


async def test_access_switched_off_is_one_line_without_actions(sockdir):
    async with stand(sockdir) as h:
        await h.press(OPEN)
        assert words.OFF_LINE in h.shown
        assert not [d for d in _datas(h) if d.startswith(f"set:{kb.PARAMS}:")], "менять нечего — и кнопок нет"


@pytest.mark.parametrize("setting", PARAMS, ids=[s.key for s in PARAMS])
async def test_the_layer_offers_every_declared_value_and_writes_the_chosen(sockdir, setting):
    async with stand(sockdir, **ON) as h:
        await h.press(OPEN)
        await h.press(SetCB(sec=kb.PARAMS, act="pick", key=setting.key))
        offered = [sections.choice(kb.PARAMS, setting, str(c)).pack() for c in setting.limits.choices]
        assert all(one in _datas(h) for one in offered) and CANCEL in _datas(h) and h.written == []
        await h.press(offered[0])
        said, alert = h.answers[-1]
        assert h.written == [(setting.key, str(setting.limits.choices[0]))] and not alert
        assert said.startswith(dict(zip(PARAMS, (words.PROBE, words.WINDOW, words.LIMIT, words.LISTS_EVERY)))[setting])
        assert CANCEL not in _datas(h), "слой закрыт: раздел заново"


@pytest.mark.parametrize("data,said", [(f"set:{kb.PARAMS}:cycle:{PROBE_SECONDS.key}:", STALE),
                                       (SetCB(sec=kb.PARAMS, act="pick", key=WINDOW.key, val="7").pack(), (Toast.stale, True)),
                                       ("set:rt:do:lists_refresh:", STALE), (YES, STALE)])
async def test_a_button_of_an_older_message_does_nothing(sockdir, data, said):
    async with stand(sockdir, **ON) as h:
        await h.press(data)
        rt = h.modules["routing"]
        assert h.answers == [said] and h.written == [] and rt.calls_of("lists_refresh") == rt.calls_of("enabled_put") == []


@pytest.mark.parametrize("bad,said", [((None, None), words.refreshed(7)), (("down", None), words.refreshed_partly(7, 1, 2)),
                                      (("gone", "empty"), words.NOT_REFRESHED)], ids=["all", "part", "none"])
async def test_the_refresh_says_what_the_agent_answered(sockdir, bad, said):
    async with stand(sockdir, **ON) as h:
        h.modules["routing"].answer("lists_refresh", _lists(7, *bad))
        await h.press(OPEN)
        await h.press(REFRESH)
        assert h.answers[-1] == (said, bad != (None, None))


async def test_a_second_press_while_the_refresh_goes_out_does_not_go_again(sockdir):
    entered, release, slow = _slow(_lists(7, None, None))
    async with stand(sockdir, **ON) as h:
        rt = h.modules["routing"]
        rt.answer_with("lists_refresh", slow)
        await h.press(OPEN)
        first = asyncio.create_task(h.press(REFRESH))
        await until(entered.is_set)
        await h.press(REFRESH)
        release.set()
        await first
        assert len(rt.calls_of("lists_refresh")) == 1 and h.answers[-1] == (words.refreshed(7), False)


async def test_a_refresh_that_outlives_the_answer_marks_the_lists_row(sockdir, monkeypatch):
    entered, release, slow = _slow(_lists(7, None, None))
    async with stand(sockdir, **ON) as h:
        h.modules["routing"].answer_with("lists_refresh", slow)
        await h.press(OPEN)

        async def ring(_seconds):
            await until(entered.is_set)
        monkeypatch.setattr(h.s.gate, "_wait", ring)
        pressed = asyncio.create_task(h.press(REFRESH))
        await until(lambda: (chat.WORKING, False) in h.answers)
        release.set()
        await pressed
        assert h.shown.partition(words.LISTS)[2].startswith('</td><td align="right"><mark>')


@pytest.mark.parametrize("name,data,kind", [("unavailable", SILENT, "host"), ("timeout", {}, "timeout")])
async def test_a_refused_refresh_is_said_by_the_entry_and_can_be_pressed_again(sockdir, name, data, kind):
    async with stand(sockdir, **ON) as h:
        rt = h.modules["routing"]
        rt.refuse("lists_refresh", name, data).answer("lists_refresh", _lists(7, None, None))
        await h.press(OPEN)
        before = h.shown
        await h.press(REFRESH)
        assert h.answers[-1] == (errors.toast(kind), True) and h.shown == before
        await h.press(REFRESH)
        assert len(rt.calls_of("lists_refresh")) == 2 and h.answers[-1] == (words.refreshed(7), False)


async def test_switching_off_asks_first_and_a_double_yes_switches_off_once(sockdir):
    entered, release, slow = _slow(dataclasses.replace(WORKING, enabled=False))
    async with stand(sockdir, **ON) as h:
        rt = h.modules["routing"]
        rt.reset("enabled_put").answer_with("enabled_put", lambda on: slow())
        await h.press(OPEN)
        await h.press(ASK)
        assert YES in _datas(h) and CANCEL in _datas(h) and rt.calls_of("enabled_put") == []
        first = asyncio.create_task(h.press(YES))
        await until(entered.is_set)
        second = asyncio.create_task(h.press(YES))
        await until(lambda: second.done() or len(rt.calls_of("enabled_put")) > 1)
        release.set()
        await asyncio.gather(first, second)
        assert [dict(c) for c in rt.calls_of("enabled_put")] == [{"on": False}], "второе «да» — без второго вызова"
        assert h.answers[-1] == (words.OFF_DONE, False)


async def test_a_refused_switch_off_leaves_the_question_alive(sockdir):
    async with stand(sockdir, **ON) as h:
        rt = h.modules["routing"]
        rt.reset("enabled_put").refuse("enabled_put", "unavailable", SILENT).answer("enabled_put", dataclasses.replace(WORKING, enabled=False))
        await h.press(OPEN)
        await h.press(ASK)
        await h.press(YES)
        assert h.answers[-1] == (errors.toast("host"), True)
        await h.press(YES)
        assert len(rt.calls_of("enabled_put")) == 2 and h.answers[-1] == (words.OFF_DONE, False)
