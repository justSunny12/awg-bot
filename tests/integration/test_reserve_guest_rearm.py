"""Возврат права записи гостю словом администратора резерва (journal/guestj.py, handover.py,
quorum/leader.py): основа взяла эпоху после гостя (её `jstale` или проба кворума) и снова пропала —
гость только читает, пока администратор резерва не вернёт ему запись (`takeover{rearm}`).

- `rearm` при отметке уступки: отметки `yielded` и `adopted` сняты, эпоха + 1 у гостя с последнего
  применённого, вебхук заказан, боту резерва — `jro{e: 0}`; отметка в базе гостя переживает его
  перезапуск;
- без отметки — обычные правила `takeover`; держатель уже он (и огороженный) — ничего; повтор
  `rearm` — ничего; эпоха вне разумного при отметке — ничего;
- `takeover` без `rearm` отметку по-прежнему не перекрывает;
- кворум: эпоха по решению администратора — право записи без голосов, машина лидера без
  ограждения, счёт «нет» — только после первого большинства «да» под новой эпохой;
- вернувшаяся основа видит эпоху гостя больше своей и уходит в следование: писатель один —
  гость, её правки после точки расхождения приходят ему хвостом на разбор.

Мир — основа «Alpha», резерв «Beta» и гость на трёх базах
(tests/integration/_reserve_jrn_duo.py); кворум гостя — правило лидера с модельными часами
(tests/integration/test_reserve_quorum_fence.py).

Цена ошибки: два писателя одной линии (эпоха основы перекрыта без решения человека или после
возврата основы пишут оба); гость, у которого кнопка не вернула запись, — пользователи без
продлений и новых устройств до возврата основы; правки основы, потерянные молча.
"""
from __future__ import annotations

import pytest

from awgbot.common import config
from awgbot.domain.services import Services
from awgbot.infra import awg, rsvzone
from awgbot.util import timeutil

from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_jrn_duo import JCAPS, Duo, checked, sends, to_guest

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv

_START, _FUTURE = "2026-01-01T00:00:00+03:00", "2099-01-01T00:00:00+03:00"
REARM = {"rearm": True}


@pytest.fixture()
def duo(mv, tmp_path, monkeypatch, fake_awg):
    monkeypatch.setattr(awg, "blocked_ips", lambda: set(fake_awg.blocked), raising=False)
    d = Duo(mv, tmp_path, monkeypatch)
    yield d
    d.close()


def _opened(duo) -> None:
    """Аварийное открытие: гость держатель."""
    duo.journal_on()
    duo.edit("Иван")
    duo.tick()
    duo.open_guest(button=False)


def _restart_guest(duo) -> None:
    old = config.GUEST
    config.GUEST = True
    try:
        duo.g = Services(duo.gdb)
    finally:
        config.GUEST = old


def _yield_by_jstale(duo) -> int:
    """Основа взяла эпоху после гостя (её `jstale`): гость следует. Эпоха основы."""
    with duo.as_guest():
        e = int(duo.gdb.jrn_meta()["epoch"])
        duo.g.guest_jrn_in("jstale", {"line": duo.line, "e": e + 1})
        assert duo.gdb.jrn_meta()["holder"] == "peer", "подготовка: гость эпоху основы не принял"
    return e + 1


def _meta(duo) -> tuple[str, str, int]:
    m = duo.gdb.jrn_meta()
    return m["holder"], m["role"], int(m["epoch"])


# ── гость: rearm ────────────────────────────────────────────────────────────

