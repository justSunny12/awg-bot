"""Сводка своего переноса хвоста у основы — до подтверждения доставки; спорное в отметке переноса — в
пределе (journal/ownmove.py: `_own_moved_notes`, `_own_moved_out`, `_own_moved_write`, `_own_moved_note`;
journal/tail.py: `reserve_tail_settle`).

Основа перенесла свой хвост сама (бот на резерве его так и не принял): отметка переноса снимается
подтверждением доставки сводки, как у гостя, а не при её сборке — процесс, погибший до отправки, сводку
не теряет: её отдаёт следующий такт дома (и новый процесс) из отметки. Не доставленная — снова не чаще
раза в NOTE_RESEND_S, тем же объектом; доставлена — больше ни одной. Список спорного в отметке — не
длиннее, чем в ответе держателя (`DISPUTED_MAX`), числа сводки (сколько всего, сколько заменено) — по
всему списку.

Мир — основа «Alpha», резерв «Beta» и гость на трёх базах (tests/integration/_reserve_jrn_duo.py).

Цена ошибки: сводка «свои изменения перенесены / заменено N» пропала с процессом; две сводки на один
перенос; отметка переноса на мегабайты.
"""
from __future__ import annotations

import types

import pytest

from awgbot.agent.reserve.journal import ownmove, tail
from awgbot.agent.reserve.journal.ownmove import NOTE_RESEND_S
from awgbot.agent.reserve.journal.tail_notes import replaced
from awgbot.domain.notices import reserve_tail
from awgbot.domain.services import Services
from awgbot.proto import events as ev
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_open_layouts import duo
from tests.integration.test_reserve_jrn_tail_pair import _ago, _crash, _return_to_done, _tail_vera

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["duo"]

_TAIL_NOTES = (ev.evt_reserveJournal_tail_moved, ev.evt_reserveJournal_tail_replaced)


@pytest.fixture()
def clocked(duo, monkeypatch, fake_awg):
    duo.fake = fake_awg
    monkeypatch.setattr(ownmove, "time", types.SimpleNamespace(monotonic=duo.clock.monotonic))
    return duo


def _settle(duo) -> list:
    """Такт дома (срок повтора переноса — снят): сводки своего переноса."""
    duo.a.__dict__.pop("_tail_self_next", None)
    return [n for a in duo.a.reserve_tail_settle() if a[0] == "notify" for n in a[1] if n.kind in _TAIL_NOTES]


def _moved_at_home(duo) -> list:
    """Свой хвост основы бот на резерве не принял — после возврата она переносит его сама; сводки."""
    _crash(duo, tail=_tail_vera, guest=lambda db, i: None)
    duo.a.rsv_update("rsv_tail", at=_ago(11))
    duo.fake.peers.pop("DUMMY-pub-vera", None)
    return [n for n in _return_to_done(duo) if n.kind in _TAIL_NOTES]


def test_the_mark_stays_until_the_summary_is_delivered(clocked):
    duo = clocked
    first = _moved_at_home(duo)
    assert [(n.kind, n.variant) for n in first] == [(ev.evt_reserveJournal_tail_moved, "self")], first
    assert first[0].on_sent is not None, "сводке нечем подтвердить доставку"
    assert duo.a.reserve_own_moved_pending(), "отметка снята при сборке сводки, до её отправки"
    assert _settle(duo) == [], "повтор раньше срока"
    duo.clock.advance(NOTE_RESEND_S + 1)
    again = _settle(duo)
    assert again == first and again[0] is first[0], "повтор не той же сводкой"
    again[0].on_sent()
    assert duo.a.rsv_get("rsv_tail_moved") == {}, "доставлена — отметка осталась"
    duo.clock.advance(NOTE_RESEND_S + 1)
    assert _settle(duo) == [], "сводка второй раз после доставки"


def test_a_summary_lost_with_the_process_comes_from_the_mark(clocked, monkeypatch):
    duo = clocked
    assert _moved_at_home(duo), "условие: сводка собрана"
    a = Services(duo.a.db)                                         # процесс основы погиб до отправки
    monkeypatch.setattr(a, "reserve_keep_store", duo.a.reserve_keep_store)
    duo.a = a
    notes = _settle(duo)
    assert [(n.kind, n.variant) for n in notes] == [(ev.evt_reserveJournal_tail_moved, "self")], notes
    notes[0].on_sent()
    duo.clock.advance(NOTE_RESEND_S + 1)
    assert _settle(duo) == [] and not duo.a.reserve_own_moved_pending()


def test_a_failed_summary_keeps_the_mark_for_the_next_tick(clocked, monkeypatch):
    duo = clocked
    real = Services._own_moved_note

    def broken(self, m):
        raise RuntimeError("DUMMY: слова не собрались")
    monkeypatch.setattr(Services, "_own_moved_note", broken)
    with pytest.raises(RuntimeError):
        _moved_at_home(duo)
    assert duo.a.reserve_own_moved_pending(), "отказ слов снял отметку"
    monkeypatch.setattr(Services, "_own_moved_note", real)
    notes = _settle(duo)
    assert [(n.kind, n.variant) for n in notes] == [(ev.evt_reserveJournal_tail_moved, "self")], notes


def test_the_disputed_list_of_the_mark_is_capped_and_the_numbers_are_of_the_whole_list(duo, monkeypatch):
    """Спорного больше предела: в отметке — первые `DISPUTED_MAX`, всего и заменено — по всему списку;
    сводка берёт заменённое из отметки, а не досчитывает обрезанный список."""
    duo.journal_on()
    monkeypatch.setattr(tail, "DISPUTED_MAX", 2)
    disputed = [{"table": "clients", "kind": "column", "col": "name", "key": {"id": n}, "i": n, "won": won}
                for n, won in ((1, "holder"), (2, "holder"), (3, "tail"))]
    rpt = types.SimpleNamespace(moved=1, disputed=disputed, skipped=0)
    with duo.a.db._tx() as c:
        duo.a._own_moved_write(c, "self", "wait", [], rpt, duo.a.db.jrn_last_i())
    m, = duo.a._own_moves()
    assert m["disputed"] == disputed[:2] and m["total"] == 3 and m["lost"] == replaced(disputed) == 2, m
    assert replaced(m["disputed"], m["total"]) != m["lost"], "условие: по обрезанному списку число другое"
    said: dict = {}

    def summary(variant, name, moved, lines, total, more="", *, replaced=None):
        said.update(total=total, replaced=replaced, lines=len(lines))
        return "DUMMY"
    monkeypatch.setattr(reserve_tail, "tail_replaced", summary)
    notes = duo.a._own_moved_note(m)
    assert [n.kind for n in notes] == [ev.evt_reserveJournal_tail_replaced], notes
    assert said == {"total": 3, "replaced": 2, "lines": 2}, said
