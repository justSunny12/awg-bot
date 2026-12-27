"""«🔑 Ключи линка» из «🔧 Сервиса»: кому смену предложить (никому — окно, одному — сразу вопрос, нескольким — выбор),
что вопрос говорит о трафике, когда он не открывается вовсе, смена — только из живого вопроса и один раз, оба исхода
начала и каждый отказ словами.

Цена ошибки: смена ключей у шлюза, который несёт трафик, без предупреждения об обрыве; второе касание начинает вторую
смену; «не вышло», когда ключи уже ушли; отказ агента — «внутренняя ошибка» вместо причины.
"""
from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from awgbot.agent.routing.model import Active, SlotHealth
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import (FLEET, INSTALLING, JOINING, LINE, NO_SLOT, REKEY_ACTIVE, I1, Link, Rekey,
                                      RekeyStarted)
from awgbot.bot import errors, screens
from awgbot.bot.callbacks import CancelCB, SetCB
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.keyboards.gateways import rekey as kb
from awgbot.bot.keyboards.gateways import terms as gwkb
from awgbot.bot.middleware import ADMIN as ADMIN_ROLE
from awgbot.render import chat
from awgbot.render.gateways import rekey as words
from awgbot.render.gateways import terms as gw
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import Toast, toast_cap
from tests5.bot.gateways._stand import ORION, VEGA, stand
from tests5.bot.profiles import _card

PICK = kb.at(kb.PICK)
ASK1, ASK2 = kb.at(kb.ASK, 1), kb.at(kb.ASK, 2)
YES1, YES2 = kb.at(kb.YES, 1), kb.at(kb.YES, 2)
IDLE = Rekey(stage="", since=None, print="", auto="", busy=False)
STARTED = RekeyStarted(rekey=replace(IDLE, stage="staged", busy=True), sent=True)
HOST_DOWN = ("unavailable", {"via": "core", "code": "unavailable"})


SINCE = "2026-11-01T09:00:00+00:00"
STAGED = Rekey(stage="staged", since=SINCE, print="", auto="", busy=True)       # ключи ждут шлюз


def _link(slot: int, *, busy: bool = False, rekey: Rekey | None = None) -> Link:
    return Link(slot=slot, iface=f"awg-link-gw{slot}", port=443, cidr="10.99.99.0/30", server_addr="10.99.99.1",
                gateway_addr="10.99.99.2", ok=True, handshake_at=None, ext_ip=None, port_live=None, ping=None,
                ping_failed=False, rekey=rekey or replace(IDLE, busy=busy), i1=I1(state="set", tries=0, next_at=None))


def _alive(*alive: int) -> list[SlotHealth]:
    return [SlotHealth(slot=n, standing="alive" if n in alive else "dead", verdict=None, bad_for=0, down_since=None,
                       up_streak=0, stable=False) for n in (1, 2)]


def _here(sockdir, *, offered=(1, 2), going=(), waits=(), listed=(ORION, VEGA), alive=(1, 2), active=1):
    return stand(sockdir, served={"slots": (slots_api.Api, ("rekey_slots", "links", "rekey", "rekey_cancel", "rekey_state"))},
                 answers={"slots": {"list": list(listed), "rekey_slots": list(offered), "rekey": STARTED,
                                    "rekey_cancel": None, "rekey_state": IDLE,
                                    "links": [_link(int(s.id), busy=int(s.id) in going, rekey=STAGED if int(s.id) in waits else None)
                                              for s in listed]},
                          "routing": {"active": Active(slot=active, switched_at=None, hold=None),
                                      "slots": _alive(*alive)}})


@pytest.fixture(autouse=True)
def gw_list(monkeypatch):
    """Список шлюзов пишет другой экран: здесь — его заглушка, чтобы видеть, что показан именно он."""
    monkeypatch.setattr(screens, "_BUILDERS", dict(screens._BUILDERS))

    async def lst(_ref, **_):
        return rich.para("gw-list"), common.under(at_root=True)
    monkeypatch.setitem(screens._BUILDERS, (gwkb.LIST_KIND, ADMIN_ROLE), lst)


def _datas(h) -> list[str]:
    return _card.datas(h.shown)


def _said(h) -> list[tuple[str, bool]]:
    return [a for a in h.answers if a[0]]


def _rekeys(h) -> list:
    return h.modules["slots"].calls_of("rekey")


