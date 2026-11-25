"""Слова бота резерва гостевому экземпляру (`GuestSide`): каждое доходит до исполнителя гостя тем же значением и
тем же типом."""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.agent.reserve.guest.ctl import forms

from ._make import (A1, A2, HOSTED, TIMING, W_JACK, W_JCACK, W_JCNT, W_JEV, W_JNEED, W_JSTALE, W_JTAIL, W_JTAIL_OK,
                    W_RELEASED, link, norm, pump_quiet)

CASES: list[tuple[str, dict[str, Any], dict[str, Any]]] = [
    ("state", {"s": HOSTED}, {"s": HOSTED}),
    ("tg", {"go": True, "foreign": False}, {"go": True, "foreign": False}),
    ("tg", {"go": False, "foreign": True}, {"go": False, "foreign": True}),
    ("take_tg", {}, {}),
    ("tg_retake", {}, {}),
    ("blocks", {"addrs": [A1, A2]}, {"addrs": [A1, A2]}),
    ("blocks", {"addrs": []}, {"addrs": []}),
    ("quorum", {"l": "gw1", "members": ["gw1", "gw2", "srv"], "timing": TIMING, "port": 8790, "active": True},
     {"l": "gw1", "members": ["gw1", "gw2", "srv"], "timing": TIMING, "port": 8790, "active": True}),
    ("quorum", {"l": "gw1", "members": ["gw1", "gw2", "srv"], "timing": TIMING, "port": 8790, "active": False},
     {"l": "gw1", "members": ["gw1", "gw2", "srv"], "timing": TIMING, "port": 8790, "active": False}),
    ("takeover", {}, {"rearm": False}),
    ("takeover", {"rearm": True}, {"rearm": True}),
    ("jrn", {"word": W_JEV}, {"word": W_JEV}),
    ("jrn", {"word": W_JCNT}, {"word": W_JCNT}),
    ("jrn", {"word": W_JACK}, {"word": W_JACK}),
    ("jrn", {"word": W_JNEED}, {"word": W_JNEED}),
    ("jrn", {"word": W_JSTALE}, {"word": W_JSTALE}),
    ("jrn", {"word": W_JCACK}, {"word": W_JCACK}),
    ("jrn", {"word": W_JTAIL}, {"word": W_JTAIL}),
    ("jrn", {"word": W_JTAIL_OK}, {"word": W_JTAIL_OK}),
    ("jrn", {"word": W_RELEASED}, {"word": W_RELEASED}),
    ("stop", {}, {}),
]


@pytest.mark.parametrize(("op", "args", "want"), CASES, ids=[f"{c[0]}-{i}" for i, c in enumerate(CASES)])
def test_every_word_of_the_reserve_bot_reaches_the_guest_as_sent(op: str, args: dict[str, Any],
                                                                 want: dict[str, Any]) -> None:
    """Цена ошибки: гость не получает `stop` (возврат не начинается), `takeover{rearm}` («✍️ Вернуть запись гостю»
    молча не работает), `tg{go}` (вебхук не ставится, бот основы молчит) или `jstale` с границей (гость пишет поверх
    держателя большей эпохи)."""
    ln = link()
    getattr(ln.to_guest, op)(**args)
    ln.pump_guest()
    assert len(ln.guest.calls) == 1, f"слово {op!r} не дошло до гостя ровно один раз: {ln.guest.ops()}"
    got_op, got = ln.guest.calls[0]
    assert got_op == op, f"дошло другое слово: {got_op!r} вместо {op!r}"
    assert norm(got) == norm(want), f"аргументы {op!r} изменились по дороге: {got!r}"
    assert ln.host.calls == [], "слово бота резерва исполнено и у самого бота резерва"


def test_the_hosted_state_arrives_whole_with_the_nested_primary_and_the_pult_hold() -> None:
    """Цена ошибки: гость получает состояние без `tg_hold` или с плоской основой — ставит вебхук, пока Telegram
    у пульта основы (два бота отвечают одним токеном), или показывает пользователям не тот рычаг возврата."""
    ln = link()
    ln.to_guest.state(s=HOSTED)
    ln.pump_guest()
    s = ln.guest.calls[0][1]["s"]
    assert type(s) is type(HOSTED), f"состояние пришло не типом HostedState: {type(s).__name__}"
    assert type(s.primary) is type(HOSTED.primary), "основа пришла не типом PrimaryState"
    assert s == HOSTED, f"состояние изменилось по дороге: {s!r}"


def test_the_quorum_timing_arrives_as_its_digits_type() -> None:
    """Цена ошибки: цифры кворума приходят словарём или с потерянным полем — лидер линии основы у гостя считает
    сроки по умолчаниям, и связка «лидер останавливается раньше, чем кандидат начинает» ломается."""
    ln = link()
    ln.to_guest.quorum(l="gw1", members=["gw1"], timing=TIMING, port=8790, active=True)
    ln.pump_guest()
    timing = ln.guest.calls[0][1]["timing"]
    assert type(timing) is type(TIMING) and timing == TIMING, f"цифры кворума изменились по дороге: {timing!r}"


QUO: dict[str, Any] = {"l": "gw1", "members": ("gw1",), "timing": TIMING, "port": 8790}


def _injected(args: dict[str, Any]) -> Any:
    """Канал, которому слово `quorum` с такими аргументами вброшено строкой мимо конца бота резерва."""
    ln = link()
    ln.guest_conn.inject(forms.pack("quorum", args))
    pump_quiet(ln.pump_guest)
    return ln


def test_the_quorum_word_without_the_switch_is_not_executed() -> None:
    """Цена ошибки: слово без признака гость читает как «кворум включён» и остаётся под ограждением, которого при
    выключенном кворуме никто не снимет."""
    assert _injected(QUO).guest.calls == [], "слово без признака исполнено"
    whole = _injected({**QUO, "active": True})
    assert whole.guest.ops() == ["quorum"], "та же строка с признаком до гостя не дошла — вброс теста негоден"


def test_the_quorum_switch_that_is_a_number_is_not_executed() -> None:
    """Цена ошибки: единица вместо признака проходит как «включён» — форма слова перестаёт быть договором."""
    assert _injected({**QUO, "active": 1}).guest.calls == []


def test_the_switched_off_quorum_arrives_as_false() -> None:
    """Цена ошибки: «выключен» по дороге становится пустым значением или нулём, и гость считает слово негодным."""
    ln = link()
    ln.to_guest.quorum(l="gw1", members=["gw1"], timing=TIMING, port=8790, active=False)
    ln.pump_guest()
    got = ln.guest.calls[0][1]["active"]
    assert got is False and type(got) is bool, f"признак изменился по дороге: {got!r}"
