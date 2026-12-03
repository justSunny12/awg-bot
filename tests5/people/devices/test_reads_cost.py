"""Чтения всех записей (`wire`, `all`) — запросами, число которых от числа записей не зависит; код передачи
многим записям — одним чтением; чтения устройств службу хоста не ждут.

Цена ошибки: `wire()` и `all()` зовут опрос трафика, сверка пиров, маршрутизация и экраны каждый такт — при 300
записях это сотни точечных запросов сверх одного (пара и код передачи на каждую запись); висячая ссылка пары,
прочитанная как пара, отдаёт сверке двойника без первой записи; зависшая служба хоста стоит списку и карточке
срок чтения на каждый интерфейс.
"""
from __future__ import annotations

from awgbot.agent.devices.store import Store

from ..sqlcount import traced
from ._make import MAIN, NEXT


def _world(w) -> tuple[int, int]:
    """Три устройства, пара переезда и двойник с висячей ссылкой; ответ — (двойник пары, висячий двойник)."""
    p = w.user(700)
    for name in ("A", "B", "C"):
        w.dev(p, name)
    w.wires.window()
    w.window.open()
    paired = w.dev(p, "D")
    lone = w.dev(p, "E")
    first = next(x.twin_of for x in w.devices.pair(lone) if x.twin_of is not None)
    store = Store(w.kernel)
    with store.tx(immediate=True):
        store.delete(int(first))                         # первой записи пары уже нет — ссылка висит
    return paired, lone


def _coded(w, p, n: int, start: int) -> list[int]:
    """`n` устройств профиля `p`, у каждого живой код передачи."""
    out = []
    for i in range(start, start + n):
        d = w.dev(p, f"D{i}")
        w.identity.code_issue("holder", d)
        out.append(d)
    return out


def _cost(q, read) -> int:
    q.reset()
    read()
    return q.selects()


def test_reads_of_many_records_cost_the_same_on_3_and_30(w, monkeypatch):
    p = w.user(700, limit=0)
    _coded(w, p, 3, 0)
    q = traced(monkeypatch)
    reads = {"all": w.devices.all, "wire": w.devices.wire}
    few = {k: _cost(q, r) for k, r in reads.items()}
    _coded(w, p, 27, 3)
    many = {k: _cost(q, r) for k, r in reads.items()}
    assert len(w.devices.all()) == 30
    assert many == few, "число запросов растёт с числом записей"


def _expire(w, device: int, at: str) -> None:
    con = w.kernel.conn()
    con.execute("UPDATE claims SET expires_at = ? WHERE purpose = 'holder' AND target_id = ?", (at, device))
    con.commit()


def test_handover_of_many_records_is_what_the_card_says(w):
    p = w.user(700, limit=0)
    live, gone, garbled, plain = _coded(w, p, 3, 0) + [w.dev(p, "plain")]
    _expire(w, gone, "2000-01-01T00:00:00+00:00")
    _expire(w, garbled, "DUMMY-not-a-moment")
    every = w.devices.all()
    assert every == [w.devices.get(d.id) for d in every], "all() расходится с карточкой устройства"
    assert {d.id: d.handover for d in every} == {live: True, gone: False, garbled: False, plain: False}
    assert [d.handover for d in w.devices.list(p).items] == [d.handover for d in every]
    assert [d.handover for d in w.devices.of_profile(p)] == [d.handover for d in every]


def test_wire_and_all_say_what_the_card_says(w):
    paired, lone = _world(w)
    every = w.devices.all()
    assert every == [w.devices.get(d.id) for d in every], "all() расходится с карточкой устройства"
    by_id = {d.id: d for d in every}
    wire = w.devices.wire()
    assert [x.device for x in wire] == [d.id for d in every], "порядок записей wire() не тот"
    for one in wire:
        card = by_id[one.device]
        assert (one.profile, one.holder, one.name, one.address, one.iface, one.gateway, one.twin_of) == \
            (card.profile, card.holder, card.name, card.address, card.iface, card.gateway, card.twin_of)
    twins = {x.device: x.twin_of for x in wire}
    assert twins[lone] is None, "висячая ссылка пары прочитана как пара"
    assert twins[paired] is not None and by_id[paired].iface == NEXT


def test_reads_of_devices_do_not_ask_the_subnet(w):
    """Подставная `prefix` отвечает, как настоящая: отказ службы хоста `Peering.prefix` не поднимает — берёт
    подсеть из настроек; поэтому сверяется число вопросов, а не отказ."""
    p = w.user(700)
    d = w.dev(p)
    asked = len(w.wires.port.calls_of("prefix"))
    w.devices.list(p)
    w.devices.get(d)
    w.devices.wire()
    w.devices.all()
    w.devices.of_profile(p)
    w.devices.pair(d)
    assert len(w.wires.port.calls_of("prefix")) == asked, "чтение устройств спросило подсеть у службы хоста"
    w.dev(p, "second")
    assert len(w.wires.port.calls_of("prefix")) == asked + 1, "выдача адреса не спросила подсеть"


def test_a_new_address_comes_from_the_subnet_the_port_names(w):
    w.wires.prefixes[MAIN] = "203.0.113"
    d = w.devices.get(w.dev(w.user(700)))
    assert str(d.address).startswith("203.0.113."), "адрес выдан не из подсети, названной службой хоста"
