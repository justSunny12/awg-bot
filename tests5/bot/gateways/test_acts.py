"""«🚀 Развернуть» и «▶️ Переключить трафик на …?» над подставным агентом.

Развернуть: нажатие отвечено сразу, ход — своим сообщением под меню, исход события правит то же сообщение, пришёл ли он
раньше ответа или позже; после ответа меню — список шлюзов; отказ — словами в том же сообщении; исход неизвестен —
ожидание остаётся, и поздний исход ложится туда же; второе касание, пока первое идёт, второго сообщения не заводит.
Переключить: вопрос слоем над тем экраном, откуда спросили, туда же «Отмена» и исход; уже активный и шлюз другой линии —
окно без вопроса; молчащий шлюз — вопрос опасный, с давностью, а «ещё не мерился» молчанием не считается; несущего трафик
нет — о резерве ни слова; «да» исполняется один раз, без вопроса — устаревшая кнопка; отказы — словами на экране, откуда
спросили; оборванная связь — исход неизвестен; снятый шлюз — список шлюзов.

Цена ошибки: администратор жмёт «Развернуть» дважды и получает два хода, один из которых висит «разворачиваю» навсегда;
исход пришёл раньше ответа и лёг вторым сообщением; переключает трафик на молчащий шлюз, не видя предупреждения, или
дважды подряд; «не вышло» после оборванной связи, хотя трафик уже переложен; имя шлюза от человека ломает разметку.
"""
from __future__ import annotations

import asyncio
import dataclasses
import threading

import pytest

from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import Active, Deploy, SlotHealth
from awgbot.agent.slots.model import NO_SLOT
from awgbot.bot import errors, live, screens
from awgbot.bot.callbacks import CancelCB, SetCB
from awgbot.bot.events.compose import Note
from awgbot.bot.handlers.admin.gateways import provision
from awgbot.bot.keyboards.gateways import switch as keys
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.place import Place
from awgbot.bot.store import live as records
from awgbot.bot.store import meta
from awgbot.bot.tg import pace as tg_pace
from awgbot.proto import events as ev
from awgbot.render import chat
from awgbot.render.gateways import card as card_words
from awgbot.render.gateways import listing as list_words
from awgbot.render.gateways import provision as words
from awgbot.render.gateways import switch as sw
from awgbot.render.gateways import terms
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import Toast, fail, toast_cap
from tests5.bot._agent import until
from tests5.bot.events._kit import event
from tests5.bot.gateways import test_card as card
from tests5.bot.gateways._stand import AT, ORION, UID, VEGA, WORKING, stand
from tests5.bot.profiles._card import body, datas

NOTE_MID = 900                                   # сообщение хода — первое новое сообщение стенда
DEPLOYING = dataclasses.replace(WORKING, provisioned=False, awake=False, working=False, why="provisioning",
                                deploy=Deploy("running", AT, None, None, None, None, None, None, ""))
SERVED = {"routing": (routing_api.Api, ("provision", "switch"))}
ANSWERS = {"routing": {"provision": DEPLOYING, "switch": None}}
PROV = {"routing": {"engine": DEPLOYING}}           # список шлюзов после принятого развёртывания
GO = SetCB(sec=kb.ROOT, act="do", key=kb.PROVISION)
HOST_SILENT = {"via": "core", "op": "route.provision", "code": "failed", "why": "", "detail": ""}
STALE = (chat.STALE_MENU, False)


def _on(sockdir, *, more: dict | None = None, **answers):
    """Стенд; `answers` — модуль → {операция: ответ} поверх здешних, `more` — модули сверх (карточка)."""
    served = {**SERVED, **(more or {})}
    said = {n: {**ANSWERS.get(n, {}), **(card.ANSWERS.get(n, {}) if more else {}), **answers.get(n, {})}
            for n in dict.fromkeys((*ANSWERS, *(card.ANSWERS if more else {}), *answers))}
    return stand(sockdir, served=served, answers=said)


def _slow(answer: object) -> tuple[threading.Event, threading.Event, object]:
    """Ответ, который ждёт отмашки теста: `entered` — вызов пришёл, `release` — отпустить."""
    entered, release = threading.Event(), threading.Event()

    def run(**_):
        entered.set()
        assert release.wait(10)
        return answer
    return entered, release, run