# ── выбор ────────────────────────────────────────────────────────────────────
async def test_with_nobody_to_offer_the_button_only_says_so(sockdir):
    async with _here(sockdir, offered=()) as h:
        await h.press(PICK)
        assert _said(h) == [(toast_cap(words.NONE), True)] and _rekeys(h) == []


async def test_one_gateway_is_asked_about_at_once_over_the_service_screen(sockdir):
    async with _here(sockdir, offered=(2,)) as h:
        await h.press(PICK)
        datas = _datas(h)
        assert words.ask(gw.name(2, VEGA.name, VEGA.label), active=False, live=True)[0] in h.shown
        assert YES2.pack() in datas and CancelCB(kind=kb.HOME).pack() in datas and ASK1.pack() not in datas


async def test_several_gateways_are_a_choice_with_the_label_beside_the_name(sockdir):
    async with _here(sockdir) as h:
        await h.press(PICK)
        datas = _datas(h)
        assert ASK1.pack() in datas and ASK2.pack() in datas and YES1.pack() not in datas
        assert VEGA.label in h.shown and f"{VEGA.name} ({VEGA.label})" not in h.shown, "подпись — своей колонкой"
        assert _rekeys(h) == []


async def test_only_the_gateways_offered_are_in_the_choice(sockdir):
    third = replace(VEGA, id=3, name="Сириус", label="")
    async with _here(sockdir, offered=(1, 3), listed=(ORION, VEGA, third)) as h:
        await h.press(PICK)
        datas = _datas(h)
        assert kb.at(kb.ASK, 3).pack() in datas and ASK2.pack() not in datas


# ── вопрос ───────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("slot, alive, cost, advice", [
    (1, (1, 2), words.ACTIVE_COST, True), (1, (1,), words.ACTIVE_COST, False), (2, (1, 2), words.STANDBY_COST, False)],
    ids=["active-live-reserve", "active-reserve-down", "standby"])
async def test_the_question_says_what_becomes_of_the_traffic(sockdir, slot, alive, cost, advice):
    async with _here(sockdir, alive=alive) as h:
        await h.press(kb.at(kb.ASK, slot))
        assert cost in h.shown and (words.ADVICE in h.shown) is advice
        other = words.STANDBY_COST if cost == words.ACTIVE_COST else words.ACTIVE_COST
        assert other not in h.shown
        assert CancelCB(kind=kb.KIND).pack() in _datas(h), "«Отмена» — к выбору, над которым вопрос"


async def test_cancel_returns_the_choice(sockdir):
    async with _here(sockdir) as h:
        await h.press(ASK2)
        await h.press(CancelCB(kind=kb.KIND))
        assert ASK1.pack() in _datas(h) and words.STANDBY_COST not in h.shown


@pytest.mark.parametrize("going, slot, said", [
    ((1,), 1, words.BUSY), ((1,), 2, words.other(gw.name(1, ORION.name))), ((2,), 1, words.other("Вега (дача)"))],
    ids=["this", "other", "other-with-label"])
async def test_a_rekey_under_way_is_said_instead_of_the_question(sockdir, going, slot, said):
    async with _here(sockdir, going=going) as h:
        await h.press(kb.at(kb.ASK, slot))
        assert _said(h) == [(toast_cap(said), True)]
        await h.press(kb.at(kb.YES, slot))
        assert _rekeys(h) == [], "вопрос не открывался — «да» устаревшая"


@pytest.mark.parametrize("listed, offered, said", [
    ((ORION, replace(VEGA, usable=False)), (1,), chat.GATEWAY_LINE), ((ORION, VEGA), (1,), common.NO_DEVICE)],
    ids=["other-line", "no-device"])
async def test_a_gateway_that_cannot_take_keys_is_not_asked_about(sockdir, listed, offered, said):
    async with _here(sockdir, listed=listed, offered=offered) as h:
        await h.press(ASK2)
        assert _said(h) == [(toast_cap(said), True)]


async def test_a_removed_gateway_opens_the_list(sockdir):
    async with _here(sockdir) as h:
        h.modules["slots"].reset("get").refuse("get", "failed", {"why": NO_SLOT})
        await h.press(ASK2)
        assert h.answers == [(Toast.no_slot, True)] and "gw-list" in h.shown


async def test_a_button_without_a_slot_is_stale(sockdir):
    async with _here(sockdir) as h:
        await h.press(SetCB(sec=kb.SEC, act="do", key=kb.ASK, val="x"))
        assert any(chat.STALE_MENU in a for a, _ in h.answers)


