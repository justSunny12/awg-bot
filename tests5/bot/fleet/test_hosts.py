"""Что с каждым хостом при обновлении парка: состояние шлюза и сервера AWG по фактам хода.

Цена ошибки: «обновлён» о хосте на прежней версии или «возвращается» о том, кто вернулся; администратор повторит ход,
который повторять не надо, либо решит, что всё в порядке, когда шлюз остался на новой версии.
"""
from __future__ import annotations

import pytest

from awgbot.agent.updates.model import FleetGw, GwStep, Plan, Reason, Run, RunStep, Wait
from awgbot.bot.fleet import hosts
from awgbot.render import hosts as words

OLD, NEW, RUN = "v5.0.0", "v5.0.1", "a1b2"
WHY = Reason(why="gateway", code="busy")


def step(state, *, hold=False, run=RUN, why="fleet", target=NEW, prev=OLD, error=None):
    return GwStep(run=run, target=target, prev=prev, state=state, step="", error=error, why=why, hold=hold)


def gw(st=None, *, slot=1, version=OLD, online=True, participant=None):
    return FleetGw(slot=slot, version=version, online=online, active=False, release=True,
                   participant=online if participant is None else participant, step=st)


def run(state="running", steps=(), *, undo=None, server_step=None, **kw):
    made = [RunStep(slot=s, tag=NEW) for s in steps]
    base = dict(id=RUN, tag=NEW, prev=OLD, state=state, at=None, steps=made, undo=len(made) if undo is None else undo, n=0,
                total=0, failed_main=False, failed_slot=None, reason=None, revert_failed_main=False, revert_failed=[],
                reason_main=None, main_undone=False, restored=False, server_step=server_step)
    return Run(**{**base, **kw})


def plan(server=OLD, *, settled=True, wait=None):
    return Plan(release=OLD, tag=NEW, body="", goal="", server=server, settled=settled, wait=wait, expect=None, blocked=None, obstacles=[])


@pytest.mark.parametrize("state, g, want", [
    ("running", gw(), "queue"),
    ("running", gw(step("queued")), "queue"),
    ("running", gw(step("sent")), "updating"),
    ("running", gw(step("accepted")), "updating"),
    ("running", gw(step("accepted"), online=False), "updating"),            # перезагружается посреди установки
    ("running", gw(step("done"), version=NEW), "done"),
    ("running", gw(step("done"), version=NEW, online=False), "away"),      # и сделавший шаг держит ход
    ("running", gw(step("done", run="old")), "queue"),                      # запись прежнего хода о нынешнем не судит
    ("running", gw(online=False), "away"),
    ("running", gw(version=NEW), "old"),
    ("running", gw(version=NEW, online=False), "away"),
    ("running", gw(participant=False), ""),                                 # чужая линия или сборка не из выпуска
    ("running", gw(version="", participant=False), ""),
    ("rolling_back", gw(step("done"), version=NEW), "done"),                # до него откат ещё не дошёл
    ("rolling_back", gw(step("done"), version=NEW, online=False), "absent"),
    ("rolling_back", gw(step("reverting"), version=NEW), "reverting"),
    ("rolling_back", gw(step("reverted")), "reverted"),
    ("rolling_back", gw(step("failed", error=WHY)), "failed"),
    ("rolling_back", gw(), "old"),                                          # очереди больше нет
    ("rolling_back", gw(online=False), "stayed"),
    ("rolling_back", gw(step("accepted"), online=False), "lost_back"),      # на связи его вернут, а не доведут
    ("rolled_back", gw(step("done", hold=True), version=NEW), "done"),
    ("rollback_failed", gw(step("done", hold=True), version=NEW), "absent"),    # откат пропустил, хоть и вернулся на связь
    ("rolled_back", gw(step("rolled_back", error=WHY)), "failed"),
    ("rolled_back", gw(step("refused", error=WHY)), "failed"),
    ("rolled_back", gw(online=False), "stayed"),
    ("rollback_failed", gw(step("revert_failed", error=WHY), version=NEW), "rfailed"),
    ("done", gw(online=False), "stayed"),
])
def test_a_gateway_in_the_run(state, g, want):
    assert hosts.gateway(g, run(state), NEW).state == want


def test_the_gateways_stay_with_the_server_that_did_not_return():
    r = run("rollback_failed", (1, None), undo=0, revert_failed_main=True)
    for online in (True, False):
        assert hosts.gateway(gw(step("done", hold=True), version=NEW, online=online), r, NEW).state == "done"


@pytest.mark.parametrize("g, want", [
    (gw(), ""),                                                             # отстал, но на связи: версия видна и так
    (gw(online=False), "offline"),
    (gw(version=NEW, online=False), ""),
    (gw(version="", online=False), ""),                                     # версии не знаем — «отстаёт» не говорим
    (gw(step("failed", run=RUN, error=WHY)), ""),                           # итог кончившегося хода — слова самого хода
    (gw(step("revert_failed", error=WHY), version=NEW), "rfailed"),
    (gw(step("revert_failed", error=WHY), version=OLD), ""),                # вернули руками
])
def test_a_gateway_outside_a_run(g, want):
    assert hosts.gateway(g, None, NEW).state == want


def test_a_gateway_following_the_server_back_names_where_it_goes():
    # у возврата вслед за сервером цель — прежний выпуск, а стоит шлюз на более новом
    for state in ("reverting", "revert_failed"):
        got = hosts.gateway(gw(step(state, run="", why="back", target=OLD, prev=NEW, error=WHY), version=NEW), None, OLD)
        assert (got.tag, got.prev) == (NEW, OLD)


