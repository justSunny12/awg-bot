"""Номера событий гостя после возврата ему права записи и доставка до основы (journal/guestj.py:
_gj_rearm, _gj_rearm_disk; infra/db/jrn.py: jrn_rearm; util/rsvjrn/segments.py: put_epoch, drop_events_after):

- основа применяет события держателя строго подряд с точки + 1: после `rearm` первое событие новой
  эпохи гостя — точка + 1, и с хвостом `wait` (откачен по названной точке), и с хвостом `hold`
  (уступка по пробе): у основы после её возврата — перенесённый хвост гостя, его решения после
  кнопки и её собственная правка, пришедшая гостю хвостом; просьб досылки по кругу нет;
- возврат пользователей после этого берёт эпоху без «не применённых» правок;
- «вернуть без резерва» после кнопки получает правки гостя хвостом подряд, ожидание кончается;
- перезагрузка резерва между кнопкой и возвращением основы: база гостя с диска — те же события
  новой эпохи, прежний откаченный хвост не открывается;
- журнал гостя с диска при возврате без гостя: каждое событие применяется у основы один раз, эпоха
  у неё не опускается;
- номера после точки не сходятся — право записи не взято, отметки уступки на месте.

Мир — основа «Alpha», резерв «Beta» и гость на трёх базах (tests/integration/_reserve_jrn_duo.py).

Цена ошибки: решения гостя после кнопки и его прежние правки до основы не доходят (вечная просьба
досылки раз в такт, на возврате — «не применены» и потеря), после перезагрузки резерва открывается
прежний хвост вместо новых решений, у основы правки гостя применены дважды.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.infra import awg
from awgbot.util.rsvjrn import event
from tests import jrnequiv
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_jrn_duo import JCAPS, Duo, checked, sends
from tests.integration.test_reserve_guest_rearm import REARM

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


def _names(db) -> list[str]:
    return sorted(c.name for c in db.list_clients())


def _guest_edit(duo, name: str) -> None:
    with duo.as_guest():
        duo.gdb.create_client(name, 1, _START, _FUTURE, f"INV-DUMMY-{name}")


def _meta(db) -> tuple[str, str, int]:
    m = db.jrn_meta()
    return m["holder"], m["role"], int(m["epoch"])


def _yielded(duo, how: str) -> int:
    """Гость держал эпоху и сделал правку «Гостевая», которую основа не получила; основа ненадолго
    вернулась, взяла эпоху, успела правку «Пётр» — и снова пропала; гость уступил: `wait` — по её
    `jstale` с точкой, `hold` — по пробе кворума без точки. Эпоха гостя до уступки."""
    duo.journal_on()
    duo.edit("Иван")
    duo.tick()
    duo.open_guest(button=False)
    _guest_edit(duo, "Гостевая")
    with duo.as_guest():
        g_e = int(duo.gdb.jrn_meta()["epoch"])
        duo.g.guest_jrn_tick()                                # её записи — на диске резерва, основе не дошли
    duo.a.db.jrn_pass(holder="self", role="holder", why="DUMMY: основа взяла эпоху", epoch=g_e + 1)
    duo.edit("Пётр")
    with duo.as_guest():
        if how == "wait":
            duo.g.guest_jrn_in("jstale", {"line": duo.line, "e": g_e + 1, "F": int(duo.gdb.jrn_meta()["acked"])})
            assert duo.gdb.jrn_tail_rows(), "подготовка: хвост не откачен"
        else:
            duo.g.reserve_quorum_adopt(g_e + 1, "DUMMY-voter")
            assert duo.gdb.jrn_tail_held(), "подготовка: хвост не отложен"
        duo.b.reserve_guest_ro_in(duo.g.guest_jrn_ro())
    return g_e


def _rearm(duo) -> dict:
    """Кнопка администратора резерва при недоступной основе — слово гостю, его ответ боту резерва."""
    seen = {"v": "down"}
    duo.mp.setattr(duo.b, "reserve_peer_seen", lambda: seen["v"])
    duo.seen = seen
    took = duo.b.reserve_guest_rearm_take()
    assert took is not None, "кнопка при всех условиях не сработала"
    replies = duo.b_to_guest([("guest", *took["word"])])
    jro = [b for k, b in replies if k == "jro"]
    assert jro and jro[0]["e"] == 0 and jro[0].get("rearm") is True, replies
    duo.b.reserve_guest_rearm_done(jro[0])
    return jro[0]


def _primary_back(duo) -> None:
    """Основа вернулась: st резерва несёт эпоху и точку гостя — она следует; её правка после точки
    уходит гостю хвостом, ответ гостя — ей."""
    duo.seen["v"] = "ok"
    with duo.as_guest():
        gm = duo.gdb.jrn_meta()
    duo.b.reserve_guest_jrn_seen({"e": gm["epoch"], "fork": gm["fork_i"]})
    keep = duo.b.reserve_keep_view()
    keep.update(guest_e=gm["epoch"], guest_fork=gm["fork_i"])
    rm.go_away(duo.a, kind="dead")                            # её пользователи всё это время у резерва
    rm.st_in(duo.a, caps=JCAPS, jrn={"keep": keep}, **{"in": "serving"})
    duo.a.reserve_epoch_sync()
    assert _meta(duo.a.db) == ("peer", "follower", int(gm["epoch"])), f"основа не следует: {duo.a.db.jrn_meta()}"
    duo.a.__dict__.pop("_tail_sent_at", None)
    at_b: list[tuple] = []
    for b in [checked(k, b) for k, b in sends(duo.a.reserve_jrn_tick(), "jtail")]:
        at_b += duo.b.reserve_jrn_in("jtail", b)
    duo.b_to_a(duo.guest_to_b(duo.b_to_guest(at_b)))


def _rounds(duo, n: int = 4) -> list[tuple]:
    """Такты гостя до основы и обратно; всё, что основа ответила."""
    at_a: list[tuple] = []
    for _ in range(n):
        with duo.as_guest():
            msgs = duo.g.guest_jrn_tick()
        got = duo.b_to_a(duo.guest_to_b(msgs))
        at_a += got
        duo.b_to_guest(duo.a_to_b(got))
    return at_a


def _delivered(duo, at_a: list[tuple]) -> None:
    assert not sends(at_a, "jneed"), f"основа просит досылку по кругу: {sends(at_a, 'jneed')[:2]}"
    assert duo.a.db.jrn_meta()["applied"] == duo.gdb.jrn_last_i(), "основа не догнала гостя"
    assert jrnequiv.diff(duo.a.db._connection(), duo.gdb._connection()) == [], "базы основы и гостя разошлись"


def _return(duo) -> dict:
    """Обычный возврат пользователей: back_req, гость сдаёт эпоху, released через резерв."""
    duo.a.rsv_update("rsv_out", state="returning", kind="dead", gen=7)   # и шаг — до сверки роли
    duo.a._out_step("back_req", 300)
    assert _meta(duo.a.db)[:2] == ("peer", "follower"), "на back_req основа уже не следует"
    duo.b.rsv_update("rsv_in", state="releasing")
    _rounds(duo, 1)
    with duo.as_guest():
        assert duo.g.guest_jrn_drained(), "основа подтвердила не всё"
        rel = duo.g.guest_jrn_release()
    (kind, body), = [(a[0], a[1]) for a in duo.b.reserve_guest_released_jrn(rel)]
    assert duo.a.reserve_released_jrn_in(body["epoch"], body["last"]) == [("take_tg",), ("live",)], \
        "возврат ждёт правок, которых нет"
    return duo.a.rsv_get("rsv_out")


# ── доставка до основы ───────────────────────────────────────────────────────

@pytest.mark.parametrize("how", ["wait", "hold"])
def test_after_rearm_with_a_guest_tail_the_primary_applies_everything_in_a_row(duo, how):
    g_e = _yielded(duo, how)
    with duo.as_guest():
        fork_before = int(duo.gdb.jrn_meta()["applied"])
    assert _rearm(duo) == DONE
    with duo.as_guest():
        m = duo.gdb.jrn_meta()
        assert _meta(duo.gdb) == ("self", "holder", g_e + 2) and int(m["fork_i"]) == fork_before
        first = duo.gdb.jrn_events_after(int(m["fork_i"]), 1, epoch=g_e + 2)
        assert first and first[0].i == fork_before + 1, "первое событие новой эпохи — не точка + 1"
    _guest_edit(duo, "После")
    _primary_back(duo)
    _delivered(duo, _rounds(duo))
    assert {"Гостевая", "После", "Пётр", "Иван"} <= set(_names(duo.a.db)), _names(duo.a.db)
    assert _names(duo.a.db).count("Гостевая") == 1
    out = _return(duo)
    assert out["merge_report"]["lost"] == [] and not out.get("jrn_lost"), out["merge_report"]


def test_without_a_tail_the_numbers_were_right_and_stay_right(duo):
    """Контроль: без правок гостя до уступки — тот же путь, те же итоги."""
    duo.journal_on()
    duo.edit("Иван")
    duo.tick()
    duo.open_guest(button=False)
    with duo.as_guest():
        g_e = int(duo.gdb.jrn_meta()["epoch"])
    duo.a.db.jrn_pass(holder="self", role="holder", why="DUMMY: основа взяла эпоху", epoch=g_e + 1)
    with duo.as_guest():
        duo.g.guest_jrn_in("jstale", {"line": duo.line, "e": g_e + 1, "F": int(duo.gdb.jrn_meta()["acked"])})
        duo.b.reserve_guest_ro_in(duo.g.guest_jrn_ro())
    assert _rearm(duo) == DONE
    _guest_edit(duo, "После")
    _primary_back(duo)
    _delivered(duo, _rounds(duo))
    assert "После" in _names(duo.a.db)


def test_c9_after_rearm_takes_the_guest_edits_in_a_row_and_does_not_hang(duo):
    """Основа вернулась и сразу взяла эпоху без возврата («вернуть без резерва»): правки гостя после
    её точки — хвостом С9 строго подряд; с прежними номерами ожидание не кончалось бы."""
    g_e = _yielded(duo, "wait")
    _rearm(duo)
    _guest_edit(duo, "После")
    _primary_back(duo)
    a = duo.a.db.jrn_meta()
    duo.a.db.jrn_pass(holder="self", role="holder", why="DUMMY: вернуть без резерва", fork_i=int(a["applied"]))
    duo.a.reserve_c9_arm(g_e + 2)
    at_a = _rounds(duo)
    assert not sends(at_a, "jneed"), sends(at_a, "jneed")[:2]
    c9 = duo.a.rsv_get("rsv_c9")
    assert c9["upto"] == duo.gdb.jrn_last_i(), f"правки гостя пришли не все: {c9}"
    assert {"Гостевая", "После"} <= set(_names(duo.a.db))


# ── перезагрузка резерва: база гостя с диска ─────────────────────────────────

def _shrinking_tail(duo) -> int:
    """Хвост гостя длиннее того, что ляжет в новую эпоху: сброс периода (сбросы по времени держатель
    делает сам — перенос его пропускает) и «Гостевая»; новые события гостя получают номера, которые
    на диске заняты прежним хвостом. Эпоха гостя до уступки."""
    duo.journal_on()
    cid = duo.edit("Иван")
    duo.tick()
    duo.open_guest(button=False)
    with duo.as_guest():
        duo.gdb.reset_period_traffic(cid)
        duo.gdb.create_client("Гостевая", 1, _START, _FUTURE, "INV-DUMMY-G")
        g_e = int(duo.gdb.jrn_meta()["epoch"])
        duo.g.guest_jrn_tick()                                # прежний хвост — на диске резерва
        assert duo.g.guest_jrn_store().events(), "подготовка: журнал гостя на диске пуст"
    duo.a.db.jrn_pass(holder="self", role="holder", why="DUMMY: основа взяла эпоху", epoch=g_e + 1)
    with duo.as_guest():
        duo.g.guest_jrn_in("jstale", {"line": duo.line, "e": g_e + 1, "F": int(duo.gdb.jrn_meta()["acked"])})
        duo.b.reserve_guest_ro_in(duo.g.guest_jrn_ro())
    return g_e


def _reboot(duo) -> None:
    """Резерв перезагрузился: база гостя собирается заново процессом открытия — снимок, журнал основы
    у резерва и журнал гостя на диске."""
    duo.gdb.close()
    duo.open_guest(button=False)


def _own(db, epoch: int) -> list[tuple]:
    return [(ev.i, ev.t, ev.op, ev.k, ev.c) for ev in db.jrn_events_after(0, 1000, epoch=epoch)]


def test_a_reserve_reboot_after_rearm_opens_the_new_epoch_not_the_old_tail(duo):
    g_e = _shrinking_tail(duo)
    assert _rearm(duo) == DONE
    _guest_edit(duo, "После")
    with duo.as_guest():
        duo.g.guest_jrn_tick()
        names, own = _names(duo.gdb), _own(duo.gdb, g_e + 2)
        assert own and own[0][0] == int(duo.gdb.jrn_meta()["fork_i"]) + 1
    _reboot(duo)
    with duo.as_guest():
        assert _names(duo.gdb) == names, "после перезагрузки база гостя — не та, что до неё"
        assert _own(duo.gdb, g_e + 2) == own, "события новой эпохи после перезагрузки другие"
        assert int(duo.gdb.jrn_meta()["epoch"]) == g_e + 2
    duo.seen = {"v": "down"}
    _primary_back(duo)
    _delivered(duo, _rounds(duo))
    assert {"После", "Гостевая"} <= set(_names(duo.a.db))


def test_a_break_between_the_tail_and_the_disk_is_finished_by_the_first_tick(duo, monkeypatch):
    """Процесс гостя остановился после переноса хвоста, до записи журнала на диске: первый такт
    после перезапуска пишет события эпохи сегментом и убирает прежний хвост — перезагрузка резерва
    потом открывает их."""
    g_e = _shrinking_tail(duo)

    def died(*_a, **_k):
        raise RuntimeError("DUMMY: процесс гостя остановлен")
    with monkeypatch.context() as m:
        m.setattr(duo.g, "_gj_rearm_disk", died)
        with duo.as_guest(), pytest.raises(RuntimeError):
            duo.g.guest_jrn_in("takeover", dict(REARM))
    from tests.integration.test_reserve_guest_rearm import _restart_guest
    _restart_guest(duo)
    with duo.as_guest():
        assert duo.g.rsv_get("rsv_qlog").get("rearm"), "подготовка: обрыв не там"
        assert ("jro", DONE) in duo.g.guest_jrn_tick()
        _guest_edit(duo, "После")
        duo.g.guest_jrn_tick()
        names, own = _names(duo.gdb), _own(duo.gdb, g_e + 2)
    _reboot(duo)
    with duo.as_guest():
        assert _names(duo.gdb) == names and _own(duo.gdb, g_e + 2) == own


# ── возврат без гостя: журнал гостя с диска ──────────────────────────────────

def test_the_guest_disk_journal_after_rearm_is_applied_once_and_the_epoch_does_not_drop(duo, monkeypatch):
    g_e = _yielded(duo, "wait")
    _rearm(duo)
    _guest_edit(duo, "После")
    _primary_back(duo)
    with duo.as_guest():
        duo.g.guest_jrn_tick()                                # записи — на диск резерва, основе не дошли
    duo.gdb.close()
    duo.gdb, duo.g = None, None                               # гостя нет
    duo.b.rsv_update("rsv_in", state="idle")
    seen: list[int] = []
    real = duo.a.db.jrn_adopt_epoch
    monkeypatch.setattr(duo.a.db, "jrn_adopt_epoch", lambda e: (seen.append(int(e)), real(e))[1])
    acts = duo.b.reserve_guest_journal_release()
    jev = [checked("jev", a[2]) for a in acts if a[0] == "send" and a[1] == "jev"]
    assert jev and all(b["e"] == g_e + 2 for b in jev), [(b["e"], b["from"]) for b in jev]
    for b in jev:
        assert sends(duo.a.reserve_jrn_in("jev", b), "jack"), "правки гостя с диска не подтверждены"
    assert all(e >= g_e + 2 for e in seen), f"эпоха основы опускалась: {seen}"
    names = _names(duo.a.db)
    assert names.count("Гостевая") == 1 and names.count("После") == 1, names


# ── сторож номеров ───────────────────────────────────────────────────────────

def test_numbers_that_do_not_fit_leave_the_write_right_untaken(duo, caplog):
    """После точки в журнале гостя событие, которое основа не примет подряд: право записи не
    берётся (строка уровня error), эпоха и отметки уступки на месте, ответа «пишу» нет."""
    g_e = _yielded(duo, "wait")
    with duo.as_guest():
        conn = duo.gdb._connection()
        fork = int(duo.gdb.jrn_meta()["applied"])
        conn.execute("INSERT INTO jrn_events (i, e, t, op, k, at) VALUES (?, ?, 'clients', 'U', '{}', '')",
                     (fork + 40, g_e + 1))
        conn.commit()
        tail = [ev.i for ev in duo.gdb.jrn_tail_rows()]
        before = duo.gdb.jrn_meta()
    seen = {"v": "down"}
    duo.mp.setattr(duo.b, "reserve_peer_seen", lambda: seen["v"])
    took = duo.b.reserve_guest_rearm_take()
    with caplog.at_level(logging.ERROR, logger="awgbot.services"):
        replies = duo.b_to_guest([("guest", *took["word"])])
    assert replies == [], replies
    assert any(r.levelno == logging.ERROR and r.funcName == "_gj_rearm" for r in caplog.records), caplog.records
    with duo.as_guest():
        assert duo.gdb.jrn_meta() == before, "сторож отказал, а эпоха или точка сменились"
        assert duo.g._gj_yielded() == g_e + 1 and not duo.g.rsv_get("rsv_qlog").get("rearm")
        assert [ev.i for ev in duo.gdb.jrn_tail_rows()] == tail and not duo.g.guest_jrn_take_tg()
    duo.b.reserve_guest_rearm_undo(took["ro"])
    assert duo.b.reserve_guest_ro_view()["e"] == g_e + 1, "факт «только читает» не вернулся"


# ── спорное хвоста: позднее решение главнее ──────────────────────────────────

@pytest.mark.parametrize("later", ["primary", "guest"])
def test_a_clash_in_the_guest_tail_is_settled_by_the_later_decision_on_both_sides(duo, later):
    """Ивана переименовали и гость в своём хвосте, и основа событием, которое гость применил после
    точки: после кнопки и возврата основы у обеих одно имя — более позднего решения; ни хвоста, ни
    разбора, ни «не применённых» на возврате; заменённое — числом в ответе гостя."""
    duo.journal_on()
    cid = duo.edit("Иван")
    duo.tick()
    duo.open_guest(button=False)
    with duo.as_guest():
        duo.gdb.update_client_fields(cid, name="Иван гостя")
        g_e = int(duo.gdb.jrn_meta()["epoch"])
        fork = int(duo.gdb.jrn_meta()["acked"])
    duo.a.db.jrn_pass(holder="self", role="holder", why="DUMMY: основа взяла эпоху", epoch=g_e + 1)
    duo.a.db.update_client_fields(cid, name="Иван основы")
    with duo.as_guest():
        duo.g.guest_jrn_in("jstale", {"line": duo.line, "e": g_e + 1, "F": fork})
        if later == "guest":                                  # часы гостя: его правка — позже
            duo.gdb._connection().execute("UPDATE jrn_tail SET at = ?", ("2099-01-01T00:00:00.000+00:00",))
            duo.gdb._connection().commit()
    evs = duo.a.db.jrn_events_after(fork, 100, epoch=g_e + 1)
    recs = [event.seal_event(duo.a.reserve_k(), duo.line, ev) for ev in evs]
    body = checked("jev", {"line": duo.line, "e": g_e + 1, "from": evs[0].i, "n": len(recs),
                           "blob": b"".join(recs).hex()})
    duo.b_to_guest(duo.b.reserve_jrn_in("jev", body))         # резерв сохранил её события и передал гостю
    with duo.as_guest():
        assert int(duo.gdb.jrn_meta()["applied"]) == evs[-1].i, "подготовка: правка основы не применена гостем"
        duo.b.reserve_guest_ro_in(duo.g.guest_jrn_ro())
    got = _rearm(duo)
    want = "Иван основы" if later == "primary" else "Иван гостя"
    assert got == ({**DONE, "superseded": 1} if later == "primary" else DONE), got
    with duo.as_guest():
        assert duo.gdb.get_client(cid).name == want
        assert duo.gdb.jrn_tail_rows(("wait", "hold")) == [] and duo.g.rsv_get("rsv_tail") == {}
    _primary_back(duo)
    _delivered(duo, _rounds(duo))
    assert duo.a.db.get_client(cid).name == want, "у основы итог другой, чем у гостя"
    assert duo.a.db.jrn_tail_rows(("wait", "hold")) == [] and not duo.a.rsv_get("rsv_out").get("tail_report")
    out = _return(duo)
    assert out["merge_report"]["lost"] == [] and not out.get("jrn_lost"), out["merge_report"]


def test_a_held_tail_not_right_after_the_point_leaves_everything_as_it_was(duo):
    """Слой базы: отложенный хвост не сразу после точки — номера новой эпохи не сошлись бы с тем,
    что основа применит подряд; эпоха, хвост и счётчик номеров — как были."""
    _yielded(duo, "hold")
    with duo.as_guest():
        conn = duo.gdb._connection()
        conn.execute("UPDATE jrn_tail SET i = i + 5")
        conn.commit()
        before, tail, top = duo.gdb.jrn_meta(), duo.gdb.jrn_tail_rows(("hold",)), duo.gdb.jrn_last_i()
        with pytest.raises(ValueError):
            duo.gdb.jrn_rearm(why="DUMMY")
        assert duo.gdb.jrn_meta() == before and duo.gdb.jrn_tail_rows(("hold",)) == tail
        assert duo.gdb.jrn_last_i() == top


def test_a_held_tail_past_a_point_beyond_the_acked_goes_the_way_of_a_rolled_back_tail(duo):
    """Уступка по пробе с точкой дальше подтверждённого (основа несла мои по неё): отложенное по
    точку — у неё, после — откатывается и переносится, как откаченный хвост; номера — с точки + 1."""
    g_e = _yielded(duo, "hold")
    with duo.as_guest():
        held = [ev.i for ev in duo.gdb.jrn_tail_rows(("hold",))]
        assert len(held) > 1, "подготовка: в хвосте одно событие"
        conn = duo.gdb._connection()
        conn.execute("UPDATE jrn_meta SET applied = ?, fork_i = ? WHERE id = 1", (held[0], held[0]))
        conn.commit()
    assert _rearm(duo).get("e") == 0
    with duo.as_guest():
        assert _meta(duo.gdb) == ("self", "holder", g_e + 2)
        assert duo.gdb.jrn_tail_rows(("wait", "hold")) == []
        mine = duo.gdb.jrn_events_after(held[0], 100, epoch=g_e + 2)
        assert mine and [ev.i for ev in mine] == list(range(held[0] + 1, held[0] + 1 + len(mine)))
        assert duo.gdb.jrn_last_i() == mine[-1].i
