"""Возврат права записи гостю словом администратора резерва — его хвост и Telegram (journal/guestj.py:
_gj_rearm, _gj_rearm_tail, _gj_rearm_resume; guest/guest.py — вебхук гостя с журналом):

- хвост уступки по `jstale` с точкой расхождения (откачен, ждёт отправки) после `rearm` ложится поверх
  базы гостя событиями его новой эпохи, `jtail` основе больше не идёт; отложенный (уступка по пробе
  без точки) возвращается в журнал событиями новой эпохи теми же номерами — правки уйдут основе;
- спорное при переносе разрешается сразу: что не легло, — заменено, ответ боту резерва называет число
  заменённых; база отказала — право записи взято, хвост как был и не уходит основе, такт повторяет
  перенос по сроку до успеха;
- обрыв на любом шаге: до эпохи — отметка возврата снимается на старте, эпохи нет; после — первый
  такт журнала доделывает хвост и отметки и говорит боту резерва «пишу»;
- порядок слов: вебхук без права записи гость не ставит, право записи без вебхука его не ограждает,
  «не здесь» надзора в окне до вебхука — ограждение снимается постановкой по явному слову;
- две базы: после `rearm` с хвостом гостя и возвращённым Telegram вернувшаяся основа следует за
  гостем, её правка после точки приходит гостю хвостом, перенесённые правки гостя уходят ей событиями
  его эпохи, а не хвостом.

Мир — основа «Alpha», резерв «Beta» и гость на трёх базах (tests/integration/_reserve_jrn_duo.py).

Цена ошибки: правки гостя, сделанные до уступки, пропадают молча (хвост, который основа-следующий
отвергает, отложенный навсегда или выброшенный из журнала); хвост, ждущий ручного разбора; два писателя после обрыва посреди возврата; гость с правом
записи, но огороженный прежним вебхуком, — кнопка ничего не дала.
"""
from __future__ import annotations

import sqlite3

import pytest

from awgbot.agent.reserve.journal.ship import RESEND_S
from awgbot.infra import awg
from awgbot.util.rsvjrn import rebase as rebase_mod

from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_jrn_duo import JCAPS, Duo, checked, sends, to_guest
from tests.integration.test_reserve_guest_rearm import REARM, _meta, _opened, _restart_guest

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv

_START, _FUTURE = "2026-01-01T00:00:00+03:00", "2099-01-01T00:00:00+03:00"
DONE = {"e": 0, "rearm": True}


@pytest.fixture()
def duo(mv, tmp_path, monkeypatch, fake_awg):
    monkeypatch.setattr(awg, "blocked_ips", lambda: set(fake_awg.blocked), raising=False)
    d = Duo(mv, tmp_path, monkeypatch)
    yield d
    d.close()


def _names(db) -> set[str]:
    return {c.name for c in db.list_clients()}


def _guest_edit(duo, name: str) -> None:
    with duo.as_guest():
        duo.gdb.create_client(name, 1, _START, _FUTURE, f"INV-DUMMY-{name}")


def _wait_tail(duo) -> int:
    """Гость держал эпоху и сделал правку, которую основа не подтвердила; основа взяла эпоху и назвала
    точку (`jstale` с F) — правка откачена и ждёт отправки хвостом. Эпоха основы."""
    _opened(duo)
    _guest_edit(duo, "Гостевая")
    with duo.as_guest():
        m = duo.gdb.jrn_meta()
        duo.g.guest_jrn_in("jstale", {"line": duo.line, "e": int(m["epoch"]) + 1, "F": int(m["acked"])})
        assert duo.gdb.jrn_tail_rows(), "подготовка: хвоста нет"
        assert "Гостевая" not in _names(duo.gdb), "подготовка: хвост не откачен"
    return int(m["epoch"]) + 1


def _jtails(duo) -> list:
    with duo.as_guest():
        duo.g.__dict__.pop("_tail_sent_at", None)
        return [w for w in duo.g.guest_jrn_tick() if w[0] == "jtail"]


# ── хвост ────────────────────────────────────────────────────────────────────

def test_the_waiting_tail_lands_on_the_guest_base_and_no_jtail_goes_after(duo):
    taken = _wait_tail(duo)
    assert _jtails(duo), "подготовка: хвост основе не идёт"
    with duo.as_guest():
        out = duo.g.guest_jrn_in("takeover", dict(REARM))
        assert out == [("jro", DONE)], out
        assert _meta(duo) == ("self", "holder", taken + 1)
        assert "Гостевая" in _names(duo.gdb), "правка хвоста не легла на базу гостя"
        assert duo.gdb.jrn_tail_rows(("wait", "hold")) == [] and duo.g.rsv_get("rsv_tail") == {}
        evs = duo.gdb.jrn_events_after(int(duo.gdb.jrn_meta()["acked"]), 100, epoch=taken + 1)
        assert evs, "перенесённое — не события новой эпохи: основе не уйдёт"
        qlog = duo.g.rsv_get("rsv_qlog")
        assert not qlog.get("yielded") and not qlog.get("adopted") and not qlog.get("rearm"), qlog
    assert _jtails(duo) == [], "jtail основе после переноса"