async def test_foreign_strings_are_escaped(sockdir):
    odd = replace(VEGA, name="<b>Вега</b> & Co", label="<i>дача</i>")
    async with _here(sockdir, listed=(ORION, odd)) as h:
        await h.press(PICK)
        assert "<b>Вега</b>" not in h.shown and "&lt;b&gt;Вега&lt;/b&gt; &amp; Co" in h.shown and "<i>дача</i>" not in h.shown
        await h.press(ASK2)
        assert "<b>Вега</b>" not in h.shown and "&lt;i&gt;дача&lt;/i&gt;" in h.shown


# ── смена ────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("sent, said", [(True, words.SENT), (False, words.WAITING)], ids=["sent", "waiting"])
async def test_the_rekey_starts_once_and_ends_on_the_service_screen(sockdir, sent, said):
    async with _here(sockdir) as h:
        h.modules["slots"].reset("rekey").answer("rekey", replace(STARTED, sent=sent))
        await h.press(ASK2)
        await h.press(YES2)
        assert (said, False) in h.answers and YES2.pack() not in _datas(h)
        await h.press(YES2)
        assert _rekeys(h) == [{"slot": 2}], "второе касание — устаревшая кнопка"
        assert any(chat.STALE_MENU in a for a, _ in h.answers)


async def test_two_taps_at_once_start_one_rekey(sockdir):
    """Касания разбираются параллельно: второе приходит, пока первое ждёт агента."""
    async with _here(sockdir) as h:
        await h.press(ASK2)
        await asyncio.gather(h.press(YES2), h.press(YES2))
        assert _rekeys(h) == [{"slot": 2}]


async def test_yes_without_an_open_question_is_stale(sockdir):
    async with _here(sockdir) as h:
        await h.press(YES1)
        assert _rekeys(h) == [] and any(chat.STALE_MENU in a for a, _ in h.answers)


async def test_yes_of_another_gateway_s_question_is_stale(sockdir):
    async with _here(sockdir) as h:
        await h.press(ASK2)
        await h.press(YES1)
        assert _rekeys(h) == []


@pytest.mark.parametrize("refusal, said", [
    (("failed", {"why": REKEY_ACTIVE, "slot": 2}), words.BUSY),
    (("failed", {"why": REKEY_ACTIVE, "slot": 1}), words.other(gw.name(1, ORION.name))),
    (("failed", {"why": LINE, "need": "5.0.0"}), chat.GATEWAY_LINE),
    (("busy", {"why": JOINING, "slot": 2}), words.HELD[JOINING]),
    (("busy", {"why": FLEET}), words.HELD[FLEET]),
    (("busy", {"why": INSTALLING}), words.HELD[INSTALLING]),
    (HOST_DOWN, words.not_issued(chat.HOST_SILENT)),
    (("timeout", {}), chat.TIMED_OUT),
], ids=["this", "other", "line", "joining", "fleet", "installing", "host", "unsure"])
async def test_a_refused_rekey_is_said_on_the_screen_under_the_question(sockdir, refusal, said):
    async with _here(sockdir) as h:
        h.modules["slots"].reset("rekey").refuse("rekey", *refusal)
        await h.press(ASK2)
        await h.press(YES2)
        assert _said(h)[-1] == (toast_cap(said), True)
        assert ASK1.pack() in _datas(h), "экран под вопросом — выбор"
        await h.press(YES2)
        assert len(_rekeys(h)) == 1, "вопрос закрыт: повтор — заново"


async def test_a_gateway_removed_before_yes_opens_the_list(sockdir):
    async with _here(sockdir) as h:
        h.modules["slots"].reset("rekey").refuse("rekey", "failed", {"why": NO_SLOT})
        await h.press(ASK2)
        await h.press(YES2)
        assert _said(h)[-1] == (Toast.no_slot, True) and "gw-list" in h.shown


async def test_a_refusal_without_words_goes_to_the_entry_and_keeps_the_question(sockdir):
    async with _here(sockdir) as h:
        h.modules["slots"].reset("rekey").refuse("rekey", "failed", {"why": "odd"}).answer("rekey", STARTED)
        await h.press(ASK2)
        await h.press(YES2)
        assert _said(h)[-1] == (toast_cap(chat.INTERNAL), True)
        await h.press(YES2)
        assert len(_rekeys(h)) == 2 and (words.SENT, False) in h.answers


