"""РФ-доступ через второй сервер, сторона «беру» (`reserve/rfpeer`): слот «шлюзы второго сервера» в порту
`routing.Spare`, разрешённые адреса линка пары, уход трафика со слота, удаление пары.

Цена ошибки: слот при молчащем линке пары или без согласия второй стороны — маршрутизация перекладывает РФ-трафик на
путь, которого нет; слот без своих шлюзов — у пользователей «запасной» вместо честного «нет доступа»; замер на
каждом вызове — лишние зонды; липкий слот — трафик не возвращается на ожившие свои шлюзы; широкие разрешённые адреса
после пропажи слота — линк пары пропускает чужой транзит; слот пропал при несущем трафик, а трафик не снят — РФ-доступ
у пользователей обрывается молча; «доступ пропал» на каждом такте — шум; событие о пропаже, когда администратор сам
выключил РФ-доступ, — ложная тревога.
"""
from __future__ import annotations

import pytest

from awgbot.agent.peers.model import LinkLive
from awgbot.agent.reserve.rfpeer.model import HANDSHAKE_MAX_S, REASSERT_TICKS, RF_PEER_ID, STANDBY_JITTER
from awgbot.agent.routing.model import SpareRoute
from tests5.reserve.rfpeer import _make as M
from tests5.reserve.rfpeer._make import ENGINE_OFF, LINK, NARROW, PEER, active, health, own_slot

ON = "evt_reserveSwitch_rf_transit_on"
BACK = "evt_reserveSwitch_rf_transit_back"
LOST = "evt_reserveSwitch_rf_transit_lost"
PEER_SLOT = [SpareRoute(slot=RF_PEER_ID, link=LINK, via=None)]


@pytest.fixture
def rig(tmp_path) -> M.Rig:
    r = M.make(tmp_path)
    r.conf.change("reserve.rf_via_mine", False)       # «беру»: сам шлюзы не даю, вторая сторона даёт
    return r


def _slots(rig: M.Rig) -> list[SpareRoute]:
    return list(rig.rf.spare().slots())


def _allowed(rig: M.Rig) -> list[list[str]]:
    return [list(c["nets"]) for c in rig.peers.calls_of("link_allowed_put") if c["iface"] == LINK]


# ── slots() ──────────────────────────────────────────────────────────────────
def test_the_peer_slot_exists_when_every_condition_holds(rig):
    assert _slots(rig) == PEER_SLOT, "запасной слот второго сервера не в выборе при всех условиях"


@pytest.mark.parametrize("case", ["no_pair", "no_own", "rt_off", "peer_refuses", "peer_silent", "link_dead"])
def test_no_peer_slot_when_a_condition_fails(rig, case):
    if case == "no_pair":
        rig.unpaired()
    elif case == "no_own":
        rig.set(rig.slots, "list", [])
    elif case == "rt_off":
        rig.set(rig.routing, "engine", ENGINE_OFF)
    elif case == "peer_refuses":
        rig.peer_says(offer=False, why="down")
    elif case == "peer_silent":
        rig.peer_silent()
    else:
        rig.link_alive[0] = False
    assert _slots(rig) == [], f"запасной слот при невыполненном условии: {case}"


def test_the_link_liveness_is_not_read_on_every_call(rig):
    _slots(rig)
    reads = len(rig.peers.calls_of("link_live"))
    _slots(rig)
    _slots(rig)
    assert len(rig.peers.calls_of("link_live")) == reads, "живость линка пары читается на каждый вызов"


# ── absent() / pair() ────────────────────────────────────────────────────────
def test_absent_names_the_peers_reason_and_name(rig):
    rig.peer_says(offer=False, why="rt_off")
    assert rig.rf.spare().absent() == ("rt_off", PEER)


def test_absent_says_wait_until_the_peer_has_spoken(rig):
    rig.peer_silent()
    assert rig.rf.spare().absent() == ("wait", PEER)


def test_absent_is_none_when_the_slot_exists_or_there_is_nothing_to_back_up(rig):
    assert rig.rf.spare().absent() is None
    rig.set(rig.slots, "list", [])
    assert rig.rf.spare().absent() is None, "без своих шлюзов запасной не нужен"
    rig.set(rig.slots, "list", [own_slot(1)])
    rig.unpaired()
    assert rig.rf.spare().absent() is None


def test_pair_hop_is_none_while_i_do_not_give(rig):
    assert rig.rf.spare().pair() is None


# ── verdict() / yields() ─────────────────────────────────────────────────────
def test_a_standby_peer_slot_is_probed_through_its_table(rig):
    rig.tick()
    assert rig.rf.spare().verdict(RF_PEER_ID, False) == "ok"
    call = rig.routing.calls_of("probe_via")[-1]
    assert call["link"] == LINK and call["standby"] is True
    assert call["mark"] == 1 << RF_PEER_ID, "замер слота второго сервера не через его таблицу"