def test_rearm_lifts_the_yield_takes_the_next_epoch_and_orders_the_webhook(duo):
    _opened(duo)
    taken = _yield_by_jstale(duo)
    with duo.as_guest():
        ro = duo.g.guest_jrn_ro()
        assert ro["e"] == taken and ro["at"], f"гость не говорит, что только читает: {ro}"
        applied = int(duo.gdb.jrn_meta()["applied"])
        out = duo.g.guest_jrn_in("takeover", dict(REARM))
        m = duo.gdb.jrn_meta()
        assert _meta(duo) == ("self", "holder", taken + 1), f"rearm не дал эпоху + 1: {m}"
        assert int(m["fork_i"]) == applied, "точка расхождения — не последнее применённое"
        qlog = duo.g.rsv_get("rsv_qlog")
        assert not qlog.get("yielded") and not qlog.get("adopted"), f"отметка уступки осталась: {qlog}"
        assert duo.g.guest_jrn_take_tg(), "эпоха взята, а вебхук не заказан"
        assert duo.g.guest_can_take_tg()
        assert out == [("jro", {"e": 0, "rearm": True})], f"боту резерва не сказано, что гость снова пишет: {out}"
        assert duo.g.guest_jrn_ro() == {"e": 0}


def test_rearm_lifts_the_epoch_adopted_by_a_probe_too(duo):
    _opened(duo)
    with duo.as_guest():
        e = int(duo.gdb.jrn_meta()["epoch"])
        duo.g.reserve_quorum_adopt(e + 1, "DUMMY-voter")
        assert duo.g.guest_jrn_ro()["e"] == e + 1, "уступка по пробе не видна слову jro"
        duo.g.guest_jrn_in("takeover", dict(REARM))
        assert _meta(duo) == ("self", "holder", e + 2)
        qlog = duo.g.rsv_get("rsv_qlog")
        assert not qlog.get("adopted") and not qlog.get("yielded"), f"отметка принятия по пробе осталась: {qlog}"


def test_the_yield_mark_survives_a_guest_restart_and_rearm_works_after_it(duo):
    _opened(duo)
    taken = _yield_by_jstale(duo)
    _restart_guest(duo)
    with duo.as_guest():
        assert duo.g.guest_jrn_ro()["e"] == taken, "после перезапуска гостя факт «только читаю» пропал"
        duo.g.guest_jrn_in("takeover", dict(REARM))
        assert _meta(duo) == ("self", "holder", taken + 1)


def test_a_repeated_rearm_does_nothing(duo):
    _opened(duo)
    taken = _yield_by_jstale(duo)
    with duo.as_guest():
        duo.g.guest_jrn_in("takeover", dict(REARM))
        assert duo.g.guest_jrn_take_tg()
        for _ in range(3):
            assert duo.g.guest_jrn_in("takeover", dict(REARM)) == []
        assert _meta(duo) == ("self", "holder", taken + 1), "повтор rearm поднял эпоху"
        assert not duo.g.guest_jrn_take_tg(), "повтор rearm заказал вебхук снова"


def test_rearm_of_the_holder_does_nothing(duo):
    _opened(duo)
    with duo.as_guest():
        before = _meta(duo)
        assert duo.g.guest_jrn_in("takeover", dict(REARM)) == []
        assert _meta(duo) == before and not duo.g.guest_jrn_take_tg()


def test_rearm_of_a_fenced_holder_does_nothing(duo):
    """Огороженный кворумом (старт после первого большинства) — держатель он сам: ограждение
    снимают состав и голоса, не слово администратора."""
    _opened(duo)
    with duo.as_guest():
        duo.g.rsv_update("rsv_qlog", armed={"e": int(duo.gdb.jrn_meta()["epoch"])})
    _restart_guest(duo)
    with duo.as_guest():
        duo.g.reserve_quorum_guest_start()
        before = _meta(duo)
        assert before[:2] == ("self", "follower"), "подготовка: гость не огорожен"
        assert duo.g.guest_jrn_ro() == {"e": 0}, "огороженный держатель назвал себя уступившим"
        assert duo.g.guest_jrn_in("takeover", dict(REARM)) == []
        assert _meta(duo) == before and not duo.g.guest_jrn_take_tg()


