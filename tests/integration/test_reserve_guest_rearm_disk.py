"""Журнал гостя на диске при возврате ему права записи — без окна, в котором обрыв питания теряет
правки (journal/guestj.py: _gj_rearm_disk; util/rsvjrn/segments.py: put_epoch, правило чтения;
util/rsvjrn/opener.py — база гостя с диска).

События новой эпохи от точки + 1 ложатся на диск одной атомарной записью сегмента, прежний хвост
после точки убирается после. Обрыв (исключение) в любой точке и перезагрузка резерва: до записи
сегмента открывается то же, что открылось бы до кнопки; после неё (до уборки или посреди неё) —
события новой эпохи целиком, без записей прежнего хвоста и без смеси.

Мир — основа «Alpha», резерв «Beta» и гость на трёх базах (tests/integration/_reserve_jrn_duo.py);
хвост гостя длиннее того, что ляжет в новую эпоху, — номера на диске переиспользуются.

Цена ошибки: после перезагрузки резерва пропадают и перенесённый хвост, и решения после кнопки;
или открывается прежний хвост вместо новой эпохи, или их смесь.
"""
from __future__ import annotations

import pytest

from awgbot.infra import awg
from awgbot.util.rsvjrn import event
from awgbot.util.rsvjrn.segments import Store
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_jrn_duo import Duo
from tests.integration.test_reserve_guest_rearm import REARM
from tests.integration.test_reserve_guest_rearm_numbers import _names, _own, _reboot, _shrinking_tail

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv


@pytest.fixture()
def duo(mv, tmp_path, monkeypatch, fake_awg):
    monkeypatch.setattr(awg, "blocked_ips", lambda: set(fake_awg.blocked), raising=False)
    d = Duo(mv, tmp_path, monkeypatch)
    yield d
    d.close()


def _disk(duo) -> list[tuple[int, int]]:
    with duo.as_guest():
        return [(event.head(r).e, event.head(r).n) for r in duo.g.guest_jrn_store().events()]


def _broken_rearm(duo, monkeypatch, name: str, broken) -> None:
    with monkeypatch.context() as m:
        m.setattr(Store, name, broken)
        with duo.as_guest(), pytest.raises(RuntimeError):
            duo.g.guest_jrn_in("takeover", dict(REARM))


def _died(*_a, **_k):
    raise RuntimeError("DUMMY: пропало питание")


def test_a_break_before_the_epoch_segment_opens_what_was_there_before_the_button(duo, monkeypatch):
    g_e = _shrinking_tail(duo)
    before = _disk(duo)
    assert any(e == g_e for e, _n in before), "подготовка: прежнего хвоста на диске нет"
    _broken_rearm(duo, monkeypatch, "put_epoch", _died)
    assert _disk(duo) == before, "до записи сегмента эпохи диск изменился"
    _reboot(duo)
    with duo.as_guest():
        assert "Гостевая" in _names(duo.gdb), "прежний хвост не открылся"
        assert _own(duo.gdb, g_e + 2) == [], "события новой эпохи без записи её сегмента"


def _new_epoch_only(duo, g_e: int, names: list[str], own: list[tuple]) -> None:
    with duo.as_guest():
        fork = int(duo.gdb.jrn_meta()["fork_i"])
    assert own, "подготовка: событий новой эпохи нет"
    assert all(e == g_e + 2 for e, n in _disk(duo) if n > fork), f"после точки читается прежний хвост: {_disk(duo)}"
    _reboot(duo)
    with duo.as_guest():
        assert _names(duo.gdb) == names, "после перезагрузки база гостя — не та, что после кнопки"
        assert _own(duo.gdb, g_e + 2) == own, "события новой эпохи после перезагрузки — не те"


def test_a_break_after_the_epoch_segment_before_the_cleanup_opens_the_new_epoch(duo, monkeypatch):
    g_e = _shrinking_tail(duo)
    _broken_rearm(duo, monkeypatch, "drop_events_after", _died)
    with duo.as_guest():
        names, own = _names(duo.gdb), _own(duo.gdb, g_e + 2)
    assert any(e == g_e for e, _n in _disk_raw(duo)), "подготовка: уборка не оборвалась — прежнего хвоста нет"
    _new_epoch_only(duo, g_e, names, own)


def test_a_break_in_the_middle_of_the_cleanup_opens_the_new_epoch(duo, monkeypatch):
    g_e = _shrinking_tail(duo)
    real = Store.drop_events_after

    def half(self, after, keep):
        old = [s for s in self._segments() if s[0] != keep]
        self._segments = lambda: old[:1]                    # первый сегмент прежней эпохи — и обрыв
        try:
            real(self, after, keep)
        finally:
            del self._segments
        raise RuntimeError("DUMMY: пропало питание посреди уборки")
    _broken_rearm(duo, monkeypatch, "drop_events_after", half)
    with duo.as_guest():
        names, own = _names(duo.gdb), _own(duo.gdb, g_e + 2)
    _new_epoch_only(duo, g_e, names, own)


def _disk_raw(duo) -> list[tuple[int, int]]:
    """Все записи на диске, и отрезанные правилом чтения."""
    with duo.as_guest():
        st = duo.g.guest_jrn_store()
        return [(event.head(r).e, event.head(r).n) for _e, _f, p in st._segments() for r in st._read(p)]
