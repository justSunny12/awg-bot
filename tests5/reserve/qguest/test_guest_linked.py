"""Канал с хозяином поднят заново (`linked`): сказанный счёт говорится ещё раз, поток канала ни за чем не стоит.

Цена ошибки: хозяин после перезапуска либо новой сессии канала не знает счёта гостя, пока тот не сменится; либо
поток канала встаёт за тактом и за словом хозяину, и канал не поднимается.
"""
from __future__ import annotations

import logging
import threading
from typing import Any

import pytest

from ._make import GATE_S, LOGGER, WG, build, codes, make, whole

FAILED = "guest_qcount_failed"
ONE = (0, 3, 2)                          # счёт состава стенда без проб
BOTH = (2, 3, 2)                         # тот же состав, большинство набрано


@pytest.fixture(autouse=True)
def _journal(caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER)


class _Stall(list[Any]):
    """Записи `send` стенда; событие названного вида встаёт до слова теста — вход остаётся под замком входов."""

    def __init__(self, seen: list[Any], kind: str) -> None:
        super().__init__(seen)
        self.kind = kind
        self.gate = threading.Event()
        self.inside = threading.Event()

    def append(self, item: Any) -> None:
        super().append(item)
        if item[1].kind == self.kind and not self.gate.is_set():
            self.inside.set()
            assert self.gate.wait(GATE_S), "событие теста не пришло"


def _link_aside(rig: Any) -> threading.Event:
    """`linked()` из своего потока, как его зовёт поток канала; событие — вход вернулся."""
    back = threading.Event()

    def run() -> None:
        rig.side.linked()
        back.set()

    threading.Thread(target=run, name="link", daemon=True).start()
    return back


def test_the_said_count_is_said_again_once_after_the_link(tmp_path):
    """Цена ошибки: хозяин новой сессии не слышит счёта до его смены, либо слышит его каждым тактом."""
    rig = make(tmp_path).word()
    rig.side.tick()
    rig.side.tick()
    assert rig.counts == [ONE]
    rig.side.linked()
    rig.side.tick()
    assert rig.counts == [ONE, ONE]
    rig.side.tick()
    assert rig.counts == [ONE, ONE]


def test_a_link_before_the_first_count_says_nothing_and_the_count_comes_once(tmp_path):
    """Цена ошибки: подъём канала у гостя без состава роняет поток канала либо говорит хозяину «ноль голосов»."""
    rig = make(tmp_path)
    rig.side.linked()
    rig.side.tick()
    assert rig.counts == [] and rig.side.count() is None
    rig.word()
    rig.see("a", "a1")
    rig.side.tick()
    rig.side.tick()
    assert rig.counts == [BOTH]


def test_with_the_line_quorum_off_a_link_says_nothing(tmp_path):
    """Цена ошибки: при выключенном кворуме линии подъём канала шлёт хозяину счёт машины, которой нет."""
    rig = make(tmp_path).word(active=False)
    rig.side.linked()
    rig.side.tick()
    assert rig.counts == [] and rig.side.count() is None
    rig.word()
    rig.see("a", "a1")
    rig.side.tick()
    assert rig.counts == [BOTH]
    rig.side.tick()
    assert rig.counts == [BOTH]


def test_a_failed_word_after_the_link_is_named_once_and_repeated_until_it_passes(tmp_path, caplog):
    """Цена ошибки: повтор счёта после подъёма канала теряется на первом же сбое слова либо засыпает журнал."""
    rig = make(tmp_path).word()
    rig.side.tick()
    rig.side.linked()
    rig.count_fail = ConnectionError("DUMMY")
    for _ in range(3):
        rig.side.tick()
    assert rig.counts == [ONE] * 4 and codes(caplog).count(FAILED) == 1
    rig.count_fail = None
    rig.side.tick()
    assert rig.counts == [ONE] * 5
    rig.side.tick()
    assert rig.counts == [ONE] * 5 and codes(caplog).count(FAILED) == 1


def test_a_link_during_the_word_returns_at_once_and_the_count_is_said_again(tmp_path):
    """Цена ошибки: счёт, ушедший в прежнюю сессию канала, сочтён сказанным новой; либо поток канала ждёт слова."""
    rig = make(tmp_path).word()
    rig.count_gate = threading.Event()
    ticked = threading.Event()

    def tick() -> None:
        rig.side.tick()
        ticked.set()

    first = threading.Thread(target=tick, name="tick", daemon=True)
    first.start()
    try:
        assert rig.count_inside.wait(GATE_S), "такт не дошёл до слова хозяину"
        back = _link_aside(rig)
        assert back.wait(GATE_S), "подъём канала стоит за словом хозяину"
        assert not ticked.is_set()
    finally:
        rig.count_gate.set()
    first.join(GATE_S)
    assert ticked.is_set() and rig.counts == [ONE]
    rig.count_gate = None
    rig.side.tick()
    assert rig.counts == [ONE, ONE]
    rig.side.tick()
    assert rig.counts == [ONE, ONE]


def test_two_links_in_a_row_repeat_the_count_once(tmp_path):
    """Цена ошибки: каждый подъём канала копит по повтору, и счёт идёт хозяину пачкой."""
    rig = make(tmp_path).word()
    rig.side.tick()
    rig.side.linked()
    rig.side.linked()
    rig.side.tick()
    rig.side.tick()
    assert rig.counts == [ONE, ONE]


def test_a_link_does_not_wait_for_the_host_word_entry(tmp_path):
    """Цена ошибки: поток канала, говорящий `hello`, встаёт за собственным входом о составе — канал не поднимается."""
    rig = make(tmp_path).word()
    rig.side.tick()
    stall = _Stall(rig.sent, WG)
    rig.sent = stall
    first = threading.Thread(target=rig.word, name="word", daemon=True)
    first.start()
    try:
        assert stall.inside.wait(GATE_S), "слово хозяина не дошло до события о составе"
        held = rig.side._order.acquire(blocking=False)
        if held:
            rig.side._order.release()
        assert not held, "замок входов свободен: случай ничего не проверяет"
        back = _link_aside(rig)
        assert back.wait(GATE_S), "подъём канала стоит за замком входов"
        assert first.is_alive()
    finally:
        stall.gate.set()
    first.join(GATE_S)
    assert not first.is_alive()
    rig.side.tick()
    assert rig.counts == [ONE, ONE]


def test_the_whole_build_passes_the_link_to_its_side(tmp_path):
    """Цена ошибки: общая сборка гостя зовёт вход, которого у сборки кворума нет, и подъём канала падает."""
    rig = build(tmp_path)
    quo = whole(rig.quo)
    assert quo is rig.quo
    rig.word()
    quo.tick()
    quo.linked()
    quo.tick()
    quo.tick()
    assert rig.counts == [ONE, ONE]