def _edits(h, mid: int = NOTE_MID) -> list[str]:
    return [body(m) for m in h.s.tg.sent if getattr(m, "message_id", None) == mid and m.__api_method__ == "editMessageText"]


def _sent(h) -> list[str]:
    return [m.text for m in h.s.tg.sent if m.__api_method__ == "sendMessage"]


async def _outcome(h, variant: str) -> None:
    """Исход развёртывания строкой очереди с ключом живого сообщения — как его доставляет показ событий."""
    one = dataclasses.replace(event(ev.evt_regionalRouting_provision, variant, fields={}), live=provision.KEY, live_end=True)
    await live.deliver(h.s.link, h.s.bot, h.s.db, Place(UID), one, Note(f"tpl-{variant}", None, True),
                       pace=tg_pace.of(h.s.bot))


def _routing(h):
    return h.modules["routing"]


# ── «🚀 Развернуть» ──────────────────────────────────────────────────────────
async def test_the_press_is_answered_at_once_and_the_outcome_edits_the_progress(sockdir):
    entered, release, slow = _slow(DEPLOYING)
    async with _on(sockdir, **PROV) as h:
        _routing(h).reset("provision").answer_with("provision", slow)
        pressed = asyncio.create_task(h.press(GO))
        await until(entered.is_set)
        assert h.answers == [("", False)] and _sent(h) == [words.GOING]
        release.set()
        await pressed
        assert await h.s.db.run(records.of, provision.KEY, UID) == NOTE_MID
        assert list_words.DEPLOYING in h.shown and GO.pack() not in datas(h.shown), "меню — список, кнопки больше нет"
        await _outcome(h, "done")
        assert _edits(h)[-1] == "tpl-done" and _sent(h) == [words.GOING]
        assert await h.s.db.run(records.of, provision.KEY, UID) is None


async def test_an_outcome_before_the_answer_lands_in_the_same_message(sockdir):
    entered, release, slow = _slow(DEPLOYING)
    async with _on(sockdir, **PROV) as h:
        _routing(h).reset("provision").answer_with("provision", slow)
        pressed = asyncio.create_task(h.press(GO))
        await until(entered.is_set)
        await _outcome(h, "failed")
        release.set()
        await pressed
        assert _edits(h) == ["tpl-failed"] and _sent(h) == [words.GOING]
        assert await h.s.db.run(records.of, provision.KEY, UID) is None, "закрытый ход записи не заводит"


async def test_the_list_after_an_outcome_before_the_answer_already_has_the_tab(sockdir):
    """Исход пришёл раньше ответа: хранилище о вкладке знает, а данные нажатия взяты до него."""
    entered, release, slow = _slow(DEPLOYING)
    async with _on(sockdir, slots={"list": []}, routing={"engine": WORKING}) as h:
        _routing(h).reset("provision").answer_with("provision", slow)
        pressed = asyncio.create_task(h.press(GO))
        await until(entered.is_set)
        assert await h.s.db.run(meta.gateways) is False
        await h.s.db.run(meta.set_gateways, True)          # сверка по событию исхода
        release.set()
        await pressed
        assert h.shown.startswith(rich.path(*kb.path(True)))


async def test_a_second_tap_while_the_first_runs_brings_no_second_message(sockdir):
    entered, release, slow = _slow(DEPLOYING)
    async with _on(sockdir, **PROV) as h:
        _routing(h).reset("provision").answer_with("provision", slow)
        first = asyncio.create_task(h.press(GO))
        await until(entered.is_set)
        await h.press(GO)
        assert h.answers[-1] == (toast_cap(words.BUSY), True)
        release.set()
        await first
        assert len(_routing(h).calls_of("provision")) == 1 and _sent(h) == [words.GOING]


@pytest.mark.parametrize("refusal, said", [
    (("busy", {"why": "job", "kind": "routeprov"}), fail(words.BUSY)),
    (("unavailable", HOST_SILENT), errors.line("host")),
], ids=["deploying", "host"])
async def test_a_refusal_is_said_in_the_progress_and_the_outcome_is_a_notice(sockdir, refusal, said):
    async with _on(sockdir, **PROV) as h:
        _routing(h).reset("provision").refuse("provision", *refusal)
        await h.press(GO)
        assert _edits(h) == [said] and list_words.DEPLOYING in h.shown
        assert await h.s.db.run(records.of, provision.KEY, UID) is None
        await _outcome(h, "done")
        assert _sent(h) == [words.GOING, "tpl-done"], "ожидание снято: исход — новым сообщением"


