"""Цели с живым кодом одним чтением (`codes_live`) — то же, что `code_live` по каждой цели.

Цена ошибки: список устройств показывает «код передачи выпущен» по коду с истёкшим или нечитаемым сроком,
или теряет живой код; код другого назначения засчитан этому.
"""
from __future__ import annotations


def _term(w, target: int, at: str) -> None:
    con = w.st.kernel.conn()
    con.execute("UPDATE claims SET expires_at = ? WHERE purpose = 'holder' AND target_id = ?", (at, target))
    con.commit()


def test_codes_live_agree_with_code_live(w):
    for t in (40, 41, 42, 43):
        w.api.code_issue("holder", t)
    w.api.code_issue("profile", 7)
    w.api.code_drop("holder", 41)
    _term(w, 42, "2000-01-01T00:00:00+00:00")
    _term(w, 43, "DUMMY-not-a-moment")
    assert w.api.codes_live("holder") == [40], "истёкший или нечитаемый срок засчитан живым"
    assert w.api.codes_live("profile") == [7]
    assert [t for t in range(38, 45) if w.api.code_live("holder", t)] == w.api.codes_live("holder")
