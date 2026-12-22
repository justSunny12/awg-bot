"""Приветствие и команда, которую шлюз мог не получить (`sent`): повтор тем же номером даёт срок ответа от себя, один
раз на слово, — в ходе и вне хода; сдача отката снимает отметку повтора. Шаг хода повторяется, только пока его ход —
последний и идёт или зафиксирован; шаг хода в откате, откачённого, с неудавшимся откатом или сменившегося другим не
повторяется: шлюзу, которого не было дольше срока, приветствие его сбрасывает — дальше ведёт такт по фактам (откат из
удержания, фиксация, снятие удержания), — а не пропадавшего набор ждёт, как занятого. Молчание на такой шаг — сброс без
слова «не обновился… повторю»; ответ шлюза на шаг откаченного хода возвращает записи удержание.

Цена ошибки: шлюз, у которого связь пропала сразу после команды и вернулась позже срока, получает минуту — занятый
шлюз признан «не обновился», в ходе — откат всего парка вместе с сервером; мерцающая сессия бесконечно отодвигает
итог; повтор отката после повторённого шага срока не получает; шлюз, вернувшийся после отмены хода, ставит отменённый
выпуск, чтобы тут же его снять, или получает команду, когда после неудавшегося отката команд быть не должно; у шлюза
мигнула связь — повторённый ход даёт ему команду, пока он занят прежней, «занят» откатывает весь ход; шлюз, доделавший
отменённый шаг, теряет удержание и возвращается с ложным «последовал вниз»; обещан повтор, которого не будет.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from awgbot.agent.updates._fleet.state import gw
from awgbot.agent.updates.store import RUN, Store
from awgbot.proto import events as ev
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

def _lost_step(make, run_state: str, version: str = VERSION, *, was: str = "lost"):
    """Ход r1 до NEWER в состоянии `run_state`; шлюз 1 посреди его шага с удержанием (`was`): `lost` — пропал посреди
    хода (из `sent`); `freed` — срок от обрыва вышел вне хода; `sent` — не пропадал: ход ушёл в откат по неудаче другого
    шлюза, а сессия лишь мигнула."""
    u = _fleet(make, Gw(1, version=version, online=False))
    u.api.check()
    store = Store(u.st.kernel)
    store.put_dict(RUN, {"id": "r1", "tag": "v" + NEWER, "prev": "v" + VERSION, "state": run_state,
                         "steps": [["gw", 2, "v" + NEWER]], "undo": 0, "revert_failed": [], "failed_on": 2,
                         "reason": ""})
    store.gw_put(1, {"id": "c1", "run": "r1", "why": "fleet", "target": "v" + NEWER, "prev": "v" + VERSION,
                     "state": "lost", "lost_from": "sent", "hold": True, "at": moment(T0 - timedelta(hours=1))})
    if was != "lost":
        rec = store.gw(1)
        rec.pop("lost_from")
        store.gw_put(1, {**rec, "state": "sent", **({"freed": True, "off_since": moment(T0 - timedelta(minutes=50))}
                                                    if was == "freed" else {})})
    return u, store


@pytest.mark.parametrize("was, left", [("lost", ""), ("freed", ""), ("sent", "sent")])
@pytest.mark.parametrize("run_state", ["rolling_back", "rolled_back", "rollback_failed"])
def test_a_hello_drops_a_step_of_a_run_that_no_longer_leads_to_it(make, run_state, was, left):
    """Шлюзу, которого не было дольше срока, — сброс; не пропадавшему — ни повтора, ни сброса: он занят этим шагом."""
    u, store = _lost_step(make, run_state, was=was)
    at = store.gw(1)["at"]
    assert _back(u, 1, VERSION) == [], "приветствие повторило шаг хода, который его больше не ведёт"
    got = store.gw(1)
    assert got["state"] == left, "сброшен шаг не пропадавшего шлюза" if left else "шаг пропадавшего не сброшен"
    assert got["id"] == "c1" and got["hold"], "номер или удержание потеряны"
    if left:
        assert got["at"] == at, "срок ответа сдвинут без слова"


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
    приветствии нет, такт фиксирует удержание r1 прежним номером, сданная фиксация будит такт — догон новым номером
    без удержания, не дожидаясь нового приветствия."""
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
    assert u.st.sched.run_woken() == (JOB,), "сданная фиксация не разбудила такт"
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


