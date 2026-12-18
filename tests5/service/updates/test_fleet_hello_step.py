"""Приветствие и команда, которую шлюз мог не получить (`sent`): повтор тем же номером даёт срок ответа от себя, один
раз на слово, — в ходе и вне хода; сдача отката снимает отметку повтора. Шаг хода повторяется, только пока его ход —
последний и идёт или зафиксирован; шаг хода в откате, откачённого, с неудавшимся откатом или сменившегося другим
приветствие сбрасывает — дальше ведёт такт по фактам (откат из удержания, фиксация, снятие удержания).

Цена ошибки: шлюз, у которого связь пропала сразу после команды и вернулась позже срока, получает минуту — занятый
шлюз признан «не обновился», в ходе — откат всего парка вместе с сервером; мерцающая сессия бесконечно отодвигает
итог; повтор отката после повторённого шага срока не получает; шлюз, вернувшийся после отмены хода, ставит отменённый
выпуск, чтобы тут же его снять, или получает команду, когда после неудавшегося отката команд быть не должно.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from awgbot.agent.updates._fleet.state import gw
from awgbot.agent.updates.store import RUN, Store
from tests5.kit import T0

from ._make import NEWER, OLDER, VERSION, Gw, accept_apply, bare, moment, rider, upd_ack
from .test_fleet_back import FAIL, _done, _fleet, _outside, _step, _variants

JOB = "updates.fleet"
LONG_AGO = T0 - timedelta(hours=1)


def _now(u) -> str:
    return moment(u.st.clock.now())


def _back(u, slot: int, version: str) -> list[tuple[str, dict]]:
    """Шлюз `slot` снова на связи (сессия открыта сейчас) и поздоровался версией `version`."""
    u.p.fleet.gws[slot].online = True
    u.p.fleet.gws[slot].since = u.st.clock.now()
    return [(k, dict(b)) for k, b in rider(u.st).opened(slot, version)]


# ── срок от повтора ──────────────────────────────────────────────────────────

def test_in_a_run_a_late_hello_gives_the_resent_command_its_own_term(make):
    """Следование ушло, сессия оборвалась, ход отпустил шлюз по сроку и повёл второй; шлюз вернулся на 29:30 от
    команды и ещё проверяет: повтор тем же номером даёт срок от себя — через минуту ход не даёт ему новой команды и
    стоит за ним, ступени сервера нет."""
    u = make(Gw(1, version=OLDER), Gw(2, version=VERSION))
    for v in (OLDER, VERSION):
        u.p.gh.add(v)
    u.api.check()
    c = u.api._c
    u.st.tick(JOB)
    (_s, first), = u.p.fleet.words("upd")
    u.p.fleet.gws[1].online = False
    rider(u.st).closed(1)
    u.st.tick(JOB)
    u.p.gh.add(NEWER)
    accept_apply(u.p)
    assert u.api.fleet_start("v" + NEWER)
    u.st.tick(JOB)
    u.st.clock.shift(minutes=16)
    u.st.tick(JOB)
    (s2, step2), = u.p.fleet.words("upd")[1:]
    assert s2 == 2, "ход не повёл второй шлюз после отпуска первого"
    u.st.clock.shift(minutes=13, seconds=30)
    upd_ack(u.st, 2, step2, "accepted", version=VERSION)
    assert _back(u, 1, OLDER) == [("upd", dict(first))], "приветствие не повторило команду тем же номером"
    assert gw(c, 1)["at"] == _now(u), "повтор не дал срока от себя"
    u.st.tick(JOB)
    u.st.clock.shift(seconds=61)
    u.st.tick(JOB)
    upd_ack(u.st, 2, step2, "done", version=NEWER)
    u.p.fleet.gws[2].version = NEWER
    u.st.tick(JOB)
    assert len(u.p.fleet.words("upd")) == 2, "ход дал команду шлюзу, повтор которому ещё в сроке"
    assert gw(c, 1)["id"] == first["id"] and gw(c, 1)["state"] == "sent"
    wait = u.api.plan().wait
    assert wait is not None and wait.why == "outside" and wait.slot == 1
    assert u.p.host.calls_of("update.apply") == [], "ступень сервера пошла, пока шлюз ведёт свою команду"
    assert u.api.run().state == "running"


def test_outside_a_run_a_late_hello_gives_the_resent_command_its_own_term(make):
    """Команда вне хода ушла 45 минут назад; шлюз вернулся: повтор даёт срок от себя — через минуту не «не обновился»,
    через срок от повтора без ответа — один повтор по срокам."""
    u = _outside(make, LONG_AGO)
    assert [(k, b["id"]) for k, b in _back(u, 1, VERSION)] == [("upd", "c1")], "приветствие не повторило команду"
    assert Store(u.st.kernel).gw(1)["at"] == _now(u)
    u.st.tick(JOB)
    u.st.clock.shift(seconds=61)
    u.st.tick(JOB)
    assert _variants(u, "evt_gateway_catchup_failed") == [], "вернувшийся шлюз признан молчащим через минуту"
    u.st.clock.shift(minutes=29)
    u.st.tick(JOB)
    assert _variants(u, "evt_gateway_catchup_failed") == ["retry"], "через срок от повтора неудача не признана"


def test_a_flickering_session_moves_the_term_of_a_resent_command_once(make):
    """Второе приветствие слово повторяет, но срок не отодвигает: неудача — через срок от первого повтора."""
    u = _outside(make, LONG_AGO)
    store = Store(u.st.kernel)
    _back(u, 1, VERSION)
    first = store.gw(1)["at"]
    u.st.clock.shift(minutes=20)
    assert [k for k, _ in _back(u, 1, VERSION)] == ["upd"], "второе приветствие не повторило слово"
    assert store.gw(1)["at"] == first, "срок отодвинут вторым приветствием"
    u.st.clock.shift(minutes=11)
    u.st.tick(JOB)
    assert _variants(u, "evt_gateway_catchup_failed") == ["retry"], "через срок от первого повтора неудачи нет"


def test_a_revert_handed_in_after_a_resent_step_gets_its_own_resent_term(make):
    """Шаг хода повторён приветствием, шлюз ответил `done`, второй отказал — откат удержания сдан тем же номером и
    не дошёл: его повтор приветствием даёт срок от себя."""
    u = _fleet(make, Gw(1), Gw(2))
    assert u.api.fleet_start("v" + NEWER)
    step1 = _step(u, 1)
    assert [k for k, _ in _back(u, 1, VERSION)] == ["upd"]
    store = Store(u.st.kernel)
    assert store.gw(1).get("resent") == step1["id"]
    _done(u, 1, step1)
    upd_ack(u.st, 2, _step(u, 2), "failed", version=VERSION, why=FAIL)
    u.st.tick(JOB)
    (_s, body), = u.p.fleet.words("upd_revert")
    assert body["id"] == step1["id"]
    u.st.clock.shift(minutes=10)
    assert [k for k, _ in _back(u, 1, NEWER)] == ["upd_revert"], "приветствие не повторило откат"
    assert store.gw(1)["at"] == _now(u), "повтор сданного отката не дал срока от себя"


# ── шаг хода, который его больше не ведёт ────────────────────────────────────

def _lost_step(make, run_state: str, version: str = VERSION, *, lost: bool = True):
    """Ход r1 до NEWER в состоянии `run_state`; шлюз 1 посреди его шага с удержанием: пропал (`lost` из `sent`) или,
    при `lost=False`, был на связи в `sent` без отметки обрыва (ход ушёл в откат по неудаче другого шлюза)."""
    u = _fleet(make, Gw(1, version=version, online=False))
    u.api.check()
    store = Store(u.st.kernel)
    store.put_dict(RUN, {"id": "r1", "tag": "v" + NEWER, "prev": "v" + VERSION, "state": run_state,
                         "steps": [["gw", 2, "v" + NEWER]], "undo": 0, "revert_failed": [], "failed_on": 2,
                         "reason": ""})
    store.gw_put(1, {"id": "c1", "run": "r1", "why": "fleet", "target": "v" + NEWER, "prev": "v" + VERSION,
                     "state": "lost", "lost_from": "sent", "hold": True, "at": moment(T0 - timedelta(hours=1))})
    if not lost:
        rec = store.gw(1)
        rec.pop("lost_from")
        store.gw_put(1, {**rec, "state": "sent"})
    return u, store


@pytest.mark.parametrize("lost", [True, False], ids=["lost", "sent"])
@pytest.mark.parametrize("run_state", ["rolling_back", "rolled_back", "rollback_failed"])
def test_a_hello_drops_a_step_of_a_run_that_no_longer_leads_to_it(make, run_state, lost):
    u, store = _lost_step(make, run_state, lost=lost)
    assert _back(u, 1, VERSION) == [], "приветствие повторило шаг хода, который его больше не ведёт"
    got = store.gw(1)
    assert got["state"] == "" and got["id"] == "c1" and got["hold"], "сброс не мягкий: номер или удержание потеряны"


def test_after_the_rollback_a_dropped_step_at_the_old_version_only_loses_the_hold(make):
    u, store = _lost_step(make, "rolled_back")
    _back(u, 1, VERSION)
    u.st.tick(JOB)
    assert u.p.fleet.words("upd") == [] and u.p.fleet.words("upd_revert") == [], "шлюзу на прежней версии дано слово"
    assert not store.gw(1)["hold"], "удержание шлюза на прежней версии не снято"


def test_after_the_rollback_a_dropped_step_already_applied_is_reverted_from_the_hold(make):
    u, store = _lost_step(make, "rolled_back", version=NEWER)
    _back(u, 1, NEWER)
    u.st.tick(JOB)
    assert u.p.fleet.words("upd") == []
    assert [dict(b) for _, b in u.p.fleet.words("upd_revert")] == [{"id": "c1", "to": "v" + VERSION}], \
        "шлюз, обновившийся без связи, не откачен из удержания тем же номером"


def test_a_step_of_a_replaced_run_is_dropped_then_committed_and_caught_up(make):
    """Ход r1 сменился ходом r2, тот зафиксирован на версии сервера; шлюз ниже вернулся посреди шага r1: слов в
    приветствии нет, такт фиксирует удержание r1 прежним номером; следующий такт делом (приветствие) — догон новым
    номером без удержания."""
    u = _fleet(make, Gw(1, version=OLDER, online=False))
    u.api.check()
    store = Store(u.st.kernel)
    store.put_dict(RUN, {"id": "r2", "tag": "v" + VERSION, "prev": "v" + OLDER, "state": "done", "steps": [],
                         "undo": 0, "revert_failed": []})
    store.gw_put(1, {"id": "c0", "run": "r1", "why": "fleet", "target": "v" + VERSION, "prev": "v" + OLDER,
                     "state": "lost", "lost_from": "sent", "hold": True, "at": moment(T0 - timedelta(hours=1))})
    assert _back(u, 1, OLDER) == [], "приветствие повторило шаг сменившегося хода"
    u.st.tick(JOB)
    assert [dict(b) for _, b in u.p.fleet.words("upd_commit")] == [{"id": "c0"}]
    assert _back(u, 1, OLDER) == []
    u.st.tick(JOB)
    (_s, body), = u.p.fleet.words("upd")
    assert body["id"] != "c0" and bare(body["target"]) == VERSION
    got = store.gw(1)
    assert got["state"] == "sent" and not got["hold"] and not got["run"]


def test_a_hello_resends_a_step_of_the_last_run_that_is_done(make):
    """Граница: шаг зафиксированного последнего хода приветствие повторяет тем же номером."""
    u = _fleet(make, Gw(1, version=OLDER, online=False))
    u.api.check()
    store = Store(u.st.kernel)
    store.put_dict(RUN, {"id": "r1", "tag": "v" + VERSION, "prev": "v" + OLDER, "state": "done",
                         "steps": [["gw", 1, "v" + VERSION]], "undo": 0, "revert_failed": []})
    store.gw_put(1, {"id": "c1", "run": "r1", "why": "fleet", "target": "v" + VERSION, "prev": "v" + OLDER,
                     "state": "sent", "hold": True, "at": moment(T0 - timedelta(hours=1))})
    words = _back(u, 1, OLDER)
    assert [(k, b["id"]) for k, b in words] == [("upd", "c1")], "шаг зафиксированного хода не повторён"
    assert store.gw(1)["state"] == "sent"
