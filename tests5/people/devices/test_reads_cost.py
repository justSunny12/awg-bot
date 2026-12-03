"""Чтения всех устройств (`wire`, `all`) — из строк одного запроса, без запроса на запись.

Цена ошибки: `wire()` зовут опрос трафика каждый такт, сверка пиров и слоты — при 300 записях это ~600
точечных запросов сверх одного (пара и код передачи на каждую запись); висячая ссылка пары, прочитанная как
пара, отдаёт сверке двойника без первой записи.
"""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.agent.devices.store import Store
from awgbot.agent.identity.store import Store as IdentityStore

from ._make import NEXT


@pytest.fixture
def counted(monkeypatch) -> dict[str, int]:
    """Точечные чтения: вторая запись пары (`get`, `twin`) и живой код передачи (`claim_of`)."""
    calls = {"get": 0, "twin": 0, "claim_of": 0}
    for cls, name in ((Store, "get"), (Store, "twin"), (IdentityStore, "claim_of")):
        real = getattr(cls, name)

        def wrap(self: Any, *a: Any, _real: Any = real, _name: str = name) -> Any:
            calls[_name] += 1
            return _real(self, *a)
        monkeypatch.setattr(cls, name, wrap)
    return calls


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


def _zero(counted: dict[str, int]) -> None:
    for k in counted:
        counted[k] = 0


def test_wire_reads_one_query_and_nothing_per_record(w, counted):
    _world(w)
    _zero(counted)
    got = w.devices.wire()
    assert len(got) == 6
    assert counted == {"get": 0, "twin": 0, "claim_of": 0}, "wire() читает пару или код передачи на каждую запись"


def test_all_finds_the_pair_among_its_own_rows(w, counted):
    _world(w)
    _zero(counted)
    w.devices.all()
    assert (counted["get"], counted["twin"]) == (0, 0), "all() ищет вторую запись пары запросом на каждую запись"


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