def test_the_held_tail_returns_to_the_journal_as_events_of_the_new_epoch_under_the_same_numbers(duo):
    _opened(duo)
    _guest_edit(duo, "Отложенная")
    with duo.as_guest():
        e = int(duo.gdb.jrn_meta()["epoch"])
        duo.g.reserve_quorum_adopt(e + 1, "DUMMY-voter")
        assert duo.gdb.jrn_tail_held(), "подготовка: хвост не отложен"
        held = [ev.i for ev in duo.gdb.jrn_tail_rows(("hold",))]
        m = duo.gdb.jrn_meta()
        assert int(m["applied"]) == int(m["acked"]) == held[0] - 1, "подготовка: чужое применено после уступки"
        assert duo.g.guest_jrn_in("takeover", dict(REARM)) == [("jro", DONE)]
        assert duo.gdb.jrn_tail_rows(("wait", "hold")) == [], "отложенный хвост остался навсегда"
        assert "Отложенная" in _names(duo.gdb) and _meta(duo) == ("self", "holder", e + 2)
        mine = duo.gdb.jrn_events_after(int(duo.gdb.jrn_meta()["fork_i"]), 100, epoch=e + 2)
        assert [ev.i for ev in mine] == held, "правки отложенного хвоста не событиями новой эпохи — основе не уйдут"
        assert duo.gdb.jrn_last_i() == held[-1]


def test_a_dispute_that_cannot_land_is_superseded_and_nothing_waits_for_review(duo, monkeypatch):
    """Спорное, которое не ложится не из-за более позднего решения (занятое уникальное значение, отказ
    базы на записи), — не «заменено более поздним»: хвост снят целиком, ничего не ждёт разбора, а ответ
    числа заменённых не несёт — оно то же, что в заголовке сводки, и считает только проигравшие более
    позднему решению; такие записи сводка называет своими строками."""
    _wait_tail(duo)
    with duo.as_guest():
        rows = [ev.i for ev in duo.gdb.jrn_tail_rows()]

    def clash(*_a, **_k):
        raise sqlite3.IntegrityError("UNIQUE constraint failed: DUMMY")
    monkeypatch.setattr(rebase_mod, "_event", clash)
    with duo.as_guest():
        out = duo.g.guest_jrn_in("takeover", dict(REARM))
        assert rows and out == [("jro", dict(DONE))], out
        assert _meta(duo)[:2] == ("self", "holder"), "право записи не взято из-за хвоста"
        assert duo.gdb.jrn_tail_rows(("wait", "hold")) == [] and duo.g.rsv_get("rsv_tail") == {}, \
            "хвост остался ждать разбора"
        assert not duo.g.rsv_get("rsv_qlog").get("rearm") and duo.g.guest_jrn_take_tg()
    assert _jtails(duo) == [], "заменённое ушло основе хвостом"


def test_a_refusing_base_keeps_the_tail_and_the_tick_moves_it_later(duo, monkeypatch):
    """Отказ базы — не спор: право записи взято, ответ «пишу» без числа, хвост как был и основе не
    уходит; такт по сроку повторяет перенос до успеха — хвост ложится событиями эпохи, отметка снята."""
    taken = _wait_tail(duo)
    real = duo.gdb.jrn_rebase
    fails = {"n": 2}

    def locked(*a, **k):
        if fails["n"]:
            fails["n"] -= 1
            raise sqlite3.OperationalError("database is locked")
        return real(*a, **k)
    monkeypatch.setattr(duo.gdb, "jrn_rebase", locked)
    with duo.as_guest():
        duo.g.guest_jrn_tick()                                # первый такт процесса — до слова
        n = len(duo.gdb.jrn_tail_rows())
        assert duo.g.guest_jrn_in("takeover", dict(REARM)) == [("jro", DONE)]
        assert len(duo.gdb.jrn_tail_rows()) == n and _meta(duo) == ("self", "follower", taken + 1), \
            "перенос не вышел, а решения пишутся: на диск им нельзя, пока хвост не перенесён"
        assert duo.g.rsv_get("rsv_qlog").get("rearm"), "перенос не доделан, а отметка снята — повтора не будет"
        assert duo.g.guest_jrn_take_tg()
    assert _jtails(duo) == [], "хвост ушёл основе на разбор"
    with duo.as_guest():
        assert not [w for w in duo.g.guest_jrn_tick() if w[0] == "jro"], "повтор раньше срока"
        duo.clock.advance(RESEND_S + 1)
        assert not [w for w in duo.g.guest_jrn_tick() if w[0] == "jro"], "второй отказ сказал «пишу»"
        assert duo.gdb.jrn_tail_rows() and duo.g.rsv_get("rsv_qlog").get("rearm")
        duo.clock.advance(RESEND_S + 1)
        out = duo.g.guest_jrn_tick()
        assert ("jro", DONE) in out, out
        assert duo.gdb.jrn_tail_rows(("wait", "hold")) == [] and "Гостевая" in _names(duo.gdb)
        assert not duo.g.rsv_get("rsv_qlog").get("rearm") and not duo.g.guest_jrn_take_tg(), \
            "повтор такта заказал вебхук снова"
        assert [m for m in out if m[0] == "jev" and m[1]["e"] == taken + 1], "перенесённое основе не идёт"


