"""Наборы с динамикой таблицы обвязки — шаг `follow`: адреса имён, туннельные адреса списка, сервер, локальная сеть.

Цена ошибки: DNS роутера ещё не поднялся после перезагрузки — набор списка пустеет, и при включённом фильтре
администратор, вошедший по имени DynDNS, теряет SSH; туннельный адрес списка не пускает из туннеля (Г-24);
префикс IPv6 сегмента сменился по RA, а набор `lan6` держит старый — локальная сеть теряет SSH по IPv6 (Г-23);
обвязка прежнего вида без наборов — правило так и не встаёт.
"""
from __future__ import annotations

import ipaddress
from dataclasses import replace

import pytest

from awgbot.agent.gw.host.probe.reads import table_of
from awgbot.core.fw.gw.tables import parse_table
from tests5.core.fw._nftjson import table_items
from tests5.scripts.links._gw_setup_common import GUARD, guard_model, guard_render

from ._make import LAN4, LAN6, LOCAL6, SERVER, Names, Scene, fw, gw_ssh_stand, nets, table


def _last(puts: list[tuple[str, ...]]) -> set[object]:
    assert puts, "набор ни разу не поставлен"
    return nets(puts[-1])


def test_silent_dns_keeps_the_held_address_in_the_set_and_in_the_file(tmp_path):
    scene = Scene(file={"ssh_port": 22, "ssh_filter": True, "ssh_allow": ("home.example.org",),
                        "ssh_allow_resolved": ("198.51.100.9",)})
    names = Names()
    names.silent = True
    st, scene, names = gw_ssh_stand(tmp_path, scene, names=names)
    st.api.follow(scene.probe(table(ports=(22,), ssh_filter=True, chains=("input", "tunnel_in", "ssh_in"))))
    for put in scene.set_puts("ssh_allow4"):
        assert ipaddress.ip_network("198.51.100.9/32") in nets(put), "DNS промолчал — и прежний адрес выброшен"
    assert "198.51.100.9" in (scene.file.get("ssh_allow_resolved") or ()), "прежний адрес стёрт из файла"
    got = fw(st).resolved()
    assert "home.example.org" in got.unresolved and "home.example.org" in got.held
    assert ipaddress.ip_network("198.51.100.9/32") in nets(got.allow4)
    assert got.open_to_all is False, "удержанный адрес не считается — вход «открыт всем»"


def test_a_dns_that_answers_again_replaces_the_held_address(tmp_path):
    scene = Scene(file={"ssh_port": 22, "ssh_filter": True, "ssh_allow": ("home.example.org",),
                        "ssh_allow_resolved": ("198.51.100.9",)})
    names = Names()
    names.answers["home.example.org"] = ["198.51.100.10"]
    st, scene, _ = gw_ssh_stand(tmp_path, scene, names=names)
    st.api.follow(scene.probe(table(ports=(22,), ssh_filter=True, chains=("input", "tunnel_in", "ssh_in"))))
    assert _last(scene.set_puts("ssh_allow4")) == nets(["198.51.100.10"]), "новый адрес имени не встал"
    assert tuple(scene.file.get("ssh_allow_resolved") or ()) == ("198.51.100.10",)


def test_tunnel_addresses_of_the_list_open_sshd_from_the_tunnel_even_with_the_filter_off(tmp_path):
    """Г-24: туннельная запись списка и туннельный адрес имени — в `tunnel_ssh4`; сеть, лишь содержащая подсеть
    пользователей, туннель не открывает; внешний адрес — не туннельный."""
    scene = Scene(file={"ssh_port": 22, "ssh_filter": False,
                        "ssh_allow": ("10.8.0.7", "10.0.0.0/8", "198.51.100.9", "phone.example.org")})
    names = Names()
    names.answers["phone.example.org"] = ["10.8.0.9"]
    st, scene, _ = gw_ssh_stand(tmp_path, scene, names=names)
    st.api.follow(scene.probe(table(ports=(22,))))
    assert _last(scene.set_puts("tunnel_ssh4")) == nets(["10.8.0.7", "10.8.0.9"])
    got = fw(st).resolved()
    assert nets(got.tunnel4) == nets(["10.8.0.7", "10.8.0.9"])
    assert nets(["198.51.100.9", "10.8.0.7"]) <= nets(got.allow4)


def test_ipv6_entries_and_aaaa_answers_go_nowhere(tmp_path, caplog):
    """IPv6 к SSH не пускается никто: запись IPv6 из файла (вписана руками) не в списке, ответ AAAA имени не адрес,
    в запомненные адреса имён IPv6 не попадает; строка журнала — одна на запись."""
    scene = Scene(file={"ssh_port": 22, "ssh_filter": True, "ssh_allow": ("2001:db8:7::/48", "v6.example.org")})
    names = Names()
    names.answers["v6.example.org"] = ["2001:db8:9::5", "198.51.100.20"]
    st, scene, _ = gw_ssh_stand(tmp_path, scene, names=names)
    with caplog.at_level("WARNING", logger="awgbot.agent.gw.sshaccess"):
        st.api.follow(scene.probe(table(ports=(22,), ssh_filter=True, chains=("input", "tunnel_in", "ssh_in"))))
        assert fw(st).filter().allow == ["v6.example.org"], "запись IPv6 видна в списке"
    assert sum("2001:db8:7::/48" in r.getMessage() for r in caplog.records) == 1
    assert scene.set_puts("ssh_allow6") == [], "набор IPv6 списка входа ставится"
    assert _last(scene.set_puts("ssh_allow4")) == nets(["198.51.100.20"])
    assert not [a for a in (scene.file.get("ssh_allow_resolved") or ()) if ":" in str(a)], "AAAA запомнен"
    assert nets(fw(st).resolved().allow4) == nets(["198.51.100.20"])


