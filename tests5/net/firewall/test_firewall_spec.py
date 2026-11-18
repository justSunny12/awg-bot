"""Состав таблицы, которую модуль отдаёт службе хоста: постоянное правило входа по SSH из туннеля в обеих формах,
список входа снаружи, порты правила, наборы, линки слотов, «факт не узнать — таблица не собирается».

Сверяется смысл спецификации (`core.fw.model.HostSpec`): кто в каком наборе, на каких портах, какая форма, —
а не текст таблицы.

Цена ошибки: при выключенном фильтре из туннеля к SSH сервера пускают любого пользователя (как в 4.2.0 —
закрыто намеренным изменением); туннельный адрес из списка не действует, и устройство не из профиля
администратора не войдёт, хотя администратор его внёс; «открыть всем снаружи» (`0.0.0.0/0`) тихо открывает и
туннель; sshd слушает 2222, правило держит только 22 — порт 2222 из туннеля открыт всем; на незнании порта sshd
правило сужается на догадку; удалённое устройство администратора ещё входит из туннеля; слот чужой линии теряет
линк и выход наружу; по отказу чтения ставится таблица без портов интерфейсов.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.sched import Every, Period
from awgbot.core.fw.model import HostNote, HostSpec

from . import _make
from ._make import ADMIN, MOVING_SUBNET, SUBNET, Names, fw_stand, last_put, nets, off, on, ports_of, tick

INSIDE, INSIDE_NET, OUTSIDE = "10.8.1.50", "10.8.1.64/28", "192.0.2.10"
WIDE = ("0.0.0.0/0", "10.0.0.0/8", "10.8.0.0/16")          # сети, которые лишь содержат подсеть пользователей


def _tunnel_rule(spec: HostSpec) -> tuple[set, set, set]:
    return nets(spec.tunnel_admin4), nets(spec.tunnel_ssh4), nets(spec.tunnel_nets4)


@pytest.mark.parametrize("settings", [off(INSIDE, OUTSIDE), on(INSIDE, OUTSIDE)], ids=["filter_off", "filter_on"])
def test_both_forms_let_only_admin_devices_and_tunnel_entries_in_from_the_tunnel(tmp_path, settings):
    """Главное правило: из туннеля к sshd — устройства администратора и туннельные адреса списка, прочие из
    туннеля — отказ; так и при выключенном фильтре."""
    st, w = fw_stand(tmp_path, settings=settings, admins=[ADMIN, "10.8.1.3"])
    tick(st)
    spec = last_put(w)
    admins, tunnel, subnets = _tunnel_rule(spec)
    assert admins == nets([ADMIN, "10.8.1.3"]), "из туннеля пускаются не устройства администратора"
    assert tunnel == nets([INSIDE]), "туннельный адрес списка не пускается из туннеля (или пускается внешний)"
    assert nets([SUBNET]) <= subnets, "подсеть пользователей не названа: прочих из туннеля отбросить нечем"
    assert spec.filter is settings["app.firewall.enabled"]


def test_the_filter_extends_the_tunnel_set_and_does_not_replace_it(tmp_path):
    """Фильтр входа добавляет вход снаружи по списку, а набор «из туннеля» тот же, что без него."""
    st, w = fw_stand(tmp_path, settings=off(INSIDE, OUTSIDE))
    tick(st)
    without = last_put(w)
    st.conf.change("app.firewall.enabled", True)
    tick(st)
    with_filter = last_put(w)
    assert _tunnel_rule(with_filter) == _tunnel_rule(without), "фильтр заменил перечень «из туннеля», а не расширил"
    assert nets(with_filter.ssh_allow4) == nets([INSIDE, OUTSIDE]), "вход снаружи — не по всему списку"
    assert not with_filter.ssh_open


def test_without_the_filter_the_outer_list_does_not_go_to_the_table(tmp_path):
    st, w = fw_stand(tmp_path, settings=off(INSIDE, OUTSIDE))
    tick(st)
    spec = last_put(w)
    assert spec.filter is False and spec.nat is True, "без фильтра таблица не в форме «только NAT»"
    assert nets(spec.ssh_allow4) <= nets([INSIDE, OUTSIDE])


@pytest.mark.parametrize("wide", WIDE)
def test_a_net_that_only_contains_the_user_subnet_does_not_open_the_tunnel(tmp_path, wide):
    st, w = fw_stand(tmp_path, settings=on(wide))
    tick(st)
    spec = last_put(w)
    assert nets(spec.tunnel_ssh4) == set(), f"{wide} открыл вход из туннеля всем"
    assert nets(spec.ssh_allow4) == nets([wide]), "вход снаружи по сети списка потерян"


def test_a_net_inside_the_user_subnet_and_an_address_of_the_moving_subnet_open_the_tunnel(tmp_path):
    st, w = fw_stand(tmp_path, settings=off(INSIDE_NET, "10.8.2.7"), moving=True)
    tick(st)
    spec = last_put(w)
    assert nets(spec.tunnel_ssh4) == nets([INSIDE_NET, "10.8.2.7"]), "подсеть окна переезда не считается туннелем"
    assert nets([SUBNET, MOVING_SUBNET]) <= nets(spec.tunnel_nets4)


def test_a_name_resolving_into_the_tunnel_opens_the_tunnel(tmp_path):
    names = Names({"laptop.example.org": ["10.8.1.77"], "office.example.org": ["198.51.100.5"]})
    st, w = fw_stand(tmp_path, settings=off("laptop.example.org", "office.example.org"), names=names)
    tick(st)
    assert nets(last_put(w).tunnel_ssh4) == nets(["10.8.1.77"])


def test_a_list_of_only_tunnel_entries_closes_the_outer_entry_with_the_filter(tmp_path):
    """Как в 4.2.0: список из одних туннельных адресов — вход снаружи закрыт всем (не «открыт всем»)."""
    st, w = fw_stand(tmp_path, settings=on(INSIDE))
    tick(st)
    spec = last_put(w)
    assert spec.ssh_open is False and spec.filter is True
    assert st.api.resolved().open_to_all is False


@pytest.mark.parametrize(("sshd", "want"), [([22], {22}), ([2222], {22, 2222}), ([22, 2222], {22, 2222}), ([], {22})])
def test_the_rule_holds_the_table_port_and_every_sshd_port(tmp_path, sshd, want):
    st, w = fw_stand(tmp_path, settings=off(), sshd=sshd)
    tick(st)
    assert ports_of(last_put(w)) == want, "правило не держит порт, на котором sshd слушает на самом деле"


def test_an_unknown_sshd_port_keeps_the_ports_of_the_accepted_rule(tmp_path):
    def before(w: _make.World) -> None:
        w.scene.accept(filter=False, tunnel_nets4=(SUBNET,), tunnel_admin4=(ADMIN,), tunnel_ssh_ports=(22, 2222))
    st, w = fw_stand(tmp_path, settings=off(), sshd=None, admins=[ADMIN, "10.8.1.9"], prepare=before)
    tick(st)
    spec = last_put(w)
    assert ports_of(spec) == {22, 2222}, "по незнанию порта sshd правило сузилось"
    assert nets(spec.tunnel_admin4) == nets([ADMIN, "10.8.1.9"]), "остальная таблица не собрана как обычно"


def test_an_unknown_sshd_port_without_an_accepted_table_is_the_table_port(tmp_path):
    st, w = fw_stand(tmp_path, settings=off(), sshd=None)
    tick(st)
    assert ports_of(last_put(w)) == {22}


def test_the_table_port_follows_its_setting(tmp_path):
    st, w = fw_stand(tmp_path, settings=on(OUTSIDE, **{"app.network.ssh_port": 2200}), sshd=[2200])
    tick(st)
    spec = last_put(w)
    assert spec.ssh_port == 2200 and ports_of(spec) == {2200}


def test_the_admin_set_follows_a_new_removed_and_moved_device_by_the_devices_commit(tmp_path):
    st, w = fw_stand(tmp_path, settings=off(), admins=[ADMIN])
    tick(st)
    w.admins = [ADMIN, "10.8.1.30"]                   # выдано новое устройство администратору
    st.commit_of("devices")
    assert "firewall.sync" in st.sched.run_woken(), "коммит устройств не разбудил сверку таблицы"
    assert nets(last_put(w).tunnel_admin4) == nets([ADMIN, "10.8.1.30"])
    w.admins = ["10.8.1.30"]                          # прежнее удалено (или передано другому профилю)
    st.commit_of("devices")
    st.sched.run_woken()
    assert nets(last_put(w).tunnel_admin4) == nets(["10.8.1.30"]), "удалённое устройство ещё входит из туннеля"


def test_a_change_of_the_admin_profile_wakes_the_sync_too(tmp_path):
    st, w = fw_stand(tmp_path, settings=off())
    st.commit_of("users")
    assert "firewall.sync" in st.sched.woken()


def test_the_two_ticks_of_the_module(tmp_path):
    st, _ = fw_stand(tmp_path, settings=off())
    jobs = {j.name: j for j in st.built.jobs}
    assert set(jobs) == {"firewall.sync", "firewall.trial"}
    sync = jobs["firewall.sync"]
    assert (sync.when() if callable(sync.when) else sync.when) == Period("monitor")
    assert set(sync.wake) == {"devices", "users", "peers", "resolver", "slots"}
    trial = jobs["firewall.trial"]
    # срок идущей пробы такт называет сам (ответ запуска, `Timer.after` при старте); страховка — каждые 10 с со
    # сдвигом: проба, начатая до перезапуска процесса, закрывается и без будильника
    assert (trial.when() if callable(trial.when) else trial.when) == Every(10) and trial.jitter > 0


def test_the_same_facts_place_no_second_table(tmp_path):
    st, w = fw_stand(tmp_path, settings=off())
    assert st.api.sync() == "nat"
    assert st.api.sync() == "ok", "совпавшая таблица при выключенном фильтре — не «ok» (как в 4.2.0)"
    assert w.scene.puts()[-1] == w.scene.accepted, "вторая сверка без изменений поставила другую таблицу"


def test_a_sync_with_the_filter_on_answers_applied_then_ok(tmp_path):
    st, w = fw_stand(tmp_path, settings=on(OUTSIDE))
    assert st.api.sync() == "applied"
    assert st.api.sync() == "ok"


def test_a_link_of_a_gateway_of_another_line_stays_in_the_table(tmp_path):
    """Слот чужой линии: сервер держит его линк и выход наружу — линк в таблице, как любой."""
    def links(w: _make.World) -> None:
        w.link("awg-gw1", port=51901, gw4="10.9.1.2", vps4="10.9.1.1", transit=True)
        w.link("awg-gw2", port=51902, gw4="10.9.2.2", vps4="10.9.2.1", transit=False)    # чужой линии
    st, w = fw_stand(tmp_path, settings=off(), prepare=links)
    tick(st)
    spec = last_put(w)
    assert {"awg-gw1", "awg-gw2"} <= set(spec.link_ifs), "линк слота чужой линии выпал из таблицы"
    assert {51901, 51902} <= set(spec.udp_ports), "порт линка слота чужой линии закрыт"
    assert nets(["10.9.1.2", "10.9.2.2"]) <= nets(spec.link_peers4)


def test_transit_between_links_only_with_two_transit_links(tmp_path):
    def one(w: _make.World) -> None:
        w.link("awg-gw1", port=51901, gw4="10.9.1.2", vps4="10.9.1.1")
    st, w = fw_stand(tmp_path / "one", settings=off(), prepare=one)
    tick(st)
    assert last_put(w).peer_link_ifs == (), "транзит линк ↔ линк открыт при одном линке"

    def two(w: _make.World) -> None:
        w.link("awg-gw1", port=51901, gw4="10.9.1.2", vps4="10.9.1.1")
        w.link("awg-gw2", port=51902, gw4="10.9.2.2", vps4="10.9.2.1")
    st2, w2 = fw_stand(tmp_path / "two", settings=off(), prepare=two)
    tick(st2)
    assert set(last_put(w2).peer_link_ifs) == {"awg-gw1", "awg-gw2"}


def test_each_quarantined_link_gets_its_own_pair(tmp_path):
    def links(w: _make.World) -> None:
        w.link("awg-j1", port=51911, gw4="10.9.11.2", vps4="10.9.11.1", quarantined=True, transit=False)
        w.link("awg-j2", port=51912, gw4="10.9.12.2", vps4="10.9.12.1", quarantined=True, transit=False)
    st, w = fw_stand(tmp_path, settings=off(), prepare=links)
    tick(st)
    spec = last_put(w)
    pairs = {(q.link, q.vps, q.gw) for q in spec.quarantine_pairs}
    assert pairs == {("awg-j1", "10.9.11.1", "10.9.11.2"), ("awg-j2", "10.9.12.1", "10.9.12.2")}


def test_an_unread_fact_places_no_table_and_names_the_operation(tmp_path):
    from awgbot.agent.kernel.host import HostRefusal, HostRefused
    from tests5.kit import refused
    st, w = fw_stand(tmp_path, settings=off())
    w.peers.reset("heads").raises("heads", HostRefused(HostRefusal(op="iface.heads", code="failed", why="read")))
    e = refused(st.api.sync)
    assert (e.name, e.data.get("via"), e.data.get("op")) == ("unavailable", "core", "iface.heads")
    assert w.scene.puts() == [], "таблица без портов интерфейсов поставлена"


def test_an_unknown_section_of_the_reserve_places_no_table(tmp_path):
    from awgbot.agent.firewall.api import FactsUnknown
    st, w = fw_stand(tmp_path, settings=off())
    w.sections.reset("extra").raises("extra", FactsUnknown("DUMMY"))
    with pytest.raises(Exception):
        st.api.sync()
    assert w.scene.puts() == [], "таблица без раздела резерва поставлена"


def test_an_unresolved_name_keeps_the_addresses_of_the_accepted_table(tmp_path):
    names = Names()
    names.silent.add("home.example.org")

    def before(w: _make.World) -> None:
        w.scene.accept(filter=True, ssh_allow4=("198.51.100.7",), tunnel_nets4=(SUBNET,),
                       ssh_notes=(HostNote(name="home.example.org", nets=("198.51.100.7",)),))
    st, w = fw_stand(tmp_path, settings=on("home.example.org"), names=names, prepare=before)
    got = st.api.resolved()
    assert got.unresolved == ["home.example.org"] and got.held == ["home.example.org"]
    assert nets(got.allow4) == nets(["198.51.100.7"]), "имя, которое не разрешилось, закрыло вход"
    tick(st)
    assert nets(last_put(w).ssh_allow4) == nets(["198.51.100.7"])


def test_the_list_sets_have_no_overlaps_and_v6_goes_apart(tmp_path):
    st, w = fw_stand(tmp_path, settings=on("198.51.100.0/24", "198.51.100.7", "2001:db8::10", "2001:db8::/32"))
    got = st.api.resolved()
    assert nets(got.allow4) == nets(["198.51.100.0/24"]), "набор IPv4 с пересечением"
    assert nets(got.allow6) == nets(["2001:db8::/32"]), "набор IPv6 с пересечением"


def test_an_empty_list_with_the_filter_on_is_open_to_all(tmp_path):
    st, w = fw_stand(tmp_path, settings={"app.firewall.enabled": True, "app.firewall.ssh_allow": []})
    assert st.api.resolved().open_to_all is True
    tick(st)
    spec = last_put(w)
    assert spec.ssh_open is True
    assert nets(spec.tunnel_admin4) == nets([ADMIN]), "«открыт всем снаружи» снял правило входа из туннеля"
