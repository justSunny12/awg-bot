"""Карантин сопряжения в канале: обычной сессии слота в сопряжении нет; отказанное приветствие живую сессию
заявки не трогает; срок заявки не рвёт сессию после верного кода.

Цена ошибки: держатель токена замены, пока возврат линка не прошёл или между сроком и тактом, шлёт обычное
приветствие ключом токена и получает роль и документ с токеном бота, почтой и администратором; чужое приветствие
с тем же токеном (другой номер заявки, кривой ключ) закрывает сессию законного шлюза и гасит код, который
администратор уже читает; заявка с верным кодом теряет сессию посреди смены ключей в первый же такт после срока.
"""
from __future__ import annotations

from tests5.slots._gw import again

from ._make import JOIN_TTL_S, Session, Stand, code_for, first_of


def _connected(w, **kw):
    j = w.issue(**kw).join
    gw = w.gws[j.slot]
    s = Session(w, gw, j.slot)
    eph = first_of(s.send(gw.join_hello(j.id)), "join_eph")
    return j, gw, s, eph


def _replacing(w):
    w.slot(1, w.admin_device("Pi1"))
    return w.issue("replace", 1).join


def test_a_closing_replacement_gives_no_ordinary_session_on_the_token_key(tmp_path):
    """Отмена замены, возврат линка не удался: заявка закрывается, линк ещё на ключах токена — обычной сессии нет."""
    w = Stand(tmp_path)
    j = _replacing(w)
    for op in ("link.slot_join", "link.slot_reset", "link.slot_rollback"):
        w.host_refuse(op, "failed", why="read", detail="DUMMY")
    with w.acts():
        assert w.slots.join_cancel(1, j.id).revert.ok is False
    gw = w.gws[1]
    words = Session(w, gw, 1).send(gw.hello())
    assert not any(m.kind == "role" for m in words), "обычная сессия на ключах токена в карантине"
    assert w.slots.channel(1).online is False


def test_an_expired_replacement_gives_no_ordinary_session_before_the_tick(tmp_path):
    w = Stand(tmp_path)
    _replacing(w)
    w.clock.shift(seconds=JOIN_TTL_S + 5)
    gw = w.gws[1]
    words = Session(w, gw, 1).send(gw.hello())
    assert not any(m.kind == "role" for m in words), "между сроком заявки и тактом открылась обычная сессия"


def test_a_join_hello_after_the_term_is_answered_expired(tmp_path):
    """Приветствие сопряжения после срока узнаётся сессией сопряжения и получает отказ `expired` (как в 4.2.0), а
    не уходит в обычную сессию."""
    w = Stand(tmp_path)
    j = w.issue().join
    gw = w.gws[j.slot]
    w.clock.shift(seconds=JOIN_TTL_S + 5)
    words = Session(w, gw, j.slot).send(gw.join_hello(j.id))
    assert first_of(words, "join_refused").body["why"] == "expired"


def test_a_refused_hello_does_not_evict_the_live_join_session(tmp_path):
    w = Stand(tmp_path)
    j, gw, s, _eph = _connected(w)
    assert w.slots.join(1).state == "connected"
    other = again(gw)
    got = Session(w, other, 1).send(other.join_hello("f" * 16))      # чужой номер заявки с тем же токеном
    assert first_of(got, "join_refused").body["why"] == "gone"
    assert not s.conn.closed, "отказанное приветствие вытеснило живую сессию сопряжения"
    assert w.slots.join(1).state == "connected", "заявка живой сессии сдвинута чужим приветствием"


def test_the_code_of_the_live_session_still_works_after_a_refused_hello(tmp_path):
    w = Stand(tmp_path)
    j, gw, s, eph = _connected(w)
    other = again(gw)
    Session(w, other, 1).send(other.join_hello("f" * 16))
    with w.acts():
        assert w.slots.join_code(1, j.id, code_for(gw, eph, j.id)).result == "ok"


def test_a_second_holder_after_the_code_does_not_close_the_accepted_session(tmp_path):
    w = Stand(tmp_path)
    j, gw, s, eph = _connected(w)
    with w.acts():
        assert w.slots.join_code(1, j.id, code_for(gw, eph, j.id)).result == "ok"
    s.read()
    other = again(gw)
    got = Session(w, other, 1).send(other.join_hello(j.id))          # другой эфемерный ключ
    assert first_of(got, "join_refused").body["why"] == "gone"
    assert not s.conn.closed, "второй держатель токена закрыл сессию шлюза, чей код ввели"


def test_the_term_does_not_cut_the_session_after_the_right_code(tmp_path):
    """Код введён за минуту до срока: сессия сопряжения посреди смены ключей срок переживает (как в 4.2.0) —
    «ключи не встали» наступает через час от кода, а не в первый такт после срока."""
    w = Stand(tmp_path)
    j = w.issue().join
    gw = w.gws[j.slot]
    w.clock.shift(seconds=JOIN_TTL_S - 30)
    s = Session(w, gw, j.slot)
    eph = first_of(s.send(gw.join_hello(j.id)), "join_eph")
    with w.acts():
        assert w.slots.join_code(j.slot, j.id, code_for(gw, eph, j.id)).result == "ok"
    s.read()
    w.clock.shift(seconds=60)
    w.tick("slots.liveness")
    assert not s.conn.closed, "такт после срока закрыл сессию сопряжения с верным кодом"
    assert w.slots.join(j.slot).state == "accepted"
