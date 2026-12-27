"""Удержание хода, сменившегося другим. Откат из него сроком не судится и не хранится: запись снимается, и шлюз ведётся
по фактам — новее выпуска набора — возврат вслед за сервером тем же номером из того же удержания, иначе фиксация.
Посреди шага сменившегося хода фиксации нет: шаг ещё может кончиться выше сервера. Сданная фиксация будит такт —
отставший шлюз получает догон сразу, — несданная нет.

Цена ошибки: два отката подряд — и шлюз остаётся новее сервера молча, без кнопки и без удержания, из которого мог
вернуться; отставший шлюз на связи стоит на старой версии до чужого повода разбудить такт; такт будит сам себя без
конца.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from awgbot.agent.updates.store import RUN, Store
from awgbot.proto import events as ev
from tests5.kit import T0

from ._make import NEWER, OLDER, VERSION, Gw, moment, upd_ack
from .test_fleet_back import LONG_AGO, _fleet, _variants

JOB = "updates.fleet"


def _replaced(make, *, version: str, state: str, target: str = NEWER, prev: str = VERSION, pending: str = "",
              run_state: str = "done", others: tuple[Gw, ...] = ()):
    """Шлюз 1 (давно на связи версией `version`) держит удержание хода r1 к `target` — запись c1 в состоянии `state`,
    команда 31 минуту назад; последний ход — r2: зафиксирован на версии сервера или откачен."""
    u = _fleet(make, Gw(1, version=version, since=LONG_AGO), *others)
    u.api.check()
    store = Store(u.st.kernel)
    store.put_dict(RUN, {"id": "r2", "tag": "v" + (VERSION if run_state == "done" else NEWER), "prev": "v" + OLDER,
                         "state": run_state, "steps": [], "undo": 0, "revert_failed": []})
    store.gw_put(1, {"id": "c1", "run": "r1", "why": "fleet", "target": "v" + target, "prev": "v" + prev,
                     "state": state, "hold": True, "pending": pending, "at": moment(T0 - timedelta(minutes=31))})
    return u, store


def _reads(u) -> int:
    return len(u.p.host.calls_of("update.state"))


def _quiet(u) -> None:
    """Дальше — тихо: ни слов шлюзам, ни чтений службы хоста, ни побудок такта самим собой."""
    u.st.sched.run_woken()
    said, reads = len(u.p.fleet.said), _reads(u)
    for _ in range(4):
        assert u.st.sched.woken() == (), "такт будит сам себя"
        u.st.clock.shift(minutes=1)
        u.st.tick(JOB)
    assert len(u.p.fleet.said) == said and _reads(u) == reads, "закрытое удержание держит такт набора"


# ── откат из удержания сменившегося хода ─────────────────────────────────────

@pytest.mark.parametrize("pending", ["", "upd_revert"], ids=["handed_in", "not_handed_in"])
def test_a_gateway_newer_than_the_server_returns_from_the_hold_of_a_replaced_run(make, pending):
    u, store = _replaced(make, version=NEWER, state="reverting", pending=pending)
    u.st.tick(JOB)
    assert u.p.fleet.words("upd_commit") == [], "фиксация сняла у шлюза источник возврата"
    assert u.p.fleet.words("upd_revert") == [(1, {"id": "c1", "to": "v" + VERSION})]
    st = store.gw(1)
    assert (st["state"], st["why"], st["pending"]) == ("reverting", "back", "")
    upd_ack(u.st, 1, {"id": "c1"}, "reverted", version=VERSION)
    u.p.fleet.gws[1].version = VERSION
    assert _variants(u, ev.evt_gateway_followed) == ["down"]
    assert _variants(u, ev.evt_gateway_revert_failed) == [], "откат сменившегося хода рассужен по сроку"
    _quiet(u)


@pytest.mark.parametrize("pending", ["", "upd_revert"], ids=["handed_in", "not_handed_in"])
def test_a_gateway_at_the_release_gets_the_hold_of_a_replaced_run_committed(make, pending):
    u, store = _replaced(make, version=VERSION, state="reverting", pending=pending)
    u.st.tick(JOB)
    assert u.p.fleet.said == [(1, "upd_commit", {"id": "c1"})]
    st = store.gw(1)
    assert (st["state"], st["hold"], st["pending"]) == ("", False, ""), f"запись не закрыта: {st}"
    _quiet(u)


# ── шаг сменившегося хода в пути ─────────────────────────────────────────────

def _mid_step(make, *, target: str, prev: str):
    u, store = _replaced(make, version=prev, state="accepted", target=target, prev=prev, run_state="rolled_back")
    store.gw_put(1, {**store.gw(1), "at": moment()})
    u.st.tick(JOB)
    assert u.p.fleet.said == [], "шлюзу посреди шага дано слово"
    assert store.gw(1)["hold"], "удержание снято посреди шага"
    upd_ack(u.st, 1, {"id": "c1", "target": "v" + target}, "done", version=target)
    u.p.fleet.gws[1].version = target
    u.st.tick(JOB)
    return u


def test_a_step_of_a_replaced_run_ending_above_the_server_is_returned_from_the_hold(make):
    u = _mid_step(make, target=NEWER, prev=VERSION)
    assert u.p.fleet.said == [(1, "upd_revert", {"id": "c1", "to": "v" + VERSION})]


def test_a_step_of_a_replaced_run_ending_at_the_server_version_is_committed(make):
    u = _mid_step(make, target=VERSION, prev=OLDER)
    assert u.p.fleet.said == [(1, "upd_commit", {"id": "c1"})]


def test_the_return_waits_for_another_gateway_and_is_not_replaced_by_a_commit(make):
    """Второй шлюз посреди своей команды: возврат ждёт очереди, фиксации тем временем нет."""
    u, store = _replaced(make, version=NEWER, state="reverting", others=(Gw(2, version=NEWER, since=LONG_AGO),))
    cmd = {"id": "f2", "target": "v" + VERSION}
    store.gw_put(2, {**cmd, "run": "", "why": "back", "prev": "v" + NEWER, "state": "reverting", "pending": "",
                     "at": moment()})
    u.st.tick(JOB)
    assert u.p.fleet.said == [], "слово ушло, пока другой шлюз посреди своей команды"
    upd_ack(u.st, 2, cmd, "reverted", version=VERSION)
    u.p.fleet.gws[2].version = VERSION
    u.st.tick(JOB)
    assert u.p.fleet.said == [(1, "upd_revert", {"id": "c1", "to": "v" + VERSION})]


# ── сданная фиксация будит такт ──────────────────────────────────────────────

def _committed(make):
    """Последний ход r2 зафиксирован, фиксация удержания шлюзу 1 ещё не сдана."""
    u, store = _replaced(make, version=VERSION, state="done", target=VERSION, prev=OLDER)
    store.gw_put(1, {**store.gw(1), "run": "r2"})
    return u, store


def test_a_commit_handed_in_wakes_the_tick_once(make):
    u, store = _committed(make)
    u.st.tick(JOB)
    assert u.p.fleet.said == [(1, "upd_commit", {"id": "c1"})] and not store.gw(1)["hold"]
    assert u.st.sched.woken() == (JOB,), "сданная фиксация не разбудила такт"
    _quiet(u)


def test_a_commit_not_handed_in_or_a_revert_wakes_nothing(make):
    u, store = _committed(make)
    u.p.fleet.slots.reset("say").answer("say", False)
    u.st.tick(JOB)
    assert store.gw(1)["hold"] and u.st.sched.woken() == (), "несданная фиксация разбудила такт"
    u, _store = _replaced(make, version=NEWER, state="done")
    u.st.tick(JOB)
    assert [k for _s, k, _b in u.p.fleet.said] == ["upd_revert"]
    assert u.st.sched.woken() == (), "сданный возврат разбудил такт"
