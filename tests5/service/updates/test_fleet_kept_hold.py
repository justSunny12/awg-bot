"""Удержание, оставшееся у шлюза после неудавшегося отката (`kept`): сервер его не ведёт, но фиксирует, когда парк дошёл
до версии шлюза, — тактом, зафиксировавшим новый ход, или по приветствию; пока шлюз новее сервера, удержание лежит — это
его источник возврата. Новый ход тоже отменён — шлюз возвращается вслед за сервером ещё раз. Близнец у сервера: ход без
его шага тоже фиксирует сервер.

Цена ошибки: рекомендованный путь «🔁 Повторить» каждый раз оставляет на шлюзе прежнюю версию и копию базы с ключами без
срока, а убрать их руками на шлюзе нечем; зафиксированный раньше времени шлюз теряет единственный путь назад; слово
«зафиксировать» повторяется каждым тактом.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.updates.store import RUN, Store
from awgbot.proto import events as ev
from awgbot.proto.errors import HostRefusal
from tests5.kit import T0

from ._make import NEWER, NEWEST, OLDER, VERSION, Gw, accept_apply, moment, release_as, rider, upd_ack
from .test_fleet_back import FAIL, LONG_AGO, _done, _fleet, _step, _variants
from .test_fleet_not_back import _after_run, _answer
from .test_fleet_replaced_hold import _quiet

JOB = "updates.fleet"
C1 = [(1, {"id": "c1"})]


def _commits(u) -> list:
    return u.p.fleet.words("upd_commit")


def _server_commits(u) -> int:
    return len(u.p.host.calls_of("update.commit"))


def _stayed(make, how: str = "answer"):
    """Ход r1 до NEWER откачен, шлюз 1 с него не вернулся: ответил сам или промолчал весь срок."""
    u, store = _after_run(make, minutes=1 if how == "answer" else 31)
    if how == "answer":
        _answer(u, "revert_failed", {"c": "revert"})
    u.st.tick(JOB)
    assert store.gw(1)["state"] == "revert_failed" and not store.gw(1)["hold"]
    return u, store


def _record(make, *, version: str, run_state: str, **rec):
    """Запись шлюза 1 (версией `version`) об откате хода r1, который не удался; последний ход — r2."""
    u = _fleet(make, Gw(1, version=version, since=LONG_AGO))
    u.api.check()
    store = Store(u.st.kernel)
    store.put_dict(RUN, {"id": "r2", "tag": "v" + (NEWER if run_state == "rolled_back" else VERSION),
                         "prev": "v" + OLDER, "state": run_state, "steps": [], "undo": 0, "revert_failed": []})
    store.gw_put(1, {"id": "c1", "run": "r1", "why": "fleet", "target": "v" + NEWER, "prev": "v" + VERSION,
                     "state": "revert_failed", "hold": False, "kept": True, "pending": "",
                     "at": moment(T0 - timedelta(hours=1)), **rec})
    return u, store


def _new_run_commits(u, store) -> None:
    """Повторный ход r2 до NEWER дошёл до фиксации: сервер уже на выпуске хода, шага сервера в нём не было."""
    release_as(u.monkeypatch, NEWER)
    u.p.host.reset("update.commit").answer("update.commit", None)
    store.put_dict(RUN, {"id": "r2", "tag": "v" + NEWER, "prev": "v" + VERSION, "state": "running", "steps": [],
                         "undo": 0, "revert_failed": [], "failed_on": "", "reason": ""})
    u.st.tick(JOB)
    assert u.api.run().state == "done"


def _closed(store) -> None:
    st = store.gw(1)
    assert (st["state"], st["hold"], st["pending"], st["error"]) == ("", False, "", "") and "kept" not in st, \
        f"запись о закрытом удержании осталась: {st}"


# ── новый ход зафиксирован ───────────────────────────────────────────────────

def test_a_retried_run_commits_the_gateway_that_did_not_return(make):
    """Весь путь: откат в ходе не удался, «🔁 Повторить», шлюз уже на выпуске — шага ему нет, фиксация есть, номером
    прежней команды; фиксация сервера — одна."""
    u = _fleet(make, Gw(1), Gw(2))
    store = Store(u.st.kernel)
    assert u.api.fleet_start("v" + NEWER)
    first = _step(u, 1)
    _done(u, 1, first)
    upd_ack(u.st, 2, _step(u, 2), "failed", version=VERSION, why=FAIL)
    u.st.tick(JOB)
    upd_ack(u.st, 1, first, "revert_failed", version=NEWER, why={"c": "revert"})
    u.st.tick(JOB)
    assert u.api.run().state == "rollback_failed"
    assert store.gw(1)["kept"] and not store.gw(1)["hold"]
    assert u.api.fleet_retry()
    accept_apply(u.p)
    second = _step(u, 2)
    _done(u, 2, second)
    u.st.tick(JOB)                                        # ступень сервера
    release_as(u.monkeypatch, NEWER)
    u.p.host.answer("update.commit", None)
    u.restart()
    u.st.tick(JOB)
    assert u.api.run().state == "done"
    assert sorted(_commits(u), key=lambda w: w[0]) == [(1, {"id": first["id"]}), (2, {"id": second["id"]})]
    assert [s for s, _ in u.p.fleet.words("upd")].count(1) == 1, "шлюзу на выпуске хода дан шаг"
    _closed(store)
    _quiet(u)
    assert _server_commits(u) == 1


@pytest.mark.parametrize("how", ["answer", "silence"])
def test_a_gateway_that_stayed_after_the_run_waits_for_the_fleet_to_reach_it(make, how):
    u, store = _stayed(make, how)
    assert store.gw(1)["kept"], "оставшееся удержание забыто"
    u.st.tick(JOB)
    assert u.p.fleet.said == [], "шлюзу новее сервера дано слово"
    _new_run_commits(u, store)
    assert _commits(u) == C1
    _closed(store)
    _quiet(u)


def test_a_gateway_away_at_the_commit_gets_it_on_its_hello(make):
    u, store = _stayed(make)
    gw = u.p.fleet.gws[1]
    gw.online = False
    _new_run_commits(u, store)
    assert _commits(u) == [] and store.gw(1)["kept"]
    gw.online = True
    rider(u.st).opened(1, NEWER)
    say = u.p.fleet.slots.reset("say")
    say.answer("say", False)
    u.st.tick(JOB)
    assert store.gw(1)["pending"] == "upd_commit" and store.gw(1)["kept"], "несданная фиксация сочтена сданной"
    u.p.fleet.slots.reset("say").answer_with("say", u.p.fleet._say)
    u.st.tick(JOB)
    assert _commits(u) == C1, "несданная фиксация не повторена тактом"
    _closed(store)
    _quiet(u)


def test_a_server_updated_past_the_run_commits_the_gateway_on_its_hello(make):
    u, store = _stayed(make)
    release_as(u.monkeypatch, NEWER)
    u.p.marks.installed("v" + NEWER)
    u.restart()
    rider(u.st).opened(1, NEWER)
    u.st.tick(JOB)
    assert _commits(u) == C1 and u.api.run().state == "rolled_back"
    _closed(store)


# ── рано или не о чем ────────────────────────────────────────────────────────

def test_a_gateway_newer_than_the_server_keeps_its_way_back(make):
    u, store = _stayed(make)
    rider(u.st).opened(1, NEWER)
    u.st.tick(JOB)
    _quiet(u)
    assert u.p.fleet.said == [] and store.gw(1)["kept"], "у шлюза новее сервера снят источник возврата"


def test_a_run_that_stops_below_the_gateway_does_not_commit_it(make):
    """Новый ход дошёл до версии ниже шлюза: фиксация сняла бы источник, из которого его тут же возвращают."""
    u, store = _record(make, version=NEWEST, run_state="rolled_back")
    u.p.gh.add(NEWEST)
    u.api.check()
    _new_run_commits(u, store)
    assert _commits(u) == [] and store.gw(1)["kept"], "зафиксирован шлюз новее выпуска хода"
    rider(u.st).opened(1, NEWEST)
    u.st.tick(JOB)
    assert _commits(u) == [] and [b["to"] for _s, b in u.p.fleet.words("upd_revert")] == ["v" + NEWER]


def test_a_late_return_leaves_nothing_to_commit(make):
    """Поздний `reverted` после суждения по сроку: прежнее у шлюза стало нынешним."""
    u, store = _stayed(make, "silence")
    _answer(u, "reverted")
    u.p.fleet.gws[1].version = VERSION
    assert "kept" not in store.gw(1)
    rider(u.st).opened(1, VERSION)
    u.st.tick(JOB)
    assert _commits(u) == []


def test_a_record_without_the_mark_is_left_alone(make):
    """Запись прежнего вида (в том числе перенесённая с 4.2.0): о чём фиксация, не известно."""
    u, store = _record(make, version=VERSION, run_state="done", kept=False)
    u.st.tick(JOB)
    assert u.p.fleet.said == []
    _quiet(u)


# ── ход сменился другим ──────────────────────────────────────────────────────

def test_a_gateway_below_the_release_is_committed_and_then_caught_up(make):
    u, store = _record(make, version=OLDER, run_state="done")
    u.st.tick(JOB)
    assert u.p.fleet.said == [(1, "upd_commit", {"id": "c1"})]
    assert u.st.sched.run_woken() == (JOB,)
    (_s, body), = u.p.fleet.words("upd")
    assert body["id"] != "c1" and body["target"] == "v" + VERSION
    assert "kept" not in store.gw(1)


def _led_down_again(make):
    """Повторный ход тоже отменён: шлюз, всё ещё новее сервера, ведётся вниз новым номером из того же удержания."""
    u, store = _record(make, version=NEWER, run_state="rolled_back")
    u.st.tick(JOB)
    (_s, body), = u.p.fleet.words("upd_revert")
    assert body["id"] != "c1" and body["to"] == "v" + VERSION and _commits(u) == []
    assert store.gw(1)["why"] == "back" and store.gw(1)["kept"], "возврат забыл об удержании, из которого идёт"
    return u, store, body


def test_a_second_cancelled_run_leads_the_gateway_down_from_the_same_hold(make):
    u, store, body = _led_down_again(make)
    upd_ack(u.st, 1, body, "reverted", version=VERSION)
    u.p.fleet.gws[1].version = VERSION
    assert _variants(u, ev.evt_gateway_followed) == ["down"] and "kept" not in store.gw(1)
    u.st.tick(JOB)
    assert _commits(u) == []


def test_a_gateway_that_did_not_follow_the_server_down_is_committed_when_the_server_reaches_it(make):
    u, store, body = _led_down_again(make)
    upd_ack(u.st, 1, body, "revert_failed", version=NEWER, why={"c": "revert"})
    assert _variants(u, ev.evt_gateway_revert_failed) == ["back"] and store.gw(1)["kept"]
    release_as(u.monkeypatch, NEWER)
    rider(u.st).opened(1, NEWER)
    u.st.tick(JOB)
    assert _commits(u) == [(1, {"id": body["id"]})]
    _closed(store)


def test_after_the_commit_the_gateway_can_be_led_down_again(make):
    """Закрытый итог не запрещает возврат: сервер снова ниже — шлюз ведётся за ним."""
    u, store = _stayed(make)
    _new_run_commits(u, store)
    u.st.sched.run_woken()
    release_as(u.monkeypatch, VERSION)
    rider(u.st).opened(1, NEWER)
    u.st.tick(JOB)
    (_s, body), = u.p.fleet.words("upd_revert")
    assert body["id"] != "c1" and body["to"] == "v" + VERSION


# ── сервер ───────────────────────────────────────────────────────────────────

def test_a_run_without_a_server_step_commits_the_server_and_repeats_a_refusal(make):
    """Сервер не вернулся в отменённом ходе и стоит на выпуске с удержанием: повторный ход шага ему не даёт, но
    фиксирует; отказ службы хоста — повтор тактом."""
    u = _fleet(make, Gw(1, version=NEWER, since=LONG_AGO))
    u.api.check()
    store = Store(u.st.kernel)
    release_as(u.monkeypatch, NEWER)
    refused = [HostRefused(HostRefusal(op="update.commit", code="busy", why="job", detail="", path=""))]

    def commit(*_a, **_k):
        if refused:
            raise refused.pop()
    u.p.host.answer_with("update.commit", commit)
    store.put_dict(RUN, {"id": "r2", "tag": "v" + NEWER, "prev": "v" + VERSION, "state": "running", "steps": [],
                         "undo": 0, "revert_failed": [], "failed_on": "", "reason": ""})
    u.st.tick(JOB)
    assert _server_commits(u) == 1 and store.get_dict(RUN)["commit_at"]
    u.st.tick(JOB)
    assert _server_commits(u) == 2 and not store.get_dict(RUN).get("commit_at")
    _quiet(u)
    assert _server_commits(u) == 2, "фиксация сервера повторяется без конца"
