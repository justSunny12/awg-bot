"""Рукопожатие аплинка живьём (`uplink_peer`): не факт такта монитора, а чтение ядра на каждом вызове.

Цена ошибки: обход Telegram через резерв судит по рукопожатию, застывшему на момент такта монитора (раз в минуты), —
включается на минуты позже смерти аплинка и выключается позже его возврата; отказ службы хоста принят за «аплинка
нет» — обход снимается при живом обходе мёртвого аплинка; интерфейс, назначенный, но не поднятый, принят за «аплинка
нет» — то же.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.gw.host.model import UPLINK_STALE_S
from tests5.kit import refused

from ._make import UPLINK_IF, Scene, host_stand, make_probe


def test_the_uplink_peer_is_the_kernel_handshake_of_the_uplink(tmp_path):
    st, scene = host_stand(tmp_path)
    scene.uplink_age(40)
    got = st.api.uplink_peer()
    assert got is not None and (got.iface, got.handshake, got.age) == (UPLINK_IF, "fresh", 40)
    assert {"iface": UPLINK_IF} in scene.calls("iface.handshake")


def test_the_uplink_peer_is_read_live_and_not_from_the_last_tick(tmp_path):
    """Такт видел рукопожатие свежим; аплинк замолчал, а такта ещё не было — живое чтение уже видит возраст."""
    st, scene = host_stand(tmp_path)
    st.api.observed(make_probe(st.clock))
    scene.uplink_age(30)
    st.clock.shift(seconds=UPLINK_STALE_S + 60)
    got = st.api.uplink_peer()
    assert got is not None and got.handshake == "stale" and got.age == 30 + UPLINK_STALE_S + 60
    assert st.api.uplink().handshake == "fresh", "подготовка: факт такта — прежний"


def test_the_uplink_peer_follows_the_threshold_of_the_tick(tmp_path):
    """«Свежее» — тем же порогом, что аплинк такта: одно правило для обоих чтений."""
    st, scene = host_stand(tmp_path)
    scene.uplink_age(UPLINK_STALE_S)
    assert st.api.uplink_peer().handshake == "fresh"
    scene.uplink_age(UPLINK_STALE_S + 1)
    assert st.api.uplink_peer().handshake == "stale"


def test_an_uplink_without_a_handshake_is_never(tmp_path):
    st, scene = host_stand(tmp_path)
    scene.uplink_age(None)
    got = st.api.uplink_peer()
    assert got is not None and (got.handshake, got.age) == ("never", None)


def test_a_named_uplink_missing_in_the_kernel_is_absent_not_none(tmp_path):
    """Аплинк назван скриптом обвязки, а интерфейса в ядре нет — это не «аплинка нет»."""
    scene = Scene()
    scene.state = replace(scene.state, uplink_if="awg9")  # type: ignore[arg-type]
    st, _ = host_stand(tmp_path, scene)
    got = st.api.uplink_peer()
    assert got is not None and (got.iface, got.handshake, got.age) == ("awg9", "absent", None)


def test_without_an_uplink_it_is_none(tmp_path):
    scene = Scene()
    scene.uplink = None
    st, _ = host_stand(tmp_path, scene)
    assert st.api.uplink_peer() is None


def test_an_uplink_found_by_the_interfaces_when_the_state_is_unread(tmp_path):
    """Итог прогона не прочитан, а среди интерфейсов аплинк один — он и есть."""
    st, scene = host_stand(tmp_path)
    scene.fail("link.gw_state")
    got = st.api.uplink_peer()
    assert got is not None and got.iface == UPLINK_IF


@pytest.mark.parametrize("case", ["handshake", "names"])
def test_an_unread_uplink_peer_is_a_refusal_and_not_no_uplink(tmp_path, case):
    st, scene = host_stand(tmp_path)
    if case == "handshake":
        scene.fail("iface.handshake")
        op = "iface.handshake"
    else:
        scene.fail("link.gw_state").fail("iface.names")
        op = "iface.names"
    e = refused(st.api.uplink_peer)
    assert e.name == "unavailable" and e.data.get("via") == "core" and e.data.get("op") == op, e.data


def test_the_state_unread_and_no_uplink_among_the_interfaces_is_a_refusal(tmp_path):
    """Итог прогона не прочитан, перебор интерфейсов аплинк не нашёл — «не узнать», а не «аплинка нет»."""
    scene = Scene()
    scene.uplink = None
    st, _ = host_stand(tmp_path, scene)
    scene.fail("link.gw_state")
    e = refused(st.api.uplink_peer)
    assert e.name == "unavailable" and e.data.get("op") == "link.gw_state", e.data
