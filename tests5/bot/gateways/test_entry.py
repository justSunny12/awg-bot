"""Ввод значения шлюза — одни правила на все экраны, на пробном поле: приглашение слоем на своём экране, введённое уходит
агенту один раз, причина отказа — над живым вводом, принятое частью — подсвечено, а не принятое названо; исход неизвестен —
ввод закрыт; шлюз сняли, пока вводили, — список шлюзов.

Цена ошибки: адрес, который человек считает добавленным, не добавлен и об этом не сказано; оборванная связь со шлюзом
выглядит отказом, и повтор пишет второй раз; значение уходит не тому шлюзу.
"""
from __future__ import annotations

import asyncio
import threading

import pytest

from awgbot.agent.slots.model import NO_SLOT
from awgbot.bot import screens
from awgbot.bot.callbacks import GwSlotCB
from awgbot.bot.gateways import entry
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.middleware import ADMIN
from awgbot.bot.settings import section
from awgbot.proto.errors import RemoteError
from awgbot.render import chat
from awgbot.render.gateways import terms as words
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import Toast
from tests5.bot.gateways._stand import ORION, VEGA, stand
from tests5.bot._entry import sent_texts

KIND, NAME, ROW = "gw_probe", "probe_value", "проба"
ASK = (rich.para("probe-ask"),)
OPEN = GwSlotCB(action=NAME, slot=2)
WRITTEN: list[tuple[int, str]] = []


@pytest.fixture(autouse=True)
def probe(monkeypatch):
    """Поле на пробном экране: пишет в память; `script` — чем ответит запись вместо удачи."""
    monkeypatch.setattr(entry, "_ENTRIES", {})
    monkeypatch.setattr(screens, "_BUILDERS", dict(screens._BUILDERS))
    WRITTEN.clear()
    script: list[object] = []

    async def seen(link, slot):
        return await link.of(_api(), "slots").get(slot)

    async def put(_link, slot, got):
        WRITTEN.append((slot, got))
        said = script.pop(0) if script else None
        if isinstance(said, BaseException):
            raise said
        return said

    async def host(ref, **_):
        return rich.facts([(ROW, f"<code>{ref}</code>"), ("другая", "x")]), common.under()

    async def listed(_ref, **_):
        return rich.para("probe-list"), common.under(at_root=True)

    def parse(text):
        if text == "bad":
            raise section.Bad("probe-bad")
        return text
    monkeypatch.setitem(screens._BUILDERS, (kb.LIST_KIND, ADMIN), listed)
    screens.register(KIND, host, role=ADMIN)
    entry.declare(entry.Entry(NAME, KIND, kb.CARD, ROW, seen, lambda s: (rich.para(s.name), *ASK), parse, put,
                              {"taken": "probe-taken"}))
    return script


def _api():
    from awgbot.agent.slots import api
    return api.Api


async def _typed(h, *words_: str) -> None:
    await h.press(OPEN)
    for one in words_:
        await h.say(one)


async def test_the_prompt_is_a_layer_on_the_screen_of_that_gateway_and_the_value_goes_to_it_once(sockdir):
    async with stand(sockdir) as h:
        await h.press(OPEN)
        assert await h.waiting() and VEGA.name in h.shown and ORION.name not in h.shown and "<code>2</code>" in h.shown
        await h.say("value")
        assert WRITTEN == [(2, "value")] and not await h.waiting()
        assert rich.marked(rich.facts([(ROW, "<code>2</code>")]), ROW)[:40] in h.shown and ASK[0] not in h.shown
        await h.say("again")
        assert WRITTEN == [(2, "value")], "ввод закрыт — второе сообщение не пишет"


async def test_a_word_that_does_not_fit_is_not_sent_and_the_prompt_stays(sockdir):
    async with stand(sockdir) as h:
        await _typed(h, "bad")
        assert WRITTEN == [] and await h.waiting() and "probe-bad" in h.shown.lower() and ASK[0] in h.shown


