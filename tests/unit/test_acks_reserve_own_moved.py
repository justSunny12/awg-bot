"""Действие после доставки сводки переноса хвоста (`reserve.own_moved_done` в таблице сборки сервера,
agent/acks.py): отметку своего переноса снимает доставка события с её номером (`mid`); у сводок без
отметки (хвост второй стороны, правки бота на резерве) снимать нечего — действие ничего не делает.

Цена ошибки: отметка переноса после доставки сводки остаётся — следующий такт выпускает сводку снова
и держит «перенос не доделан»; действие, споткнувшееся о сводку без номера, откатывает подтверждение —
одно и то же сообщение приходит раз за разом.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from awgbot.agent import acks
from awgbot.proto import events as ev
from tests import eventkit

pytestmark = pytest.mark.unit


class _Ns:
    """Пространство имён тел резерва: только то, что зовёт действие."""

    def __init__(self) -> None:
        self.done: list[str] = []

    def _own_moved_done(self, mid: str) -> None:
        self.done.append(mid)


@pytest.fixture()
def wired(tmp_path):
    q = eventkit.queue_at(tmp_path / "ev.db")
    ns = _Ns()
    acks.wire(q, acks.server(SimpleNamespace(backups=None, chan=None, health=None, fleet=None, firewall=None, reserve=SimpleNamespace(ns=ns))))   # type: ignore[arg-type]
    return q, ns


def test_the_delivery_of_an_own_move_summary_drops_its_mark(wired):
    q, ns = wired
    q.emit(ev.evt_reserveJournal_tail_moved, "self", {"peer": "Beta", "moved": 2, "mid": "DUMMY-mid"})
    [e] = eventkit.queued(q)
    assert ns.done == [], "отметка снята выпуском, а не доставкой"
    assert eventkit.ack(q, e)
    assert ns.done == ["DUMMY-mid"] and eventkit.queued(q) == []


def test_a_summary_without_a_mark_is_delivered_and_drops_nothing(wired):
    q, ns = wired
    q.emit(ev.evt_reserveJournal_tail_moved, "c9", {"peer": "Beta", "moved": 3, "unmoved": 2})
    [e] = eventkit.queued(q)
    assert eventkit.ack(q, e), "подтверждение сводки без отметки не принято"
    assert ns.done == [] and eventkit.queued(q) == []


def test_an_undeliverable_summary_keeps_the_mark(wired):
    """Адресату не доставить — действия исхода у записи нет: отметка остаётся, сводку выпустит такт."""
    q, ns = wired
    q.emit(ev.evt_reserveJournal_tail_moved, "rearm", {"peer": "Beta", "moved": 1, "mid": "DUMMY-mid"})
    [e] = eventkit.queued(q)
    assert eventkit.ack(q, e, "failed_other")
    assert ns.done == []


def test_without_the_reserve_bodies_the_action_is_not_in_the_table():
    """Сборка без тел резерва (шлюз, снимок копии) — действия нет: событий резерва она не выпускает."""
    table = acks.server(SimpleNamespace(backups=None, chan=None, health=None, fleet=None, firewall=None, reserve=None))   # type: ignore[arg-type]
    assert "reserve.own_moved_done" not in table