def test_rearm_without_a_yield_follows_the_ordinary_takeover_rules(duo):
    """Гость следует с начала переезда кнопкой (основа бота не передала): отметки уступки нет —
    как обычный `takeover`: эпоха + 1, вебхук; повтор — ничего."""
    duo.journal_on()
    duo.edit("Иван")
    duo.tick()
    duo.open_guest(button=True)
    with duo.as_guest():
        was = duo.gdb.jrn_meta()
        assert was["holder"] == "peer" and not duo.g._gj_yielded(), "подготовка: гость не следует или уже уступал"
        duo.g.guest_jrn_in("takeover", dict(REARM))
        assert _meta(duo) == ("self", "holder", int(was["epoch"]) + 1)
        assert duo.g.guest_jrn_take_tg()
        duo.g.guest_jrn_in("takeover", dict(REARM))
        assert _meta(duo)[2] == int(was["epoch"]) + 1


def test_rearm_with_an_insane_epoch_against_the_mark_does_nothing(duo):
    _opened(duo)
    with duo.as_guest():
        duo.gdb.jrn_adopt(5000, why="DUMMY: эпоха из сломанного слова")
        duo.g.rsv_update("rsv_qlog", yielded={"e": 1, "at": timeutil.now_iso()})
        assert duo.g.guest_jrn_in("takeover", dict(REARM)) == []
        assert _meta(duo) == ("peer", "follower", 5000), "эпоха вне разумного — а право записи взято"
        assert duo.g._gj_yielded() == 1, "отметка уступки снята без взятой эпохи"


@pytest.mark.parametrize("body", [{}, {"rearm": False}, {"rearm": "true"}, {"rearm": 1}])
def test_a_takeover_without_rearm_still_does_not_override_the_yield(duo, body):
    _opened(duo)
    taken = _yield_by_jstale(duo)
    with duo.as_guest():
        for _ in range(3):
            assert duo.g.guest_jrn_in("takeover", dict(body)) == []
        assert _meta(duo) == ("peer", "follower", taken), f"takeover {body} перекрыл эпоху основы"
        assert duo.g._gj_yielded() == taken and not duo.g.guest_jrn_take_tg()


# ── кворум: эпоха по решению администратора ──────────────────────────────────

def test_rearm_under_the_quorum_writes_without_votes_until_the_first_majority(services, monkeypatch, tmp_path):
    """Гость — лидер линии под кворумом; большинство под его эпохой уже было (правило в силе),
    проба принесла эпоху основы. `rearm` — то же решение о переезде: запись без голосов, машина
    лидера не ограждена, молчание голосующих не ограждает до первого большинства «да» под новой
    эпохой; после него — правило лидера как прежде."""
    from tests.integration.test_reserve_quorum_fence import MEMBERS, T_DOWN, W, _armed, _guest_with_epoch, _notes
    monkeypatch.setattr(rsvzone, "VAR_DIR", tmp_path)
    q = _guest_with_epoch(services, monkeypatch)
    conn = services.db._connection()
    conn.execute("UPDATE jrn_meta SET capture = 1 WHERE id = 1")      # гость с журналом
    conn.commit()
    services.reserve_quorum_guest_start()
    services.reserve_quorum_guest_in({"l": "a", "g": 1, "members": MEMBERS, "port": 8789})
    q.tick()
    q.probe("a1")
    q.probe("a2")
    q.tick()
    assert _armed(q), "подготовка: первого большинства под эпохой гостя не было"
    e = q.meta()[2]
    q.probe("a", e=e + 1)                                     # основа вернулась и взяла эпоху
    q.tick()
    assert q.meta() == ("peer", "follower", e + 1) and services.reserve_quorum_count()["role"] == "fenced"
    assert services.guest_jrn_in("takeover", dict(REARM)) == [("jro", {"e": 0, "rearm": True})]
    assert q.meta() == ("self", "holder", e + 2)
    acts = q.tick()
    assert services.reserve_quorum_count()["role"] == "lead", "машина лидера осталась ограждённой после rearm"
    assert not services.reserve_quorum_barred(), "загородка бота держит гостя после rearm"
    for _ in range(6):                                        # основа и её шлюзы молчат
        q.advance(W)
        acts += q.tick()
    assert q.meta() == ("self", "holder", e + 2), "молчание голосующих оградило эпоху по решению"
    assert _notes(acts, q) == [] and _armed(q).get("e") == e, "без голосов — Т-К7 или отметка первого большинства"
    q.probe("a1")
    q.probe("a2")
    assert _notes(q.tick(), q) == []
    assert _armed(q).get("e") == e + 2, "первое большинство под новой эпохой не отмечено"
    q.advance(W + 1)
    q.tick()
    q.advance(T_DOWN)
    q.tick()
    assert q.meta()[:2] == ("self", "follower"), "после первого большинства правило лидера не в силе"