# ── шлюз не пропадал: ждём его ответа ────────────────────────────────────────

def _cancelled_under(make, *gws: Gw, active: int | None = None, gone: int, busy: int):
    """Ход до NEWER: шлюзы идут по порядку, `gone` пропал посреди своего шага и отпущен по сроку, шаг ушёл `busy`;
    `gone` вернулся с неудачей — ход уходит в откат, пока `busy` ведёт свой шаг. Ответ — стенд, хранилище, шаг
    `busy`."""
    u = make(*gws, active=active)
    for v in (OLDER, VERSION, NEWER):
        u.p.gh.add(v)
    assert u.api.fleet_start("v" + NEWER)
    u.st.tick(JOB)
    s, cmd = u.p.fleet.words("upd")[-1]
    while s != gone:
        _done(u, s, cmd)
        u.st.tick(JOB)
        s, cmd = u.p.fleet.words("upd")[-1]
    u.p.fleet.gws[gone].online = False
    u.st.tick(JOB)
    u.st.clock.shift(minutes=16)
    step = _step(u, busy)
    _back(u, gone, VERSION)
    upd_ack(u.st, gone, cmd, "failed", version=VERSION, why=FAIL)
    assert u.api.run().state == "rolling_back"
    return u, Store(u.st.kernel), step


def test_a_gateway_with_a_blinked_session_finishes_the_cancelled_step_and_is_reverted_quietly(make):
    """Ход откачен, пока шлюз 2 проверяет свой шаг; сессия мигнула — слов нет, удержание на месте; шлюз доделал шаг —
    откат из удержания тем же номером, без «последовал вниз»."""
    u, store, step = _cancelled_under(make, Gw(1), Gw(2), gone=1, busy=2)
    u.st.tick(JOB)
    assert u.api.run().state == "rolled_back"
    assert _back(u, 2, VERSION) == []
    u.st.tick(JOB)
    got = store.gw(2)
    assert got["state"] == "sent" and got["hold"], "шаг занятого шлюза снят после мигнувшей сессии"
    upd_ack(u.st, 2, step, "accepted", version=VERSION)
    _done(u, 2, step)
    u.st.tick(JOB)
    assert u.p.fleet.words("upd_revert") == [(2, {"id": step["id"], "to": "v" + VERSION})], \
        "шлюз, доделавший отменённый шаг, не откачен из удержания тем же номером"
    upd_ack(u.st, 2, step, "reverted", version=VERSION)
    u.p.fleet.gws[2].version = VERSION
    u.st.tick(JOB)
    assert u.st.events.of(ev.evt_gateway_followed) == [], "тихий откат удержания дал слово"
    assert not store.gw(2)["hold"]


def test_a_retried_run_waits_for_the_gateway_still_busy_with_the_cancelled_step(make):
    u, _store, _cmd = _cancelled_under(make, Gw(1), Gw(2), gone=1, busy=2)
    u.st.tick(JOB)
    assert _back(u, 2, VERSION) == []
    sent = len(u.p.fleet.words("upd"))
    assert u.api.fleet_retry()
    u.st.tick(JOB)
    assert len(u.p.fleet.words("upd")) == sent, "повторённый ход дал команду, пока шлюз занят прежней"
    wait = u.api.plan().wait
    assert wait is not None and wait.why == "outside" and wait.slot == 2


def test_the_word_of_a_rollback_names_the_gateway_being_reverted(make):
    """Шлюз 1 (активный — последним) ждёт ответа на шаг, которого ход уже не ведёт; откатывают шлюз 2 — слово его."""
    u, store, _cmd = _cancelled_under(make, Gw(1), Gw(2), Gw(3), active=1, gone=3, busy=1)
    u.st.tick(JOB)
    assert [s for s, _ in u.p.fleet.words("upd_revert")] == [2] and store.gw(1)["state"] == "sent"
    said = [e for e in u.st.events.of(ev.evt_softwareUpdate_fleet_progress) if e.variant == "rolling_back"][-1]
    assert said.fields["slot"]["id"] == 2, "слово отката называет шлюз, который не откатывают"


# ── ответ на шаг откаченного хода возвращает удержание ───────────────────────

