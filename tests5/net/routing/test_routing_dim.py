"""Выключение доступа при непрошедшей самопроверке обвязки; слово о переключении — вместе с его записью; диагностика
судит линк слота, который несёт трафик.

Цена ошибки: администратор выключает сломанный доступ, экран говорит «выключено», а размеченный трафик пользователей
идёт в таблицу доступа до починки обвязки; автомат переложил трафик, а рубильник в тот же такт отказал — о
переключении не узнает никто; несёт второй шлюз, а диагностика ругает линк первого.
"""
from __future__ import annotations

from dataclasses import replace

from awgbot.agent.routing.model import DOCTOR_STALE_S
from awgbot.agent.peers.model import LinkLive

from ._make import World, seen, two

SWITCHED = "evt_regionalRouting_gateway_switched"


def _broken(w: World) -> None:
    """Юнит резолвера лёг: самопроверка обвязки отрицательна с этого вызова."""
    facts = w.route._facts
    w.route.host.reset("route.facts").answer_with(
        "route.facts", w.route._logged("route.facts", lambda **a: replace(facts(**a), resolver_unit=False)))
    w.rt._core.mem.selfcheck = None
    w.rt._core.mem.recheck = True


def test_switching_off_dims_the_marking_under_a_failed_selfcheck(make):
    w = two(make)
    w.tick("routing.sync")
    assert w.route.hooks and w.route.rules
    _broken(w)
    with w.as_(1):
        got = w.rt.enabled_put(False)
    assert got.why == "disabled"
    assert w.route.hooks == () and w.route.rules == (), "выключенный доступ метит трафик: самопроверка не прошла"


def test_a_refused_switching_off_is_repeated_by_the_tick(make):
    w = two(make)
    w.tick("routing.sync")
    _broken(w)
    w.route.refuse("route.hooks_put", "unavailable", "io")
    with w.as_(1):
        w.rt.enabled_put(False)
    assert w.route.hooks
    w.route.allow("route.hooks_put")
    w.tick("routing.sync")
    assert w.route.hooks == () and w.route.rules == ()
    n = len(w.route.ops("route.hooks_put"))
    w.tick("routing.sync")
    assert len(w.route.ops("route.hooks_put")) == n, "погашенное гасится каждым тактом"


def test_a_failed_selfcheck_of_an_enabled_access_leaves_the_host_alone(make):
    w = two(make)
    w.tick("routing.sync")
    _broken(w)
    hooks, rules = w.route.hooks, w.route.rules
    w.tick("routing.sync")
    assert (w.route.hooks, w.route.rules) == (hooks, rules) and hooks


def test_the_switch_is_told_even_if_the_marking_is_refused_in_the_same_tick(make):
    w = two(make)
    w.route.alive = set()                                 # молчат оба: рубильник снят, и переключение его поставит
    for _ in range(12):
        w.tick("routing.liveness")
        w.clock.shift(seconds=31)
    assert w.route.hooks == ()
    w.events("routing").clear()
    w.route.alive = {2}
    w.route.refuse("route.hooks_put", "unavailable", "io")
    for _ in range(12):
        w.tick("routing.liveness")
        w.clock.shift(seconds=31)
        if w.rt.active().slot == 2:
            break
    assert w.rt.active().slot == 2
    assert [(e.fields["from"]["id"], e.fields["to"]["id"]) for e in seen(w, SWITCHED)] == [(1, 2)]
    w.route.allow("route.hooks_put")
    for _ in range(3):
        w.tick("routing.liveness")
        w.clock.shift(seconds=31)
    assert len(seen(w, SWITCHED)) == 1, "о переключении сказано дважды"


def test_the_doctor_judges_the_link_that_carries_the_traffic(make):
    w = two(make)
    with w.as_(1):
        w.rt.switch(2)
    fresh = {"awg-gw2": 0}

    def live(iface: str) -> LinkLive:
        w.link_shake = fresh.get(str(iface), DOCTOR_STALE_S + 60)
        return w._link_live(iface)

    w.peers.reset("link_live").answer_with("link_live", live)
    w.peers.reset("live_addrs").answer("live_addrs", ["198.51.100.1/30"])
    w.route.clamps = {"awg-gw2"}
    with w.as_(1):
        got = {c.code: (c.outcome, c.names.link) for c in w.rt.doctor().checks}
    assert got["handshake"][0] == "ok", "судится рукопожатие линка, который трафика не несёт"
    assert got["clamp"] == ("ok", "awg-gw2")


def test_a_recovered_plumbing_does_not_wait_for_the_term_of_the_reconcile(make):
    """Обвязка снова работает: трафик уже считается идущим через шлюз, а правил, которые его размечают, до срока
    сверки нет — сверку будит сама смена вердикта, и только она."""
    w = two(make)
    w.nat.reset("covers").answer("covers", False)
    w.route.rules = ()                                    # первый старт на хосте: сверки ещё не было
    w.restart()
    w.tick("routing.liveness")
    w.tick("routing.sync")
    assert not w.route.rules and "routing.sync" not in w.sched("routing").woken()
    w.nat.reset("covers").answer("covers", True)
    w.rt._core.mem.recheck = True                         # срок перепроверки вышел
    w.tick("routing.liveness")
    assert w.sched("routing").run_woken() == ("routing.sync",) and w.route.rules
    w.rt._core.mem.recheck = True
    w.tick("routing.liveness")
    assert "routing.sync" not in w.sched("routing").woken(), "сверку будит каждая удачная самопроверка"