# ── обрыв ────────────────────────────────────────────────────────────────────

def test_a_break_after_the_epoch_is_finished_by_the_first_tick_after_restart(duo, monkeypatch):
    taken = _wait_tail(duo)

    def died(*_a, **_k):
        raise RuntimeError("DUMMY: процесс гостя остановлен")
    monkeypatch.setattr(duo.g, "_gj_rearm_finish", died)
    with duo.as_guest(), pytest.raises(RuntimeError):
        duo.g.guest_jrn_in("takeover", dict(REARM))
    assert _meta(duo) == ("self", "holder", taken + 1)
    with duo.as_guest():
        assert duo.gdb.jrn_tail_rows() and duo.g.rsv_get("rsv_qlog").get("rearm"), "подготовка: обрыв не там"
    _restart_guest(duo)
    with duo.as_guest():
        assert duo.g.guest_jrn_ro() == {"e": 0}, "держатель после обрыва назвал себя уступившим"
        out = duo.g.guest_jrn_tick()
        assert ("jro", DONE) in out, f"боту резерва не сказано «пишу» после доделки: {out}"
        assert "Гостевая" in _names(duo.gdb) and duo.gdb.jrn_tail_rows(("wait", "hold")) == []
        qlog = duo.g.rsv_get("rsv_qlog")
        assert not qlog.get("rearm") and not qlog.get("yielded"), qlog
        assert not [w for w in duo.g.guest_jrn_tick() if w[0] == "jro"], "доделка — каждый такт"


def test_a_break_before_the_epoch_drops_the_mark_and_changes_nothing_else(duo, monkeypatch):
    taken = _wait_tail(duo)

    def died(*_a, **_k):
        raise RuntimeError("DUMMY: процесс гостя остановлен")
    with monkeypatch.context() as m:
        m.setattr(duo.gdb, "jrn_rearm", died)
        with duo.as_guest(), pytest.raises(RuntimeError):
            duo.g.guest_jrn_in("takeover", dict(REARM))
    _restart_guest(duo)
    with duo.as_guest():
        out = duo.g.guest_jrn_tick()
        assert not [w for w in out if w[0] == "jro"], out
        assert _meta(duo) == ("peer", "follower", taken), "эпоха взята без решения"
        qlog = duo.g.rsv_get("rsv_qlog")
        assert not qlog.get("rearm") and duo.g._gj_yielded() == taken, qlog
        assert duo.gdb.jrn_tail_rows(), "хвост пропал"
        assert duo.g.guest_jrn_in("takeover", dict(REARM)) == [("jro", DONE)], "повтор кнопкой не сработал"


def test_a_takeover_without_rearm_leaves_the_tail_and_the_mark_as_they_were(duo):
    _wait_tail(duo)
    with duo.as_guest():
        rows = [ev.i for ev in duo.gdb.jrn_tail_rows()]
        assert duo.g.guest_jrn_in("takeover", {}) == []
        assert [ev.i for ev in duo.gdb.jrn_tail_rows()] == rows and not duo.g.rsv_get("rsv_qlog").get("rearm")
    assert _jtails(duo), "обычный takeover остановил хвост"


# ── порядок слов: право записи, затем Telegram ───────────────────────────────

def test_the_webhook_waits_for_the_write_right_and_the_right_is_not_fenced_by_the_old_webhook(duo):
    _opened(duo)
    with duo.as_guest():
        e = int(duo.gdb.jrn_meta()["epoch"])
        duo.g.guest_jrn_in("jstale", {"line": duo.line, "e": e + 1})
        duo.g.guest_webhook_foreign()                         # надзор: вебхук у основы
        assert not duo.g.guest_tg_may_take(True, True), "вебхук без права записи"
        duo.g.guest_jrn_in("takeover", dict(REARM))
        assert _meta(duo)[:2] == ("self", "holder")
        assert duo.g.guest_tg_may_take(True, True), "право записи есть, а вебхук по явному слову не ставится"
        duo.g.guest_webhook_foreign()                         # надзор успел раньше tg_retake: прежний вебхук
        assert _meta(duo)[:2] == ("self", "follower")
        assert duo.g.guest_tg_may_take(True, True), "огороженный прежним вебхуком не ставит его по явному слову"
        assert duo.g.guest_webhook_ours() is True             # вебхук поставлен (`_retake_done`)
        assert _meta(duo)[:2] == ("self", "holder"), "после вебхука гость остался огороженным"