def test_between_probes_the_last_verdict_stands(rig):
    rig.tick()
    sp = rig.rf.spare()
    rig.set(rig.routing, "probe_via", "down")
    assert sp.verdict(RF_PEER_ID, False) == "down"
    rig.set(rig.routing, "probe_via", "ok")
    assert sp.verdict(RF_PEER_ID, False) == "down", "между замерами — не последний вердикт"
    assert len(rig.routing.calls_of("probe_via")) == 1, "замер на каждом вызове"


def test_a_slot_that_reappears_drops_the_cached_verdict(rig):
    rig.tick()
    sp = rig.rf.spare()
    rig.set(rig.routing, "probe_via", "down")
    sp.verdict(RF_PEER_ID, False)
    rig.peer_says(offer=False, why="down")
    rig.tick()
    rig.peer_says(offer=True)
    rig.tick()
    rig.set(rig.routing, "probe_via", "ok")
    assert rig.rf.spare().verdict(RF_PEER_ID, False) == "ok", "вернувшийся слот судят по вердикту прежнего"


def test_the_peer_slot_carrying_traffic_is_probed_as_active(rig):
    rig.tick()
    rig.rf.spare().verdict(RF_PEER_ID, True)
    assert rig.routing.calls_of("probe_via")[-1]["standby"] is False


def test_the_peer_slot_yields_to_a_stable_own_slot(rig):
    sp = rig.rf.spare()
    assert sp.yields(RF_PEER_ID, [1]) is True, "слот второго сервера липкий"
    assert sp.yields(RF_PEER_ID, []) is False


# ── разрешённые адреса линка пары ────────────────────────────────────────────
def test_allowed_ips_widen_with_the_slot_and_narrow_without(rig):
    rig.tick()
    assert _allowed(rig) and _allowed(rig)[-1] != NARROW, "слот есть, а адреса линка пары узкие"
    rig.peer_says(offer=False, why="down")
    rig.tick()
    assert _allowed(rig)[-1] == NARROW, "слот пропал, а линк пары пропускает чужой транзит"


def test_after_the_slot_is_gone_the_section_no_longer_carries_my_address(rig):
    """Слот пропал: адреса линка пары узкие, раздел файервола без своего адреса в линке пары."""
    rig.tick()
    rig.peer_says(offer=False, why="down")
    rig.tick()
    assert _allowed(rig)[-1] == NARROW
    assert rig.rf.fw_section() is None


# ── уход трафика со слота ────────────────────────────────────────────────────
def test_traffic_moved_onto_the_peer_slot_is_told_once(rig):
    rig.tick()
    rig.own(health(1, alive=False), health(RF_PEER_ID, spare=True))
    rig.on_peer_slot()
    rig.tick(3)
    (ev,) = rig.emitted(ON)
    assert ev.fields["peer"] == PEER
    assert ev.fields["until"] >= ev.fields["since"], "«до какого момента» раньше начала"


def test_a_gone_slot_carrying_traffic_with_an_own_alive_goes_back_once(rig):
    rig.tick()
    rig.on_peer_slot()
    rig.tick()
    rig.own(health(1, alive=True), health(RF_PEER_ID, spare=True))
    rig.peer_says(offer=False, why="down")
    rig.tick(3)
    assert RF_PEER_ID in [c["slot"] for c in rig.routing.calls_of("release")], "трафик не снят с пропавшего слота"
    (ev,) = rig.emitted(BACK)
    assert ev.fields["peer"] == PEER
    assert rig.emitted(LOST) == []


@pytest.mark.parametrize("cause, why", [("peer", "rt_off"), ("link", "link")])
def test_a_gone_slot_with_own_dead_is_lost_once_with_its_reason(rig, cause, why):
    rig.tick()
    rig.own(health(1, alive=False), health(RF_PEER_ID, spare=True))
    rig.on_peer_slot()
    rig.tick()
    if cause == "peer":
        rig.peer_says(offer=False, why="rt_off")
    else:
        rig.link_alive[0] = False
        rig.clock.shift(minutes=2)
    rig.tick(4)
    assert RF_PEER_ID in [c["slot"] for c in rig.routing.calls_of("release")]
    (ev,) = rig.emitted(LOST)
    assert ev.fields["peer"] == PEER and ev.fields["reason"] == why, "причина пропажи не та"


def test_rf_access_switched_off_by_the_admin_says_nothing_about_the_slot(rig):
    rig.tick()
    rig.own(health(1, alive=False), health(RF_PEER_ID, spare=True))
    rig.on_peer_slot()
    rig.tick()
    rig.set(rig.routing, "engine", ENGINE_OFF)
    rig.tick(3)
    assert rig.emitted(LOST) == [] and rig.emitted(BACK) == [], "ложная тревога при выключении РФ-доступа рукой"