async def test_an_unknown_outcome_keeps_waiting_and_the_late_outcome_lands_there(sockdir):
    async with _on(sockdir, **PROV) as h:
        _routing(h).reset("provision").refuse("provision", "timeout", {})
        await h.press(GO)
        assert _edits(h) == [errors.line("timeout")]
        await _outcome(h, "done")
        assert _edits(h)[-1] == "tpl-done" and _sent(h) == [words.GOING]


# ── «▶️ Переключить трафик на …?» ────────────────────────────────────────────
def _ask(slot: int, val: str = kb.FROM_LIST):
    return kb.at(kb.SWITCH_ASK, slot, val)


def _yes(slot: int, val: str = kb.FROM_LIST):
    return kb.at(keys.YES, slot, val)


def _health(slot: int, standing: str, bad_for: int = 0) -> SlotHealth:
    return SlotHealth(slot=slot, standing=standing, verdict="down" if standing == "dead" else None, bad_for=bad_for,
                      down_since=None, up_streak=0)


VEGA_NAME, ORION_NAME = terms.name(VEGA.id, VEGA.name, VEGA.label), terms.name(ORION.id, ORION.name)


async def test_the_question_from_the_list_stands_over_the_list_and_cancels_back_to_it(sockdir):
    async with _on(sockdir) as h:
        await h.press(_ask(VEGA.id))
        shown = h.shown
        assert sw.ask(VEGA_NAME, ORION_NAME, False, 0)[1] in shown and list_words.WORKING in shown
        assert datas(shown)[-2:] == [_yes(VEGA.id).pack(), CancelCB(kind=kb.LIST_KIND, ref=0).pack()]
        assert _routing(h).calls_of("switch") == []
        await h.press(CancelCB(kind=kb.LIST_KIND, ref=0))
        assert _yes(VEGA.id).pack() not in datas(h.shown) and _ask(VEGA.id).pack() in datas(h.shown)


async def test_the_question_from_the_card_stands_over_the_card_and_the_outcome_is_the_card(sockdir):
    async with _on(sockdir, more=card.SERVED) as h:
        await h.press(_ask(VEGA.id, ""))
        assert CancelCB(kind=kb.CARD_KIND, ref=VEGA.id).pack() in datas(h.shown)
        await h.press(_yes(VEGA.id, ""))
        assert _routing(h).calls_of("switch") == [{"slot": VEGA.id}]
        assert h.answers[-1] == (sw.switched(VEGA_NAME), False) and card_words.LINK in h.shown


async def test_yes_switches_once_and_the_list_is_shown_with_the_outcome(sockdir):
    entered, release, slow = _slow(None)
    async with _on(sockdir) as h:
        _routing(h).reset("switch").answer_with("switch", slow)
        await h.press(_ask(VEGA.id))
        first = asyncio.create_task(h.press(_yes(VEGA.id)))
        await until(entered.is_set)
        await h.press(_yes(VEGA.id))
        release.set()
        await first
        assert len(_routing(h).calls_of("switch")) == 1
        assert h.answers[-1] == (sw.switched(VEGA_NAME), False) and list_words.WORKING in h.shown


async def test_a_yes_without_its_question_is_stale(sockdir):
    async with _on(sockdir) as h:
        await h.press(_yes(VEGA.id))
        assert h.answers == [STALE] and _routing(h).calls_of("switch") == []


async def test_the_carrying_gateway_says_so_without_a_question(sockdir):
    async with _on(sockdir) as h:
        await h.press(_ask(ORION.id))
        assert h.answers == [(sw.ALREADY, False)] and _routing(h).calls_of("switch") == []


async def test_a_gateway_of_another_line_is_not_asked_about(sockdir):
    async with _on(sockdir, slots={"list": [ORION, dataclasses.replace(VEGA, usable=False)]}) as h:
        await h.press(_ask(VEGA.id))
        assert h.answers == [(toast_cap(chat.GATEWAY_LINE), True)] and _routing(h).calls_of("switch") == []