@pytest.mark.parametrize("refusal, said, open_", [
    (section.Bad("probe-again"), "probe-again", True),
    (section.Shut("probe-shut"), "probe-shut", False),
    (RemoteError("failed", {"why": "taken"}, via="agent"), "probe-taken", True),
    (RemoteError("unavailable", {"via": "gateway", "why": "closed"}, via="agent"), chat.TIMED_OUT, False),
    (RemoteError("timeout", {}, via="agent"), chat.TIMED_OUT, False),
], ids=["again", "shut", "words", "link-lost", "timeout"])
async def test_a_refused_write_says_why_and_closes_the_input_only_when_a_repeat_is_useless_or_unsafe(sockdir, probe, refusal, said,
                                                                                                    open_):
    probe.append(refusal)
    async with stand(sockdir) as h:
        await _typed(h, "value")
        assert said.lower() in h.shown.lower() and (ASK[0] in h.shown) is open_ and await h.waiting() is open_


async def test_no_link_to_the_gateway_leaves_the_input_open(sockdir, probe):
    probe.append(RemoteError("unavailable", {"via": "gateway", "why": "offline"}, via="agent"))
    async with stand(sockdir) as h:
        await _typed(h, "value")
        assert await h.waiting() and any(chat.GATEWAY_SILENT in t for t in sent_texts(h.s.tg))
        await h.say("value")
        assert WRITTEN == [(2, "value")] * 2 and not await h.waiting()


@pytest.mark.parametrize("n", [words.SHOWN, words.SHOWN + 2])
async def test_what_was_taken_is_marked_and_what_was_not_is_named(sockdir, probe, n):
    rows = [f"<code>w{i}</code> — нет" for i in range(n)]
    probe.append(section.Partly(words.NOT_ADDED, rows, title="probe-title", marks=ROW))
    async with stand(sockdir) as h:
        await _typed(h, "value")
        shown = h.shown
        assert await h.waiting() and ASK[0] in shown and all(r in shown for r in rows[:words.SHOWN])
        assert rows[-1] in shown or n > words.SHOWN
        assert (words.rest(n) in shown) is (n > words.SHOWN)
        assert rich.marked(rich.facts([(ROW, "<code>2</code>")]), ROW)[:40] in shown


async def test_a_removed_gateway_ends_the_input_on_the_list(sockdir, probe):
    probe.append(RemoteError("failed", {"why": NO_SLOT}, via="agent"))
    async with stand(sockdir) as h:
        await _typed(h, "value")
        assert not await h.waiting() and "probe-list" in h.shown and Toast.no_slot in h.shown


async def test_a_removed_gateway_opens_the_list_instead_of_the_prompt(sockdir):
    async with stand(sockdir) as h:
        h.modules["slots"].reset("get").refuse("get", "failed", {"why": NO_SLOT})
        await h.press(OPEN)
        assert h.answers == [(Toast.no_slot, True)] and "probe-list" in h.shown and not await h.waiting()


async def test_two_messages_at_once_write_once(sockdir, monkeypatch):
    began, go = threading.Event(), asyncio.Event()

    async def slow(_link, slot, got):
        WRITTEN.append((slot, got))
        began.set()
        await go.wait()
    held = entry.of(NAME)
    monkeypatch.setitem(entry._ENTRIES, NAME, entry.Entry(held.name, held.kind, held.back, held.row, held.seen, held.ask,
                                                          held.parse, slow))
    async with stand(sockdir) as h:
        await h.press(OPEN)
        first = asyncio.ensure_future(h.say("one"))
        await asyncio.to_thread(began.wait, 5)
        await h.say("two")
        go.set()
        await first
        assert WRITTEN == [(2, "one")]


def test_a_reading_without_an_answer_is_unknown_and_a_removed_gateway_is_not():
    away = [RemoteError("unavailable", {"via": "gateway", "why": w}, via="agent") 
            for w in ("offline", "line", "denied", "closed", "timeout")]
    away.append(RemoteError("unavailable", {"via": "core", "code": "failed"}, via="agent"))
    away.append(RemoteError("limit", {"why": "line"}, via="agent"))
    assert [common.far(e) for e in away] == [None] * len(away) and common.far(7) == 7
    for e in (RemoteError("failed", {"why": NO_SLOT}, via="agent"), RemoteError("internal", {}, via="agent"),
              RemoteError("unavailable", {"via": "gateway", "why": NO_SLOT}, via="agent")):
        with pytest.raises(RemoteError):
            common.far(e)