# ── удаление пары ────────────────────────────────────────────────────────────
def test_drop_releases_the_slot_narrows_and_tells_unpaired_by_the_next_tick(rig):
    rig.tick()
    rig.own(health(1, alive=False), health(RF_PEER_ID, spare=True))
    rig.on_peer_slot()
    rig.tick()
    rig.rf.drop()
    assert RF_PEER_ID in [c["slot"] for c in rig.routing.calls_of("release")], "трафик не снят при удалении пары"
    assert _allowed(rig)[-1] == NARROW, "широкие адреса пережили удаление пары"
    assert rig.emitted(LOST) == [], "событие удаления — не из drop, а следующим тактом"
    rig.unpaired()
    rig.set(rig.routing, "active", active(None))
    rig.tick()
    (ev,) = rig.emitted(LOST)
    assert ev.fields["reason"] == "unpaired"


def test_drop_without_traffic_on_the_slot_releases_nothing(rig):
    rig.tick()
    rig.rf.drop()
    assert rig.routing.calls_of("release") == []


def test_drop_with_an_own_slot_alive_tells_back_by_the_next_tick(rig):
    """Удаление пары при живом своем: трафик уходит на свой — «РФ-доступ обратно», а не «пропал» (как в 4.2.0)."""
    rig.tick()
    rig.on_peer_slot()
    rig.tick()
    rig.own(health(1, alive=True), health(RF_PEER_ID, spare=True))
    rig.rf.drop()
    assert RF_PEER_ID in [c["slot"] for c in rig.routing.calls_of("release")]
    assert rig.emitted(BACK) == [], "событие удаления — не из drop, а следующим тактом"
    rig.unpaired()
    rig.set(rig.routing, "active", active(1))
    rig.tick()
    (ev,) = rig.emitted(BACK)
    assert ev.fields["peer"] == PEER and ev.fields["gateway"]["id"] == 1
    assert rig.emitted(LOST) == []


def test_the_traffic_on_notice_lasts_until_the_min_switch_interval(rig):
    """`until` события — момент перехода плюс наименьший интервал переключений автомата (`routing.monitor()`)."""
    rig.tick()
    rig.own(health(1, alive=False), health(RF_PEER_ID, spare=True))
    rig.on_peer_slot()
    rig.tick()
    (ev,) = rig.emitted(ON)
    assert ev.fields["since"] == rig.clock.moment()
    assert ev.fields["until"] == rig.clock.clock.after(M.MIN_INTERVAL_S)


# ── живость и пересоздание линка пары ────────────────────────────────────────
@pytest.mark.parametrize("age, alive", [(HANDSHAKE_MAX_S, True), (HANDSHAKE_MAX_S + 1, False)], ids=["fresh", "stale"])
def test_the_pair_link_is_alive_while_its_handshake_is_fresh_enough(rig, age, alive):
    at = rig.clock.moment()
    rig.peers.reset("link_live").answer("link_live", LinkLive(handshake=at, rx=1000, tx=1000,   # type: ignore[arg-type]
                                                              endpoint="198.51.100.6:47101"))   # type: ignore[arg-type]
    rig.clock.shift(seconds=age)
    assert (_slots(rig) == PEER_SLOT) is alive, "порог живости линка пары не тот"


def test_a_recreated_pair_link_gets_wide_allowed_ips_again(rig):
    """Счётчик приёма линка пары упал — устройство новое, его адреса в ядре узкие: широкие ставятся сразу, не ждут
    страховки."""
    rig.tick()
    rig.tick()
    before = len(_allowed(rig))
    rig.link_rx[0] = 10
    rig.tick()
    assert len(_allowed(rig)) == before + 1 and _allowed(rig)[-1] != NARROW


def test_wide_allowed_ips_are_reasserted_every_reassert_ticks(rig):
    rig.tick()
    before = len(_allowed(rig))
    rig.tick(REASSERT_TICKS - 1)
    assert len(_allowed(rig)) == before, "адреса линка пары переставляются на каждом такте"
    rig.tick()
    assert len(_allowed(rig)) == before + 1, "страховка широких адресов не пришла"


def test_the_standby_probe_term_is_the_one_of_the_routing_automaton(rig):
    """Ждущий слот меряется по сроку `routing.monitor().standby_probe` со сдвигом: раньше нижней границы — нет."""
    rig.rnd = lambda: 0.0
    rig.rebuild()
    rig.tick()
    sp = rig.rf.spare()
    sp.verdict(RF_PEER_ID, False)
    rig.clock.shift(seconds=M.STANDBY_S * (1 - STANDBY_JITTER) - 1)
    sp.verdict(RF_PEER_ID, False)
    assert len(rig.routing.calls_of("probe_via")) == 1
    rig.clock.shift(seconds=2)
    sp.verdict(RF_PEER_ID, False)
    assert len(rig.routing.calls_of("probe_via")) == 2
