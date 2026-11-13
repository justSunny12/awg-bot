"""Отметка своего переноса хвоста и состояние хвоста — не в резервную копию (awgbot/proto/owners.toml:
`rsv_tail`, `rsv_tail_moved`, `rsv_tail_keys` — backup = "out"; agent/backups/_archive.py — снимок базы).

Основа перенесла свой хвост сама после возврата; сводка собрана, но ещё не доставлена — отметка переноса
в базе (её снимает подтверждение доставки). Копия, снятая в этом окне, отметки не несёт: журнала и хвоста
в копии нет, и база, восстановленная из неё, сводки об этом переносе администратору не отдаёт. Живая база
отдаёт её, как прежде.

Мир — основа «Alpha», резерв «Beta» и гость на трёх базах (tests/integration/_reserve_jrn_duo.py).

Цена ошибки: после восстановления из копии администратор получает сводку о переносе, который к этой базе
не относится (числа и строки спорного прошлого эпизода).
"""
from __future__ import annotations

import pytest

from awgbot.agent.backups import _archive
from awgbot.domain.services import Services
from awgbot.infra.db import Database
from awgbot.proto import events as ev
from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_open_layouts import duo
from tests.integration.test_reserve_jrn_tail_pair import _ago, _crash, _return_to_done, _tail_vera

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["duo"]

_TAIL_NOTES = (ev.evt_reserveJournal_tail_moved, ev.evt_reserveJournal_tail_replaced)
_TAIL_KEYS = ("rsv_tail", "rsv_tail_moved", "rsv_tail_keys")


def _settle(svc) -> list:
    svc.__dict__.pop("_tail_self_next", None)
    svc.__dict__.pop("_gj_notes_next", None)
    notes: list = []
    for act in svc.reserve_tail_settle():
        if act[0] == "notify":
            notes += act[1]
    return [n for n in notes if n.kind in _TAIL_NOTES]


def _moved_not_told(duo, fake_awg) -> None:
    """Свой хвост основы перенесён здесь после возврата; сводка собрана, не доставлена — отметка на месте."""
    duo.fake = fake_awg
    _crash(duo, tail=_tail_vera, guest=lambda db, i: None)
    duo.a.rsv_update("rsv_tail", at=_ago(11))
    _return_to_done(duo)
    assert duo.a.rsv_get("rsv_tail_moved").get("moves"), "условие: отметка своего переноса в базе"


def test_a_copy_taken_before_the_summary_is_delivered_does_not_tell_it_after_a_restore(duo, fake_awg, tmp_path):
    _moved_not_told(duo, fake_awg)
    raw = _archive.db_snapshot_bytes(duo.a.db.path)
    assert raw
    path = tmp_path / "restored.db"
    path.write_bytes(raw)
    restored = Database(str(path))
    try:
        assert [k for k in _TAIL_KEYS if restored.get_state(k)] == [], "состояние хвоста уехало в копию"
        svc = Services(restored)
        assert _settle(svc) == [] and eventkit.queued(svc) == [], \
            "сводка о переносе отдана базой, восстановленной из копии"
    finally:
        restored.close()
    # живая база: сводка числом ждёт доставки событием (выпущена возвратом), такт её не повторяет
    assert _settle(duo.a) == []
    told = eventkit.queued(duo.a, ev.evt_reserveJournal_tail_moved)
    assert [(e.kind, e.variant) for e in told] == [(ev.evt_reserveJournal_tail_moved, "self")], told
