"""Выключенная пересылка ядра — повод такта: обход называет её в `Stale`, `heal` перевыставляет обвязку общим окном.

Свойства: пересылка прочитана выключенной — повод и перевыставление; не прочиталась — ни того, ни другого; повод
вместе с другими — одно перевыставление, названы все; под окном второго нет, сколько бы раз её ни выключали; без
юнита обвязки, при слоте другого устройства и неподтверждённом шлюзе повода нет; долг перевыставления и
пересылка — одно перевыставление, названы оба; отказ «занято» — одно чтение юнита на весь вызов; выключенная пересылка — проверка с пометкой «вылечит такт», непрочитанная — без неё.

Цена ошибки: сторонний файл sysctl после `sysctl --system` оставляет транзит стоять у всех до ручного «🚑»; либо
отказ чтения пересылки перезапускает юнит обвязки каждые десять минут; либо пересылку, которую выключают снова и
снова, такт возвращает каждым тактом и гоняет юнит без остановки; либо юнит, чей прогон до пересылки не доходит,
перезапускается раз в окно впустую; либо запускающийся юнит такт читает по разу на каждый повод.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.gw.host.model import REASSERT_GAP_S, Stale
from awgbot.core.fw.model import Forward

from ._make import TG_NETS, UNIT, Scene, env_put, host_stand, make_probe, refusal

OFF = Forward(policy=None, accepts=(), ip_forward=False)


def _check(probe, code):
    found = [c for c in probe.checks if c.code == code]
    assert len(found) == 1, [c.code for c in probe.checks]
    return found[0]


def test_forwarding_read_off_is_a_reason_and_is_reasserted(tmp_path):
    scene = Scene(forward=OFF)
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe()
    assert p.stale.ip_forward is True
    c = _check(p, "ip_forward")
    assert c.ok is False and c.heal is True, c
    assert st.api.heal(p.stale).reasserted == ("ip_forward",)
    assert scene.ops().count("link.gw_reassert") == 1


def test_forwarding_not_known_is_no_reason(tmp_path):
    scene = Scene(forward=Forward(policy=None, accepts=(), ip_forward=None))
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe()
    assert p.stale.ip_forward is False, "«не узнать» сочтено «выключена»"
    c = _check(p, "ip_forward")
    assert c.ok is None and c.heal is False, c
    assert st.api.heal(p.stale).reasserted == ()
    assert "link.gw_reassert" not in scene.ops()


def test_a_refused_forwarding_read_is_no_reason(tmp_path):
    scene = Scene(forward=OFF)
    scene.fail("fw.gw_forward", times=5)
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe()
    assert p.stale.ip_forward is False, "отказ чтения сочтён «выключена»"
    assert "ip_forward" not in st.api.heal(p.stale).reasserted


def test_forwarding_on_is_no_reason(tmp_path):
    st, _ = host_stand(tmp_path)
    p = st.api.probe()
    assert p.stale.ip_forward is False
    c = _check(p, "ip_forward")
    assert c.ok is True and c.heal is False, c


def test_forwarding_with_another_reason_makes_one_reassert_naming_both(tmp_path):
    st, scene = host_stand(tmp_path)
    got = st.api.heal(Stale(ip_forward=True, client_masq=True))
    assert set(got.reasserted) == {"ip_forward", "client_masq"}
    assert scene.ops().count("link.gw_reassert") == 1


def test_forwarding_switched_off_again_and_again_is_reasserted_once_per_window(tmp_path):
    st, scene = host_stand(tmp_path)
    assert st.api.heal(Stale(ip_forward=True)).reasserted == ("ip_forward",)
    for _ in range(3):
        st.clock.shift(seconds=120)
        assert st.api.heal(Stale(ip_forward=True)).reasserted == ()
    assert scene.ops().count("link.gw_reassert") == 1, "второе перевыставление раньше окна"
    st.clock.shift(seconds=601)
    assert st.api.heal(Stale(ip_forward=True)).reasserted == ("ip_forward",)
    assert scene.ops().count("link.gw_reassert") == 2


def test_a_manual_reassert_holds_the_forwarding_heal_for_the_window(tmp_path):
    st, scene = host_stand(tmp_path)
    st.api.reassert("repair")
    assert st.api.heal(Stale(ip_forward=True)).reasserted == ()
    assert scene.ops().count("link.gw_reassert") == 1


def test_without_the_plumbing_unit_forwarding_off_is_no_reason(tmp_path):
    scene = Scene(forward=OFF)
    scene.state = replace(scene.state, installed=False, applied=False)
    scene.table = replace(scene.table, present=False, sets=(), chains=(), masq_ifaces=(), router_masq=(),
                          ssh_ports=())
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe()
    assert p.stale == Stale()
    assert st.api.heal(p.stale).reasserted == ()
    assert "link.gw_reassert" not in scene.ops()


@pytest.mark.parametrize("mark", ["foreign", "unconfirmed"])
def test_forwarding_off_is_no_reason_while_the_run_stops_before_it(tmp_path, mark):
    scene = Scene(forward=OFF)
    scene.state = replace(scene.state, mark=mark)
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe()
    assert p.stale.ip_forward is False, "перезапуск юнита, чей прогон пересылку не включит"
    assert "ip_forward" not in st.api.heal(p.stale).reasserted


def test_a_debt_and_forwarding_off_make_one_reassert_naming_both(tmp_path):
    scene = Scene()
    # перезапуск снят по сроку вызова и юнит запускается дальше сроков ожидания — долг перевыставления записан
    scene.reasserts.append(refusal("link.gw_reassert", "timeout", "unit"))
    scene.on("link.gw_reassert", lambda **_: setattr(scene, "unit", "activating"))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS="198.51.100.70"), None)
    assert (got.state, got.why) == ("retry", "still_applying"), got
    scene.unit = "active"
    scene.clock.shift(seconds=REASSERT_GAP_S)
    before = scene.ops().count("link.gw_reassert")
    assert st.api.heal(Stale(ip_forward=True)).reasserted == ("repair", "ip_forward")
    assert scene.ops().count("link.gw_reassert") == before + 1


def test_a_busy_unit_is_read_once_per_heal(tmp_path):
    scene = Scene(unit="activating")
    st, _ = host_stand(tmp_path, scene)
    st.api.observed(make_probe(st.clock))
    stale = Stale(ip_forward=True, tg_missing=TG_NETS[:1], client_masq=True, router_masq=True)
    assert st.api.heal(stale).reasserted == ()
    assert [c for c in scene.calls("unit.state") if c == {"name": UNIT}] == [{"name": UNIT}], \
        "юнит прочитан по разу на каждый повод"
    assert "link.gw_reassert" not in scene.ops()