# ── вернувшаяся основа: писатель один, её правки — хвостом ───────────────────

def _names(db) -> set[str]:
    return {c.name for c in db.list_clients()}


def _jtail_parts(duo) -> list[dict]:
    duo.a.__dict__.pop("_tail_sent_at", None)
    return [checked(k, b) for k, b in sends(duo.a.reserve_jrn_tick(), "jtail")]


def _a_to_guest(duo, kind: str, bodies: list[dict]) -> list[tuple]:
    at_b: list[tuple] = []
    for b in bodies:
        at_b += duo.b.reserve_jrn_in(kind, b)
    assert to_guest(at_b, kind), f"резерв не передал «{kind}» гостю: {at_b}"
    return duo.b_to_guest(at_b)


def test_after_rearm_the_returning_primary_follows_and_her_edits_come_to_the_guest_as_a_tail(duo):
    duo.journal_on()
    duo.edit("Иван")
    duo.tick()
    assert duo.a.db.jrn_meta()["acked"] == duo.a.db.jrn_last_i(), "подготовка: до аварии подтверждено не всё"
    duo.open_guest(button=False)
    with duo.as_guest():
        g_e = int(duo.gdb.jrn_meta()["epoch"])
    # основа ненадолго вернулась, взяла эпоху и успела решение под ней — и снова пропала
    duo.a.db.jrn_pass(holder="self", role="holder", why="DUMMY: основа взяла эпоху", epoch=g_e + 1)
    duo.edit("Пётр")
    with duo.as_guest():
        duo.g.reserve_quorum_adopt(g_e + 1, "DUMMY-voter")    # гость уступил по пробе
        ro = duo.g.guest_jrn_ro()
    duo.b.reserve_guest_ro_in(ro)
    seen = {"v": "down"}                                      # у мира пары резерва нет: живость — подменой
    duo.mp.setattr(duo.b, "reserve_peer_seen", lambda: seen["v"])
    took = duo.b.reserve_guest_rearm_take()
    assert took is not None, "кнопка при всех условиях не сработала"
    for kind, body in duo.b_to_guest([("guest", *took["word"])]):
        if kind == "jro":
            duo.b.reserve_guest_ro_in(body)
    assert duo.b.reserve_guest_ro_view() == {}
    with duo.as_guest():
        assert _meta(duo) == ("self", "holder", g_e + 2)
        duo.gdb.create_client("После", 1, _START, _FUTURE, "INV-DUMMY-AFTER")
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
    replies = _a_to_guest(duo, "jtail", _jtail_parts(duo))
    assert "Пётр" in _names(duo.gdb), "хвост основы не разобран гостем"
    duo.b_to_a(duo.guest_to_b(replies))
    assert duo.a.db.jrn_tail_rows(("wait", "hold")) == [], "основа не сняла хвост по ответу гостя"
    with duo.as_guest():
        msgs = duo.g.guest_jrn_tick()
    duo.b_to_guest(duo.a_to_b(duo.b_to_a(duo.guest_to_b(msgs))))
    assert {"После", "Пётр"} <= _names(duo.a.db), f"события гостя не дошли до основы: {_names(duo.a.db)}"