# ── отзыв смены, которая ждёт шлюз ───────────────────────────────────────────
RECALL1, RECALL_YES1 = kb.at(kb.RECALL, 1), kb.at(kb.RECALL_YES, 1)
CARD1 = CancelCB(kind=gwkb.CARD_KIND, ref=1)


@pytest.fixture
def card(monkeypatch, gw_list):
    """Карточка шлюза — заглушкой: видно, что исход лёг на неё."""
    async def shown(ref, *, link, clock, **_):
        return rich.para(f"gw-card-{ref}"), common.under()
    monkeypatch.setitem(screens._BUILDERS, (gwkb.CARD_KIND, ADMIN_ROLE), shown)


def _cancels(h) -> list:
    return h.modules["slots"].calls_of("rekey_cancel")


@pytest.mark.parametrize("asked", [1, 2], ids=["own", "of-another"])
async def test_keys_that_wait_for_a_gateway_are_offered_to_be_recalled(sockdir, asked):
    """Смена ждёт выключенный шлюз и держит всё остальное: вместо «уже идёт» — вопрос об отзыве, о том, чья она."""
    async with _here(sockdir, waits=(1,)) as h:
        await h.press(kb.at(kb.ASK, asked))
        datas = _datas(h)
        assert words.RECALL_COST in h.shown and ORION.name in h.shown and _said(h) == []
        assert RECALL_YES1.pack() in datas and CancelCB(kind=kb.KIND).pack() in datas
        assert not {YES1.pack(), YES2.pack()} & set(datas), "вторую смену предложили поверх первой"
        await h.press(RECALL_YES1)
        await h.press(RECALL_YES1)
        assert _cancels(h) == [{"slot": 1}], "второе касание отозвало ещё раз"
        assert (toast_cap(words.RECALLED), False) in _said(h) and ASK1.pack() in _datas(h)


async def test_the_card_asks_and_gets_the_outcome(sockdir, card):
    async with _here(sockdir, waits=(1,)) as h:
        await h.press(RECALL1)
        assert "gw-card-1" in h.shown and {RECALL_YES1.pack(), CARD1.pack()} <= set(_datas(h))
        await h.press(CARD1)
        assert "gw-card-1" in h.shown and RECALL_YES1.pack() not in _datas(h) and _cancels(h) == []
        await h.press(RECALL1)
        await h.press(RECALL_YES1)
        assert _cancels(h) == [{"slot": 1}] and "gw-card-1" in h.shown and RECALL_YES1.pack() not in _datas(h)


async def test_nothing_waits_any_more_is_said_without_a_question(sockdir, card):
    async with _here(sockdir) as h:
        await h.press(RECALL1)
        assert _said(h) == [(toast_cap(words.NOTHING), True)] and "gw-card-1" in h.shown and _cancels(h) == []


async def test_a_recall_that_came_too_late_is_not_a_success(sockdir, card):
    """Сервер перешёл на новые ключи раньше: агент молча ничего не сделал, а «отозвана» было бы неправдой."""
    async with _here(sockdir, waits=(1,)) as h:
        h.modules["slots"].reset("rekey_state").answer("rekey_state", Rekey("switched", SINCE, "", "", True))
        await h.press(RECALL1)
        await h.press(RECALL_YES1)
        assert [t for t, _ in _said(h)] == [toast_cap(words.RECALL_LATE[:1].upper() + words.RECALL_LATE[1:])]


@pytest.mark.parametrize("refusal, said", [
    (HOST_DOWN, words.not_recalled(errors.said("host"))), (("timeout", {}), chat.TIMED_OUT)], ids=["host", "unsure"])
async def test_a_refused_recall_is_said(sockdir, card, refusal, said):
    async with _here(sockdir, waits=(1,)) as h:
        h.modules["slots"].reset("rekey_cancel").refuse("rekey_cancel", *refusal)
        await h.press(RECALL1)
        await h.press(RECALL_YES1)
        assert len(_said(h)) == 1 and said[1:20] in _said(h)[0][0] and _said(h)[0][1] is True


async def test_a_gateway_removed_before_the_recall_opens_the_list(sockdir, card):
    async with _here(sockdir, waits=(1,)) as h:
        await h.press(RECALL1)
        h.modules["slots"].reset("rekey_cancel").refuse("rekey_cancel", "failed", {"why": NO_SLOT})
        await h.press(RECALL_YES1)
        assert "gw-list" in h.shown and any(Toast.no_slot in t for t, _ in _said(h))