async def test_a_silent_gateway_is_asked_about_in_red_with_how_long(sockdir):
    async with _on(sockdir, routing={"slots": [_health(1, "alive"), _health(2, "dead", 600)]}) as h:
        await h.press(_ask(VEGA.id))
        assert sw.ask(VEGA_NAME, ORION_NAME, True, 600)[0] in h.shown
        assert rich.button(sw.SWITCH, _yes(VEGA.id).pack(), "danger") in h.shown


@pytest.mark.parametrize("health", [[_health(1, "alive"), _health(2, "unknown", 600)], [_health(1, "alive")]],
                         ids=["checking", "unmeasured"])
async def test_a_gateway_still_being_checked_is_not_called_silent(sockdir, health):
    async with _on(sockdir, routing={"slots": health}) as h:
        await h.press(_ask(VEGA.id))
        assert sw.ask(VEGA_NAME, ORION_NAME, False, 0)[0] in h.shown
        assert rich.button(sw.SWITCH, _yes(VEGA.id).pack()) in h.shown


async def test_no_carrying_gateway_means_no_word_about_the_standby(sockdir):
    async with _on(sockdir, routing={"active": Active(slot=None, switched_at=None, hold=None)}) as h:
        await h.press(_ask(VEGA.id))
        assert sw.ask(VEGA_NAME, None, False, 0)[1] in h.shown
        assert sw.ask(VEGA_NAME, ORION_NAME, False, 0)[1] not in h.shown


@pytest.mark.parametrize("refusal, said", [
    (("failed", {"why": "line", "slot": 2}), chat.GATEWAY_LINE),
    (("busy", {"why": "switching"}), sw.SWITCHING),
    (("unavailable", {"via": "core", "op": "route.slot_put", "code": "failed", "why": "", "detail": ""}), chat.HOST_SILENT),
    (("timeout", {}), chat.TIMED_OUT),
    (("unavailable", {"why": "closed"}), chat.TIMED_OUT),
], ids=["line", "switching", "host", "timeout", "closed"])
async def test_a_refused_switch_is_said_over_the_screen_it_was_asked_from(sockdir, refusal, said):
    async with _on(sockdir) as h:
        _routing(h).reset("switch").refuse("switch", *refusal)
        await h.press(_ask(VEGA.id))
        await h.press(_yes(VEGA.id))
        assert h.answers[-1] == (toast_cap(said), True) and list_words.WORKING in h.shown
        assert not any(d.startswith("gws:switch_yes") for d in datas(h.shown))
        assert (sw.switched(VEGA_NAME), False) not in h.answers


async def test_a_refusal_stays_in_the_chat_when_no_screen_can_be_drawn(sockdir, monkeypatch):
    async with _on(sockdir) as h:
        _routing(h).reset("switch").refuse("switch", "busy", {"why": "switching"})
        await h.press(_ask(VEGA.id))
        monkeypatch.setattr(screens, "_BUILDERS", {})
        await h.press(_yes(VEGA.id))
        assert h.shown == sw.SWITCHING and h.answers[-1] == (toast_cap(sw.SWITCHING), True)


@pytest.mark.parametrize("at_yes", [False, True], ids=["ask", "yes"])
async def test_a_removed_gateway_opens_the_list(sockdir, at_yes):
    async with _on(sockdir) as h:
        if at_yes:
            await h.press(_ask(VEGA.id))
            _routing(h).reset("switch").refuse("switch", "failed", {"why": NO_SLOT})
        else:
            h.modules["slots"].reset("get").refuse("get", "failed", {"why": NO_SLOT})
        await h.press(_yes(VEGA.id) if at_yes else _ask(VEGA.id))
        assert h.answers[-1] == (Toast.no_slot, True) and list_words.WORKING in h.shown


async def test_names_from_people_are_escaped(sockdir):
    odd = dataclasses.replace(VEGA, name="<b>Вега</b>", label="a&b")
    async with _on(sockdir, slots={"list": [ORION, odd]}) as h:
        await h.press(_ask(VEGA.id))
        assert "&lt;b&gt;Вега&lt;/b&gt; (a&amp;b)" in h.shown and "<b>Вега</b>" not in h.shown