def test_the_reason_comes_with_the_state():
    assert hosts.gateway(gw(step("failed", error=WHY)), run("rolled_back"), NEW).reason is WHY


@pytest.mark.parametrize("r, p, want", [
    (run(), plan(), "queue"),
    (run(), plan(wait=Wait(why="reconnect")), "wait"),
    (run(steps=[None], server_step="apply"), plan(), "updating"),
    (run(steps=[None]), plan(), "updating"),                                # ступень отдана, версия ещё прежняя
    (run(steps=[None]), plan(NEW, settled=False), "updating"),              # новая версия ещё не подтвердила жизнь
    (run(steps=[1, None]), plan(NEW), "done"),
    (run(steps=[1]), plan(NEW), "done"),                                    # сервер уже стоял на выпуске
    (run("done", steps=[1, None]), plan(NEW), "done"),
    (run("rolling_back", steps=[1]), plan(), "old"),                        # сервера ход не касался
    (run("rolling_back", steps=[1, None]), plan(NEW), "next"),
    (run("rolling_back", steps=[1, None, 2]), plan(NEW), "turn"),
    (run("rolling_back", steps=[None, 2]), plan(NEW), "last"),
    (run("rolling_back", steps=[None, None]), plan(NEW), "next"),           # две ступени возвращаются одним откатом
    (run("rolling_back", steps=[1, None], server_step="revert", main_undone=True), plan(NEW), "reverting"),
    (run("rolling_back", steps=[1, None], main_undone=True, undo=1), plan(), "reverted"),
    (run("rolling_back", steps=[1], failed_main=True, reason=Reason(why="server_silent")), plan(), "failed"),    # сторож вернул
    (run("rolling_back", steps=[1], failed_main=True, reason=Reason(why="server_apply_failed")), plan(), "kept"),
    (run("rolled_back", steps=[1, None], main_undone=True, undo=0), plan(), "reverted"),
    (run("rollback_failed", steps=[1, None], main_undone=True, undo=0, revert_failed_main=True), plan(NEW), "rfailed"),
])
def test_the_server_in_the_run(r, p, want):
    assert hosts.server(r, p).state == want


def test_a_server_on_an_intermediate_release_is_still_updating():
    r = run(steps=[1, None], tag="v5.0.2")
    assert hosts.server(r, plan(NEW)).state == "updating"


def test_who_was_touched_counts_the_gateway_the_run_broke_on_and_drops_the_named():
    assert hosts.touched(run(steps=[1, None])) == (True, 1)
    assert hosts.touched(run(steps=[], failed_slot=2)) == (False, 1)
    assert hosts.touched(run(steps=[1, 2, None]), without={2}, main=False) == (False, 1)
    # ступень сервера не запустилась — он не менялся; вернул его сторож — менялся, хоть шага уже и нет
    assert hosts.touched(run(steps=[1], failed_main=True, reason=Reason(why="server_apply_failed"))) == (False, 1)
    assert hosts.touched(run(steps=[1], failed_main=True, reason=Reason(why="server_silent"))) == (True, 1)
    assert words.who(*hosts.touched(run("rolled_back", failed_main=True)))[0] == ""


def test_where_they_returned_is_named_only_when_it_is_one_release():
    r = run("rolled_back", steps=[1, None])
    assert hosts.back_to(r, [gw(step("reverted"))]) == OLD
    assert hosts.back_to(r, [gw(step("reverted", prev="v4.9.0"))]) == ""
    # ход сломался на первом же шлюзе: сервер ни при чём, и прежняя версия — шлюза
    assert hosts.back_to(run("rolled_back", failed_slot=1), [gw(step("failed", prev="v4.9.0"))]) == "v4.9.0"
    assert words.prior("", True) != words.prior("", False) and OLD in words.prior(OLD, True)


def test_every_state_has_words_and_the_empty_one_has_none():
    from typing import get_args
    for state in get_args(hosts.GwState):
        assert bool(words.gateway(state, tag=NEW, prev=OLD)) == bool(state)
    for state in get_args(hosts.ServerState):
        assert words.server(state, tag=NEW, prev=OLD)


def test_versions_and_labels_from_outside_are_escaped():
    assert "<b>" not in words.gateway("done", tag="<b>") + words.server("done", tag="<b>", prev="")


def test_who_is_gone_and_who_moved_is_read_from_the_records_of_this_run():
    off = [gw(step("done"), slot=1, version=NEW, online=False), gw(step("accepted"), slot=2, online=False),
           gw(step("reverted"), slot=3), gw(slot=4, online=False)]
    assert hosts.gone(run("rolled_back", (1,), undo=0, failed_slot=2), off) == [1, 2]
    silent = gw(step("failed", error=Reason(why="gw_no_answer")), slot=1)
    old = gw(step("rolled_back", run="old"), slot=1)
    for one, want in ((silent, True), (old, False), (gw(step("refused", error=WHY), slot=1), False)):
        assert hosts.moved(run("rolled_back", failed_slot=1), [one]) is want
    assert hosts.moved(run("rolled_back", (1,)), [], without={1}) is False
    assert hosts.moved(run("rolled_back", (1, None)), [], without={1}) is True
    assert hosts.moved(run("rolled_back", (1, None)), [], without={1}, main=False) is False
