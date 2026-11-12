"""Одно число «заменено более поздними решениями» на одном переносе: ответ гостя боту резерва (число
всплывашки «✍️ Вернуть запись гостю»), заголовок сводки администратору и выбор между сводкой и
коротким «перенесено» (journal/guestj_tail, journal/tail_notes — `replaced`; мир —
tests/integration/_reserve_jrn_duo.py).

Свой хвост гостя — правки двух профилей; решение основы по каждому имени — момент из записи
моментов, правки хвоста — раньше или позже него. Таблица: все правки хвоста выиграли — заменённых
нет ни во всплывашке, ни в заголовке (нуля в тексте нет); смешанно — одна; все проиграли — две.

Цена ошибки: всплывашка говорит одно, сводка — другое; правка гостя, легшая поверх, читается в
сводке как пропавшая.
"""
from __future__ import annotations

import pytest

from awgbot.domain.notices import reserve_tail as rn
from awgbot.infra import awg
from awgbot.proto import events as ev
from awgbot.util.rsvjrn import moments
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_jrn_duo import Duo
from tests.integration.test_reserve_guest_rearm import REARM

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv

EARLY = "2026-11-10T09:00:00.000+00:00"
MID = "2026-11-10T10:00:00.000+00:00"            # решение основы по имени
LATE = "2026-11-10T11:00:00.000+00:00"


@pytest.fixture()
def duo(mv, tmp_path, monkeypatch, fake_awg):
    monkeypatch.setattr(awg, "blocked_ips", lambda: set(fake_awg.blocked), raising=False)
    d = Duo(mv, tmp_path, monkeypatch)
    yield d
    d.close()


def _guest_tail(duo, ats: dict[str, str]) -> None:
    """Гость держал эпоху и переименовал оба профиля; основа взяла эпоху с точкой — правки
    откачены в хвост. В базе гостя имена — решения основы с моментом MID (записью моментов:
    событий по строкам нет); моменты правок хвоста — `ats` по профилю."""
    duo.journal_on()
    names = list(ats)
    for name in names:
        duo.edit(name)
    duo.tick()
    duo.open_guest(button=False)
    with duo.as_guest():
        ids = {c.name: c.id for c in duo.gdb.list_clients() if c.name in names}
        assert set(ids) == set(names), "подготовка: профилей нет у гостя"
        for name, cid in ids.items():
            duo.gdb.update_client_fields(cid, name=f"{name} гость")
        m = duo.gdb.jrn_meta()
        duo.g.guest_jrn_in("jstale", {"line": duo.line, "e": int(m["epoch"]) + 1, "F": int(m["acked"])})
        assert duo.gdb.jrn_tail_rows(), "подготовка: хвоста нет"
        with duo.gdb.jrn_aside():
            conn = duo.gdb._connection()
            conn.execute("DELETE FROM jrn_events WHERE t = 'clients'")
            for name, cid in ids.items():
                conn.execute("UPDATE clients SET name = ? WHERE id = ?", (f"{name} основа", cid))
                conn.execute("INSERT OR REPLACE INTO jrn_moments (t, k, col, at) VALUES ('clients', ?, 'name', ?)",
                             (moments.canon({"id": cid}), MID))
                conn.execute("UPDATE jrn_tail SET at = ? WHERE t = 'clients' AND json_extract(k, '$.id') = ?",
                             (ats[name], cid))
        duo.b.reserve_guest_ro_in(duo.g.guest_jrn_ro())


@pytest.mark.parametrize("ats, want", [
    ({"Иван": LATE, "Ольга": LATE}, 0),
    ({"Иван": LATE, "Ольга": EARLY}, 1),
    ({"Иван": EARLY, "Ольга": EARLY}, 2),
])
def test_the_toast_and_the_summary_count_the_same_replaced_edits(duo, monkeypatch, ats, want):
    _guest_tail(duo, ats)
    heads: list[dict] = []
    real = rn.tail_replaced

    def spy(variant, reserve, moved, lines, total, more="", *, replaced=None):
        heads.append({"moved": moved, "total": total, "replaced": replaced})
        return real(variant, reserve, moved, lines, total, more, replaced=replaced)
    monkeypatch.setattr(rn, "tail_replaced", spy)
    with duo.as_guest():
        out = duo.g.guest_jrn_in("takeover", dict(REARM))
        notes = duo.g.guest_jrn_notes()
        reserve = duo.g._tail_names()[0]
    (word,) = out
    assert word[0] == "jro" and int(word[1].get("superseded") or 0) == want, out
    (note,) = notes
    assert (note.kind, note.variant) == (ev.evt_reserveJournal_tail_replaced, "rearm"), "спор был — нужна сводка"
    (head,) = heads
    assert head["replaced"] == want and head["total"] == 2, head
    assert head["moved"] == 2 - want, "выигравшая правка хвоста — не в «перенесено»"
    first = note.text.split("\n")[0]
    assert first == real("rearm", reserve, head["moved"], [], 2, replaced=want).split("\n")[0]
    if not want:
        assert first == real("rearm", reserve, head["moved"], [], 0).split("\n")[0], \
            "ничего не заменено — а заголовок называет заменённое"
