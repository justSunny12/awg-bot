"""I1 линка (событие `evt_gateway_link_i1_missing`): строка I1 интерфейса сервера едет шлюзовой стороне
только сменой ключей; у интерфейса сервера I1 пропал, и линк остался без него — одно событие на сервер. Не было никогда
— молчание: свежий сервер I1 не заводит.

Цена ошибки: I1 уходит мимо смены ключей и рвёт линк; линку дают I1, которого у пользователей нет; об отсутствии
I1 сервер говорит на каждом такте или при каждом слоте; отказ чтения интерфейса сервера принят за «I1 нет» —
ложная тревога.
"""
from __future__ import annotations

import pytest

from .._make import link_name
from ..join._make import I1_LINE, Session, link_steps

MISSING = "evt_gateway_link_i1_missing"


def _missing(w):
    return w.events("slots").of(MISSING)


def test_a_manual_change_carries_the_server_i1_to_the_gateway_side(make):
    w = make(server_i1=I1_LINE)
    w.slot(1)
    w.trail.clear()
    with w.acts():
        w.slots.rekey(1)
    stage = [a for a in w.trail.of("link.slot_rekey") if a["step"] == "stage"]
    assert stage and stage[0].get("i1") == I1_LINE, "I1 сервера не поехал шлюзовой стороне со сменой ключей"


def test_without_a_server_i1_the_change_goes_without_one(w):
    w.slot(1)
    w.trail.clear()
    with w.acts():
        w.slots.rekey(1)
    stage = [a for a in w.trail.of("link.slot_rekey") if a["step"] == "stage"]
    assert stage and stage[0].get("i1") is None, "линку выдуман I1, которого у интерфейса сервера нет"


def test_a_server_that_never_had_i1_is_silent(w):
    """Каждая чистая установка: первое, что человек читал о своём шлюзе, было «⚠️ Линк без I1» — и делать с этим нечего."""
    w.slot(1)
    w.slot(2)
    for _ in range(3):
        w.tick("slots.terms")
    assert _missing(w) == []


def test_a_link_left_without_its_i1_is_told_once(w):
    """I1 интерфейса сервера убрали: линк лишился его сменой ключей — одно событие на сервер, сколько бы линков ни было."""
    from awgbot.agent.slots.rekey import _i1
    ctx = w.built.api._ctx
    for n in (1, 2):
        w.slot(n)
        with ctx.store.tx():
            _i1.plan_put(ctx, n, {"want": "", "next_at": "", "tries": 0})      # план «снять I1»; линк уже без него
    w.tick("slots.terms")
    w.tick("slots.terms")
    got = _missing(w)
    assert len(got) == 1 and got[0].fields == {}, "«у пользователей нет I1» — не один раз на сервер"
    assert w.slots.link(1).i1.state == "server_none"


def test_no_server_i1_while_the_link_holds_one_is_silent(w):
    """Пока у линка стоит прежний I1, молчим: его снимет смена ключей."""
    w.slot(1, i1=I1_LINE)
    w.tick("slots.terms")
    assert _missing(w) == []


def test_an_unreadable_server_interface_is_not_no_i1(w):
    """«Не узнать ≠ нет»: чтение параметров интерфейса сервера отказало — события нет."""
    from awgbot.proto.errors import ApiError
    w.slot(1)
    w.low.peers.reset("params").raises("params", ApiError("failed", {"why": "no_iface"}))
    w.tick("slots.terms")
    assert _missing(w) == []


def test_the_link_i1_is_set_when_the_link_holds_the_server_one(make):
    w = make(server_i1=I1_LINE)
    w.slot(1, i1=I1_LINE)
    w.tick("slots.terms")
    assert w.slots.link(1).i1.state == "set"
    assert _missing(w) == []
    assert [s for s in link_steps(w, link_name(1)) if s == ("link.slot_rekey", "commit")] == []


def _days_of_ticks(w, days=3):
    """Сутки тактов живости; линк слота 1 жив (свежее рукопожатие) — сессию такт не снимает."""
    for _ in range(days * 4):
        w.clock.shift(hours=6)
        w.live(1)
        w.tick("slots.terms")


def test_a_link_without_the_server_i1_gets_it_by_a_change_without_asking(make):
    """Довоз I1 — смена ключей без вопроса (`auto = i1`) в случайный момент окна; за трое суток тактов — начата.
    Слот на связи: шлюз не на связи никого не держит и ждёт своей сессии (как в 4.2.0)."""
    w = make(server_i1=I1_LINE)
    gw = w.slot(1)
    w.live(1)
    Session(w, gw, 1).send(gw.hello())
    w.trail.clear()
    _days_of_ticks(w)
    stage = [a for a in w.trail.of("link.slot_rekey") if a["step"] == "stage"]
    assert stage and stage[0].get("i1") == I1_LINE, "I1 сервера не довезён линку без него"
    assert _missing(w) == [], "у сервера I1 есть — тревога «нет I1» ложная"


def test_no_i1_delivery_while_the_host_installs(make):
    """Правило 45: пока служба хоста отвечает «идёт установка», довоз I1 ждёт."""
    from awgbot.core.update.model import UpdateState
    w = make(server_i1=I1_LINE)
    gw = w.slot(1)
    w.live(1)
    Session(w, gw, 1).send(gw.hello())
    w.host_answer("update.state", UpdateState(busy=True))
    w.trail.clear()
    _days_of_ticks(w)
    assert [a for a in w.trail.of("link.slot_rekey") if a["step"] == "stage"] == [], "довоз I1 посреди установки"


@pytest.mark.parametrize("port", ["running", "in_flight"])
def test_no_i1_delivery_while_updates_are_under_way(make, port):
    """Как в 4.2.0: довоз I1 не начинается ни при идущем наборе, ни пока команда обновления шлюзу вне хода ещё в
    пути — смена ключей посреди установки шлюза сожгла бы попытку; занятость ушла — довоз начат."""
    w = make(server_i1=I1_LINE)
    gw = w.slot(1)
    w.live(1)
    Session(w, gw, 1).send(gw.hello())
    w.up.set(f"releases.{port}", True)
    w.trail.clear()
    _days_of_ticks(w)
    assert [a for a in w.trail.of("link.slot_rekey") if a["step"] == "stage"] == [], f"довоз I1 при {port}"
    w.up.set(f"releases.{port}", False)
    _days_of_ticks(w, days=1)
    assert [a for a in w.trail.of("link.slot_rekey") if a["step"] == "stage"], "занятость ушла, а довоза нет"