def test_lan6_follows_the_segment_and_always_carries_the_local_ranges(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}))
    st.api.follow(scene.probe(table(ports=(22,))))
    assert _last(scene.set_puts("lan6")) == nets([LAN6, *LOCAL6])
    scene.lan6 = ("2001:db8:51::/64",)
    st.api.follow(scene.probe(table(ports=(22,))))
    assert _last(scene.set_puts("lan6")) == nets(["2001:db8:51::/64", *LOCAL6]), "новый префикс сегмента не встал"


def test_an_unread_ipv6_segment_leaves_lan6_alone(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}, lan6=None))
    st.api.follow(scene.probe(table(ports=(22,))))
    assert scene.set_puts("lan6") == [], "ядро не ответило — набор `lan6` переписан по догадке"


def test_lan4_follows_the_subnet_and_an_undetermined_one_is_left_alone(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}))
    st.api.follow(scene.probe(table(ports=(22,))))
    assert _last(scene.set_puts("lan4")) == nets([LAN4])
    scene.lan4 = ("192.168.51.0/24",)
    st.api.follow(scene.probe(table(ports=(22,))))
    assert _last(scene.set_puts("lan4")) == nets(["192.168.51.0/24"]), "подсеть сменилась по DHCP — набор старый"
    n = len(scene.set_puts("lan4"))
    scene.lan4 = ()
    st.api.follow(scene.probe(table(ports=(22,))))
    scene.lan4 = None
    st.api.follow(scene.probe(table(ports=(22,))))
    assert len(scene.set_puts("lan4")) == n, "подсеть не определилась — набор скрипта переписан"


def test_the_lan_sets_follow_the_plumbing_of_the_tick_without_own_route_reads(tmp_path):
    """Шаг идёт в такте монитора по обходу: подсети — `probe.plumbing` того же такта, ни маршрутов, ни фактов
    `gw.host` модуль не читает."""
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}))
    probe = scene.probe(table(ports=(22,)))
    st.api.follow(probe)
    assert _last(scene.set_puts("lan4")) == nets([LAN4]) and _last(scene.set_puts("lan6")) == nets([LAN6, *LOCAL6])
    assert "plumbing" not in scene.gw_host.ops()
    assert not scene.ops("route."), f"модуль читает маршруты сам: {scene.ops('route.')}"


def test_no_default_route_leaves_both_lan_sets_alone(tmp_path):
    """Маршрута по умолчанию нет: подсетей IPv4 нет (`()`), сегмента IPv6 нет (`None`) — наборы держит скрипт."""
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}, lan4=(), lan6=None))
    st.api.follow(scene.probe(table(ports=(22,))))
    assert scene.set_puts("lan4") == [] and scene.set_puts("lan6") == []


def test_an_unread_plumbing_writes_no_set(tmp_path):
    """Итог прогона обвязки обход не прочитал (установлена ли — не узнать, подсетей нет) — шаг ничего не решает:
    «не узнать», а не «подсетей нет»."""
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}))
    probe = scene.probe(table(ports=(22,)))
    unread = replace(probe.plumbing, installed=False, lan_nets=None, lan_nets6=None, link_host=None)
    got, _ = st.api.follow(replace(probe, plumbing=unread))
    assert got is None and scene.ops("fw.gw_set_put") == [], scene.ops("fw.")


def test_the_server_set_holds_the_link_endpoint(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}))
    st.api.follow(scene.probe(table(ports=(22,))))
    assert _last(scene.set_puts("server4")) == nets([SERVER])


@pytest.mark.parametrize("ssh_filter", [False, True], ids=["filter_off", "filter_on"])
def test_the_table_the_script_renders_raises_no_reassert(tmp_path, ssh_filter):
    """Таблица полного прогона скрипта обвязки, принятая подставным ядром и прочитанная, как её читает служба хоста:
    сверка ставит наборы и обвязку по фильтру не перевыставляет — иначе шлюз в покое перезапускал бы линк и весь
    скрипт каждые несколько минут."""
    model = guard_model(guard_render(tmp_path / "gw", "1" if ssh_filter else "0"))
    tab = table_of(parse_table(table_items(GUARD, model)))
    assert tab.ssh_filter is ssh_filter, "чтение таблицы не видит положения фильтра"
    st, scene, _ = gw_ssh_stand(tmp_path / "st", Scene(file={"ssh_port": 2222, "ssh_filter": ssh_filter},
                                                       listening=(2222,)))
    st.api.follow(scene.probe(tab))
    assert "ssh_filter" not in scene.reasserted(), "таблица скрипта — а сверка не нашла своих наборов"
    assert scene.set_puts("lan6") and scene.set_puts("lan4"), scene.ops("fw.")


def test_an_empty_ipv6_segment_leaves_lan6_alone(tmp_path):
    """Префиксов IPv6 нет (`()`) — набор не сужается до локальных диапазонов, как и `lan4` без подсетей: пустой ответ
    бывает окном перенастройки сети, и локальная сеть потеряла бы SSH по IPv6 на такт."""
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}, lan6=()))
    st.api.follow(scene.probe(table(ports=(22,))))
    assert scene.set_puts("lan6") == [], "пустой сегмент сузил `lan6`"


def test_plumbing_without_sets_is_reasserted_for_the_filter(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}, sets_absent=True))
    st.api.follow(scene.probe(table(ports=(22,))))
    assert "ssh_filter" in scene.reasserted(), "обвязка прежнего вида — а правило так и не встало"