def test_an_answer_to_a_dropped_step_brings_the_hold_back(make):
    """Пропадавший шлюз: такт приветствия успел снять удержание раньше его `accepted`; ответ возвращает — откат тем же
    номером, без «последовал вниз»."""
    u, store = _lost_step(make, "rolled_back")
    cmd = {"id": "c1", "target": "v" + NEWER}
    _back(u, 1, VERSION)
    u.st.tick(JOB)
    assert not store.gw(1)["hold"]
    upd_ack(u.st, 1, cmd, "accepted", version=VERSION)
    assert store.gw(1)["hold"], "ответ на шаг откаченного хода не вернул удержание"
    _done(u, 1, cmd)
    u.st.tick(JOB)
    assert u.p.fleet.words("upd_revert") == [(1, {"id": "c1", "to": "v" + VERSION})]
    upd_ack(u.st, 1, cmd, "reverted", version=VERSION)
    assert u.st.events.of(ev.evt_gateway_followed) == []


@pytest.mark.parametrize("run_state", ["running", "done"])
def test_an_answer_brings_the_hold_back_only_after_a_rollback(make, run_state):
    """Граница: ход идёт или зафиксирован — удержание в записи сняла не догадка."""
    u, store = _lost_step(make, run_state)
    store.gw_put(1, {**store.gw(1), "state": "sent", "hold": False})
    u.p.fleet.gws[1].online = True
    upd_ack(u.st, 1, {"id": "c1", "target": "v" + NEWER}, "accepted", version=VERSION)
    assert store.gw(1)["state"] == "accepted" and not store.gw(1)["hold"]


def test_an_answer_to_a_step_of_a_replaced_run_brings_no_hold(make):
    """Граница: ход сменился другим (тоже откачен) — удержание прежнего хода уже решено без шлюза."""
    u, store = _lost_step(make, "rolled_back")
    store.put_dict(RUN, {**store.get_dict(RUN), "id": "r2"})
    store.gw_put(1, {**store.gw(1), "state": "", "hold": False})
    u.p.fleet.gws[1].online = True
    upd_ack(u.st, 1, {"id": "c1", "target": "v" + NEWER}, "accepted", version=VERSION)
    assert store.gw(1)["state"] == "accepted" and not store.gw(1)["hold"]


# ── срок молчания на шаг ─────────────────────────────────────────────────────

def _silent(make, *, run_id: str, run_state: str, target: str, version: str):
    """Шлюз 1 (давно на связи версией `version`) принял команду к `target` 31 минуту назад и молчит; последний ход —
    r1."""
    u = _fleet(make, Gw(1, version=version, since=LONG_AGO))
    u.api.check()
    store = Store(u.st.kernel)
    store.put_dict(RUN, {"id": "r1", "tag": "v" + target, "prev": "v" + version, "state": run_state, "steps": [],
                         "undo": 0, "revert_failed": [], "failed_on": 2 if run_state != "done" else "", "reason": ""})
    store.gw_put(1, {"id": "c1", "run": run_id, "why": "fleet" if run_id else "follow", "target": "v" + target,
                     "prev": "v" + version, "state": "accepted", "hold": bool(run_id),
                     "at": moment(T0 - timedelta(minutes=31))})
    u.st.tick(JOB)
    return u, store


def test_silence_on_a_step_of_a_rolled_back_run_is_not_a_promise_to_repeat(make):
    u, store = _silent(make, run_id="r1", run_state="rolled_back", target=NEWER, version=VERSION)
    assert u.st.events.of(ev.evt_gateway_catchup_failed) == [], "обещан повтор шага отменённого хода"
    got = store.gw(1)
    assert got["state"] == "" and not got["hold"] and not got.get("next_at") and not got.get("tries")
    reads = len(u.p.host.calls_of("update.state"))
    for _ in range(4):
        u.st.clock.shift(minutes=1)
        u.st.tick(JOB)
    assert len(u.p.host.calls_of("update.state")) == reads, "снятый шаг держит такт набора"


@pytest.mark.parametrize("run_id", ["r1", ""], ids=["last_done_run", "outside"])
def test_silence_on_a_command_still_led_is_told_with_a_retry(make, run_id):
    u, store = _silent(make, run_id=run_id, run_state="done", target=VERSION, version=OLDER)
    assert _variants(u, ev.evt_gateway_catchup_failed) == ["retry"]
    assert store.gw(1)["tries"] == 1
