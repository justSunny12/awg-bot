"""Свой договор `gw.sshaccess`: «откуда открыт всегда», копия настроек для сервера и запись из копии.

Цена ошибки: экран «🛡 SSH-доступ» не показывает, что локальная сеть IPv6 входит мимо фильтра; копия настроек на
сервере теряет список входа; запись из копии с одним битым значением успевает переписать половину файла, и юнит
обвязки на нём не поднимается.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.sshaccess.model import Saved
from awgbot.proto.errors import ApiError
from tests5.kit import refused

from ._make import ADMIN, LAN4, LAN6, LOCAL6, PEER_NET, SERVER, Scene, gw_ssh_stand, nets, walk


def test_always_names_everyone_who_passes_by_the_filter(tmp_path):
    scene = Scene(file={"ssh_port": 22, "admin_ips_extra": ("10.8.0.50",)}, owner="omv")
    scene.omv_rules = 3
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    walk(st, scene)
    got = st.api.always()
    assert got.admin_ips == (ADMIN,)
    assert nets(got.admin_extra) == nets(["10.8.0.50"])
    assert got.server == SERVER
    assert nets(got.lan) == nets([LAN4])
    assert nets(got.lan6) == nets([LAN6, *LOCAL6]), "локальные диапазоны IPv6 не названы среди «открыт всегда»"
    assert got.peer_nets == (PEER_NET,)
    assert got.plumbing == "new" and got.omv_rules == 3


def test_omv_rules_are_counted_only_when_omv_owns_the_config(tmp_path):
    """Как в 4.2.0: правила файервола OMV считаются, только когда конфигом sshd владеет OMV."""
    scene = Scene(file={"ssh_port": 22}, owner="")
    scene.omv_rules = 3
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    walk(st, scene)
    assert st.api.always().omv_rules == 0
    assert "host.omv_firewall_rules" not in scene.ops()


def test_always_refuses_when_the_host_does_not_answer(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path)
    scene.refuse("fw.gw_local", "failed", "read")
    e = refused(st.api.always)
    assert (e.name, e.data.get("via")) == ("unavailable", "core")


def test_always_takes_the_lan_from_the_plumbing_of_the_last_tick(tmp_path):
    """Локальная сеть «открыта всегда» — по обходу `gw.host` (`Plumbing.lan_nets`, `lan_nets6`): своих чтений
    маршрутов у модуля нет."""
    scene = Scene(file={"ssh_port": 22}, lan4=("192.168.51.0/24",), lan6=("2001:db8:51::/64",))
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    walk(st, scene)
    got = st.api.always()
    assert nets(got.lan) == nets(["192.168.51.0/24"])
    assert nets(got.lan6) == nets(["2001:db8:51::/64", *LOCAL6])
    assert not scene.ops("route."), f"модуль читает маршруты сам: {scene.ops('route.')}"


def test_always_refuses_when_the_lan_was_not_learnt(tmp_path):
    """Подсети локальной сети последний такт не узнал (или такта ещё не было) — «не узнать», а не «локальной сети
    нет»: отказ общей формы службы хоста, экран не покажет пустую локальную сеть."""
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}, lan4=None))
    e = refused(st.api.always)
    assert (e.name, e.data.get("via"), e.data.get("op")) == ("unavailable", "core", "route.link_routes"), e.data


def test_always_without_a_default_route_shows_only_the_local_ipv6_ranges(tmp_path):
    """Маршрута по умолчанию нет — подсетей IPv4 нет (`()`), сегмента IPv6 нет: открыты только локальные диапазоны
    IPv6 (`fe80::/10`, `fc00::/7`)."""
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}, lan4=(), lan6=None))
    walk(st, scene)
    got = st.api.always()
    assert got.lan == () and nets(got.lan6) == nets(list(LOCAL6)), got


def test_saved_is_what_goes_into_the_copy(tmp_path):
    st, _, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 2222, "ssh_filter": True,
                                                  "ssh_allow": ("192.0.2.10", "home.example.org"),
                                                  "admin_ips_extra": ("10.8.0.50",)}))
    got = st.api.saved()
    assert got.filter is True
    assert set(got.allow) == {"192.0.2.10", "home.example.org"}
    assert nets(got.admin_extra) == nets(["10.8.0.50"])


def test_saved_put_writes_the_copy_says_whether_it_changed_and_leaves_the_reassert_to_the_caller(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}))
    copy = Saved(admin_extra=("10.8.0.50",), filter=True, allow=("192.0.2.10",))
    assert st.api.saved_put(copy) is True
    assert scene.file.get("ssh_filter") is True
    assert tuple(scene.file.get("ssh_allow") or ()) == ("192.0.2.10",)
    assert scene.reasserted() == [], "перевыставление — за вызывающим"
    assert st.api.saved_put(copy) is False, "та же копия — «менялось»"


@pytest.mark.parametrize(("copy", "field"), [
    (Saved(admin_extra=("not-a-net",), filter=True, allow=("192.0.2.10",)), "admin_extra"),
    (Saved(admin_extra=(), filter=True, allow=("192.0.2.10", "a;reboot")), "allow"),
])
def test_saved_put_checks_every_value_before_the_first_write(tmp_path, copy, field):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}))
    with pytest.raises(ApiError) as e:
        st.api.saved_put(copy)
    assert (e.value.name, e.value.data.get("field")) == ("invalid", field)
    assert scene.local_puts() == [], "часть копии записана до проверки всех значений"