# ── две базы ─────────────────────────────────────────────────────────────────

def _jtail_parts(duo) -> list[dict]:
    duo.a.__dict__.pop("_tail_sent_at", None)
    return [checked(k, b) for k, b in sends(duo.a.reserve_jrn_tick(), "jtail")]


def test_two_bases_after_rearm_with_the_guest_tail_and_telegram_returned(duo):
    duo.journal_on()
    duo.edit("Иван")
    duo.tick()
    duo.open_guest(button=False)
    _guest_edit(duo, "Гостевая")                              # основа её так и не получила
    with duo.as_guest():
        g_e = int(duo.gdb.jrn_meta()["epoch"])
    # основа ненадолго вернулась, взяла эпоху, успела решение — и снова пропала
    duo.a.db.jrn_pass(holder="self", role="holder", why="DUMMY: основа взяла эпоху", epoch=g_e + 1)
    duo.edit("Пётр")
    with duo.as_guest():
        duo.g.guest_jrn_in("jstale", {"line": duo.line, "e": g_e + 1, "F": int(duo.gdb.jrn_meta()["acked"])})
        assert duo.gdb.jrn_tail_rows(), "подготовка: хвоста гостя нет"
        ro = duo.g.guest_jrn_ro()
    duo.b.reserve_guest_ro_in(ro)
    duo.b.rsv_update("rsv_in", tg_taken=True, webhook_foreign=True)     # гость сказал «вебхук не здесь»
    seen = {"v": "down"}
    duo.mp.setattr(duo.b, "reserve_peer_seen", lambda: seen["v"])
    assert duo.b.reserve_guest_tg_view()["go"] is False
    took = duo.b.reserve_guest_rearm_take()
    replies = duo.b_to_guest([("guest", *took["word"])])
    assert replies == [("jro", DONE)], replies
    acts = duo.b.reserve_guest_rearm_done(replies[0][1])
    assert to_guest(acts, "tg_retake"), "Telegram гостю не возвращён"
    assert duo.b.reserve_guest_tg_view() == {"go": True, "foreign": True}
    duo.b.reserve_guest_webhook_in({"ours": True})            # гость поставил вебхук
    assert duo.b.reserve_guest_tg_view() == {"go": True, "foreign": False}
    with duo.as_guest():
        assert _meta(duo) == ("self", "holder", g_e + 2) and "Гостевая" in _names(duo.gdb)
        gm = duo.gdb.jrn_meta()
    # основа вернулась: st резерва несёт эпоху и точку гостя
    seen["v"] = "ok"
    duo.b.reserve_guest_jrn_seen({"e": gm["epoch"], "fork": gm["fork_i"]})
    keep = duo.b.reserve_keep_view()
    keep.update(guest_e=gm["epoch"], guest_fork=gm["fork_i"])
    rm.st_in(duo.a, caps=JCAPS, jrn={"keep": keep}, **{"in": "serving"})
    duo.a.reserve_epoch_sync()
    am = duo.a.db.jrn_meta()
    assert (am["holder"], am["role"], int(am["epoch"])) == ("peer", "follower", g_e + 2), f"основа не следует: {am}"
    with duo.as_guest():
        assert _meta(duo) == ("self", "holder", g_e + 2), "писателей двое или ни одного"
    assert "Пётр" not in _names(duo.a.db), "правка основы после точки не откачена — хвостом не пойдёт"
    at_b: list[tuple] = []
    for b in _jtail_parts(duo):
        at_b += duo.b.reserve_jrn_in("jtail", b)
    replies = duo.b_to_guest(at_b)
    assert "Пётр" in _names(duo.gdb), "хвост основы не разобран гостем"
    duo.b_to_a(duo.guest_to_b(replies))
    assert duo.a.db.jrn_tail_rows(("wait", "hold")) == [], "основа не сняла хвост по ответу гостя"
    with duo.as_guest():
        msgs = duo.g.guest_jrn_tick()
        assert {"Гостевая", "Пётр"} <= _names(duo.gdb)
    assert not [m for m in msgs if m[0] == "jtail"], "гость шлёт основе свой перенесённый хвост"
    assert [m for m in msgs if m[0] == "jev" and m[1]["e"] == g_e + 2], "правки гостя основе не идут"
