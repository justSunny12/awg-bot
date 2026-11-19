"""РФ-доступ через второй сервер, сторона «даю» (`reserve/rfpeer`): правило согласия, его отметка и момент, тумблер
«Шлюзы для резерва», часть `st.rfp`, разрешение гостевому экземпляру, раздел файервола, правило линка пары.

Цена ошибки: согласие при выключенном тумблере или мёртвых своих шлюзах — РФ-трафик пользователей второго сервера
уходит в никуда, а у неё запасной путь кажется живым; согласие, когда я сам хожу через её шлюзы, — петля трафика
между серверами; «не узнать» маршрутизации, прочитанное как согласие, — то же; второй стороне не сказано о смене
согласия — она держит слот на шлюзах, которых нет; чтение, которое пишет, — момент «с какого» сдвигается каждым
показом экрана; правило линка пары после снятия согласия — трафик второго сервера через мои шлюзы без разрешения.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.firewall.model import RfPeer as FwRfPeer
from awgbot.agent.reserve.rfpeer.model import RF_PEER_ID, RfVia
from awgbot.agent.routing.model import PairHop
from tests5.reserve.rfpeer import _make as M
from tests5.reserve.rfpeer._make import ENGINE_OFF, LINK, PEER4, SELF4, ZONE_RF, active, health, own_slot


@pytest.fixture
def rig(tmp_path) -> M.Rig:
    return M.make(tmp_path)


def _why(rig: M.Rig) -> tuple[bool, str | None]:
    o = rig.rf.offer()
    return o.on, o.why


# ── правило согласия ─────────────────────────────────────────────────────────
def test_all_conditions_met_is_an_offer(rig):
    assert _why(rig) == (True, None)


def test_the_switch_off_is_off(rig):
    rig.conf.change("reserve.rf_via_mine", False)
    assert _why(rig) == (False, "off")


def test_no_own_gateways_is_no_gw(rig):
    rig.set(rig.slots, "list", [])
    assert _why(rig) == (False, "no_gw")


def test_a_gateway_of_another_line_still_counts_as_own(rig):
    """«Свои шлюзы есть» — любая строка `slots.list()`: линия выпуска шлюза в правило не входит (как в 4.2.0)."""
    rig.set(rig.slots, "list", [own_slot(1, usable=False)])
    assert _why(rig) == (True, None)


def test_rf_access_not_engaged_is_rt_off(rig):
    rig.set(rig.routing, "engine", ENGINE_OFF)
    assert _why(rig) == (False, "rt_off")


def test_a_failed_self_check_is_not_engaged(rig):
    """Включён, а обвязка не прошла самопроверку — РФ-доступ не задействован."""
    rig.set(rig.routing, "engine", replace(M.ENGINE_ON, working=False, why="selfcheck", layer="no_link"))
    assert _why(rig) == (False, "rt_off")


def test_no_slots_alone_does_not_make_rf_access_disengaged(rig):
    """«Слотов нет» — не про обвязку: включённый доступ с живой обвязкой задействован (причина — дальше по правилу)."""
    rig.set(rig.routing, "engine", replace(M.ENGINE_ON, working=False, why="no_slots"))
    assert _why(rig)[1] != "rt_off"


@pytest.mark.parametrize("case", ["active_dead", "nobody_active"])
def test_an_unavailable_active_slot_is_down(rig, case):
    if case == "active_dead":
        rig.own(health(1, alive=False))
    else:
        rig.own(health(1, alive=False), act=active(None))
    assert _why(rig) == (False, "down")


def test_walking_through_the_peers_gateways_myself_is_peer(rig):
    """Петли нет: сам хожу через шлюзы второго сервера — своих ей не даю."""
    rig.own(health(1, alive=False), health(RF_PEER_ID, alive=True, spare=True))
    rig.on_peer_slot()
    assert _why(rig) == (False, "peer")


@pytest.mark.parametrize("op", ["active", "slots", "engine"])
def test_an_unread_routing_is_down_not_an_offer(rig, op):
    rig.routing.reset(op).refuse(op, "unavailable", {"via": "core", "op": "route.state", "code": "unavailable"})
    on, why = _why(rig)
    assert on is False, "отказ чтения маршрутизации прочитан как согласие"
    assert why == "down"


def test_the_first_unmet_condition_names_the_reason(rig):
    rig.conf.change("reserve.rf_via_mine", False)
    rig.set(rig.slots, "list", [])
    rig.set(rig.routing, "engine", ENGINE_OFF)
    assert _why(rig) == (False, "off")
    rig.conf.change("reserve.rf_via_mine", True)
    assert _why(rig) == (False, "no_gw")
    rig.set(rig.slots, "list", [own_slot(1)])
    assert _why(rig) == (False, "rt_off")


def test_offer_writes_nothing(rig):
    rig.rf.offer()
    rig.conf.change("reserve.rf_via_mine", False)
    rig.rf.offer()
    assert rig.st_said() == 0, "чтение согласия сказало st"
    assert rig.events.emitted == []


def test_the_guest_gets_the_same_rule_and_the_zone_rf_net(rig):
    assert rig.rf.rf_via() == RfVia(on=True, cidr=ZONE_RF)
    rig.set(rig.routing, "engine", ENGINE_OFF)
    assert rig.rf.rf_via() == RfVia(on=False, cidr=ZONE_RF), "гостю разрешено то, чего второй стороне не дают"
    rig.set(rig.routing, "engine", M.ENGINE_ON)
    rig.own(health(1, alive=False), health(RF_PEER_ID, spare=True))
    rig.on_peer_slot()
    assert rig.rf.rf_via().on is False, "гостю запасной слот при активном слоте второго сервера — петля через зону"


# ── такт: отметка и «st заново» ──────────────────────────────────────────────
def test_a_changed_offer_is_said_once(rig):
    rig.tick()
    said = rig.st_said()
    rig.tick(3)
    assert rig.st_said() == said, "st заново на каждом такте без смены согласия"
    rig.conf.change("reserve.rf_via_mine", False)
    rig.tick()
    assert rig.st_said() == said + 1, "смена согласия не сказана второй стороне"
    rig.tick(2)
    assert rig.st_said() == said + 1


def test_a_change_of_only_the_reason_is_said_too(rig):
    rig.conf.change("reserve.rf_via_mine", False)
    rig.tick()
    said = rig.st_said()
    rig.conf.change("reserve.rf_via_mine", True)
    rig.set(rig.slots, "list", [])
    rig.tick()
    assert rig.st_said() == said + 1, "причина «нет» сменилась, а вторая сторона держит прежнюю"


def test_since_is_the_moment_of_the_change_not_of_the_read(rig):
    rig.tick()
    first = rig.rf.offer().since
    assert first is not None, "согласие без момента после такта"
    rig.clock.shift(minutes=5)
    rig.tick()
    rig.rf.offer()
    assert rig.rf.offer().since == first, "момент согласия сдвинулся без смены"
    rig.conf.change("reserve.rf_via_mine", False)
    rig.clock.shift(minutes=5)
    rig.tick()
    later = rig.rf.offer().since
    assert later is not None and later > first, "момент не сменился вместе с согласием"


def test_the_mark_survives_a_restart(rig):
    rig.tick()
    first = rig.rf.offer().since
    said = rig.st_said()
    rig.rebuild()
    rig.clock.shift(minutes=1)
    rig.tick()
    assert rig.rf.offer().since == first, "отметка согласия потеряна с перезапуском"
    assert rig.st_said() == said, "после перезапуска без смены — снова st"


# ── тумблер ──────────────────────────────────────────────────────────────────
def test_put_writes_the_setting(rig):
    rig.rf.put(False)
    assert ("reserve.rf_via_mine", False) in rig.conf.puts
    assert rig.rf.offer().on is False
    rig.rf.put(True)
    assert rig.conf.puts[-1] == ("reserve.rf_via_mine", True)


def test_put_off_without_now_waits_for_the_tick(rig):
    rig.tick()
    said = rig.st_said()
    rig.rf.put(False)
    assert rig.st_said() == said, "без «сейчас» тумблер сказал st мимо такта"
    assert rig.events.emitted == []


def test_put_off_now_recomputes_the_offer_at_once(rig):
    """Выключение при идущем эпизоде: согласие пересчитано сразу, st заново; событий эпизода из `put` нет."""
    rig.peer_says(use=rig.clock.moment())
    rig.tick()
    rig.events.clear()
    said = rig.st_said()
    rig.rf.put(False, now=True)
    part = rig.rf.st_part()
    assert part is not None and part.offer is False and part.why == "off"
    assert rig.st_said() == said + 1, "согласие снято, а вторая сторона не узнала сразу"
    assert rig.events.emitted == [], "события эпизода — только из такта"
    assert rig.rf.spare().pair() is None, "правило линка пары осталось после снятия согласия"


# ── часть st, раздел файервола, правило линка пары ───────────────────────────
def test_st_part_carries_the_offer_and_its_reason(rig):
    rig.tick()
    part = rig.rf.st_part()
    assert part is not None and (part.offer, part.why, part.use) == (True, None, "")
    rig.conf.change("reserve.rf_via_mine", False)
    rig.tick()
    part = rig.rf.st_part()
    assert part is not None and (part.offer, part.why) == (False, "off")


def test_st_part_says_peer_and_since_when_i_walk_through_its_gateways(rig):
    rig.own(health(1, alive=False), health(RF_PEER_ID, spare=True))
    rig.on_peer_slot()
    rig.tick()
    part = rig.rf.st_part()
    assert part is not None and part.why == "peer", "провод не несёт «сам хожу через тебя»"
    assert part.use, "хожу через её шлюзы — а момента нет"


def test_without_a_pair_there_is_no_st_part_no_section_and_no_hop(rig):
    rig.unpaired()
    assert rig.rf.st_part() is None
    assert rig.rf.fw_section() is None
    assert rig.rf.spare().pair() is None


def test_the_pair_hop_exists_only_while_i_give_gateways(rig):
    """Правило линка пары — по отметке согласия: ставится и снимается тактом, сменившим согласие."""
    rig.tick()
    assert rig.rf.spare().pair() == PairHop(link=LINK, peer4=PEER4)
    rig.conf.change("reserve.rf_via_mine", False)
    rig.tick()
    assert rig.rf.spare().pair() is None


def test_the_firewall_section_opens_the_peer_while_i_give(rig):
    rig.peer_says(offer=False, why="rt_off")
    rig.tick()
    assert rig.rf.fw_section() == FwRfPeer(offer4=PEER4, self4=None)
    rig.conf.change("reserve.rf_via_mine", False)
    rig.tick()
    assert rig.rf.fw_section() is None, "вход второй стороне через мои шлюзы остался без согласия"


def test_a_tick_that_changes_the_section_rebuilds_the_firewall_once(rig):
    rig.tick()
    syncs = len(rig.firewall.calls_of("sync"))
    assert syncs >= 1, "согласие встало, а вход второй стороне не в таблице"
    rig.tick(2)
    assert len(rig.firewall.calls_of("sync")) == syncs, "таблица переставляется на каждом такте без смены раздела"
    rig.conf.change("reserve.rf_via_mine", False)
    rig.peer_says(offer=False, why="down")
    rig.tick()
    assert len(rig.firewall.calls_of("sync")) == syncs + 1, "согласие снято, а вход второй стороне остался в таблице"


def test_the_firewall_section_carries_my_address_while_the_peer_slot_exists(rig):
    rig.conf.change("reserve.rf_via_mine", False)
    rig.peer_says(offer=True)
    rig.tick()
    assert rig.rf.fw_section() == FwRfPeer(offer4=None, self4=SELF4)
