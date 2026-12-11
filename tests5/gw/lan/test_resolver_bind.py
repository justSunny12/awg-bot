"""Резолвер VPN-транзита шлюза — свой экземпляр (`awg-gw-dns.service`, `bind-dynamic`) — по факту привязки, и отказ
«порт 53 занят».

Монитор судит резолвер по чтению `lan.resolver_bind` (юнит и слушатели :53): не запущен — отказ; адрес шлюза держит
свой экземпляр — работает; адрес шлюза или все адреса держит чужой — отказ с именем и адресом; иначе — ожидание,
которое проблемой не считается ни монитором, ни панелью. Адрес шлюза сменился в той же подсети — обвязка
перевыставляется, как при переезде интерфейса. Порт 53 при применении держит чужой процесс — его имя и адрес идут
из итога обвязки в проверку транзита, в поле события и в текст администратору.

Цена ошибки: чужой, занявший адрес шлюза между применениями, не виден, и наборы молча не наполняются (проверка по
одному «юнит запущен»); поздний DHCP или мост OMV дают тревогу при живом резолвере; сменившийся адрес шлюза — вечное
«ожидание» без тревоги, и DNS локальной сети мёртв молча; администратор видит «порт занят» без имени и адреса.
"""
from __future__ import annotations

from awgbot.agent.gw.lan import status
from awgbot.agent.gw.mon import rule
from awgbot.agent.gw.mon.rule import check_field
from awgbot.bot.handlers.gateway import panel
from awgbot.core.lan.model import Listener
from awgbot.render.gateway import own

from ._make import LAN_ADDR, check, lan_stand, probe

OTHER = "192.168.50.77"                          # другой адрес той же подсети


def _resolver(st, **kw):
    _, checks = st.api.observe(probe(**kw))
    return check(checks, "resolver"), check(checks, "upstream")


def _healed(scene) -> int:
    return sum(1 for c in scene.gw_host.calls if c.op == "reassert")


def test_the_monitor_reads_the_binding_not_the_unit_state(tmp_path):
    st, scene, _ = lan_stand(tmp_path)
    st.api.observe(probe())
    assert "lan.resolver_bind" in scene.ops() and "unit.state" not in scene.ops(), scene.ops()


def test_a_running_unit_holding_the_lan_address_works(tmp_path):
    st, scene, _ = lan_stand(tmp_path)
    resolver, upstream = _resolver(st)
    assert resolver.ok is True and resolver.note is None, resolver
    assert upstream.ok is not None, upstream


def test_a_running_unit_without_the_lan_address_yet_is_waiting_and_not_a_problem(tmp_path):
    """bind-dynamic: адреса ещё нет — экземпляр займёт его сам; ожидание, апстрим по-прежнему судят (127.0.0.1)."""
    st, scene, _ = lan_stand(tmp_path)
    scene.lan_addrs = ()
    _, checks = st.api.observe(probe())
    resolver, upstream = check(checks, "resolver"), check(checks, "upstream")
    assert resolver.ok is None, f"адреса нет при запущенном юните — а проверка {resolver}"
    assert resolver.note is not None and resolver.note.code == "pending" and LAN_ADDR in resolver.note.names, resolver
    assert upstream.ok is True, f"резолвер жив — апстрим должны судить: {upstream}"
    assert _healed(scene) == 0 and not [c for c in checks if c.code == "transit"], "адреса подсети нет — перевыставлять нечего"
    assert rule.problems([resolver]) == 0, "ожидание адреса — в счёте проблем монитора"
    assert not panel._problem(resolver), "ожидание адреса — в проблемах панели"
    scene.lan_addrs = (LAN_ADDR + "/24",)
    assert _resolver(st)[0].ok is True, "адрес пришёл — а проверка не зелёная"


def test_unknown_still_counts_as_a_problem_in_the_lan_group(tmp_path):
    st, scene, _ = lan_stand(tmp_path)
    scene.refuse("lan.resolver_bind")
    resolver, upstream = _resolver(st)
    assert resolver.ok is None and resolver.note.code == "unread" and upstream.note.code == "unread", resolver
    assert rule.problems([resolver]) == 1 and panel._problem(resolver)


def test_a_changed_gateway_address_in_the_same_subnet_reasserts_the_plumbing(tmp_path):
    st, scene, _ = lan_stand(tmp_path)
    scene.lan_addrs = (OTHER + "/24",)
    _, checks = st.api.observe(probe())
    transit = check(checks, "transit")
    assert transit is not None and transit.ok is False and transit.heal, transit
    assert transit.note.code == "moved" and transit.note.names == (LAN_ADDR, OTHER), transit.note
    assert _healed(scene) == 1, "адрес шлюза сменился — обвязка не перевыставлена"
    assert check(checks, "resolver").ok is True, "свой экземпляр держит новый адрес — а проверка не зелёная"


def test_a_foreign_process_on_the_gateway_address_is_a_refusal_with_its_name_and_address(tmp_path):
    """Юнит запущен, а адрес шлюза держит чужой: is-active этого не видит."""
    st, scene, _ = lan_stand(tmp_path)
    scene.resolver_own = ("127.0.0.1",)
    scene.foreign = (Listener(addr=LAN_ADDR, proc="pihole-FTL"),)                 # type: ignore[arg-type]
    resolver, upstream = _resolver(st)
    assert resolver.ok is False and resolver.note.code == "failed", resolver
    assert resolver.note.names == ("lan_port53", "pihole-FTL", LAN_ADDR), resolver.note
    assert upstream.ok is not None, "экземпляр запущен — апстрим судят"
    shown = own.transit_check(check_field(resolver))
    assert "pihole-FTL" in shown and LAN_ADDR in shown and "lan_port53" not in shown, shown


def test_a_foreign_process_on_all_addresses_is_a_refusal_even_without_a_name(tmp_path):
    st, scene, _ = lan_stand(tmp_path)
    scene.resolver_own = ("127.0.0.1",)
    scene.foreign = (Listener(addr="0.0.0.0", proc=None),)                         # type: ignore[arg-type]
    resolver, _ = _resolver(st)
    assert resolver.ok is False and resolver.note.names == ("lan_port53", "", "0.0.0.0"), resolver
    shown = own.transit_check(check_field(resolver))
    assert "0.0.0.0" in shown and "процессом «" not in shown and "lan_port53" not in shown, shown


def test_a_foreign_process_elsewhere_is_not_in_the_way(tmp_path):
    st, scene, _ = lan_stand(tmp_path)
    scene.foreign = (Listener(addr="10.8.0.1", proc="named"),)                    # type: ignore[arg-type]
    assert _resolver(st)[0].ok is True


def test_the_gateway_address_on_the_host_without_the_own_instance_is_a_refusal_not_waiting(tmp_path):
    """Адрес стоит, перевыставления в этом такте нет — bind-dynamic занял бы его сразу: ждать нечего."""
    st, scene, _ = lan_stand(tmp_path)
    scene.resolver_own = ("127.0.0.1",)
    resolver, _ = _resolver(st)
    assert resolver.ok is False and resolver.note.code == "missing" and resolver.note.names == (LAN_ADDR,), resolver
    assert rule.problems([resolver]) == 1 and _healed(scene) == 0


def test_a_new_address_being_reasserted_this_tick_is_waiting(tmp_path):
    st, scene, _ = lan_stand(tmp_path)
    scene.lan_addrs = (OTHER + "/24",)
    scene.resolver_own = ("127.0.0.1",)
    _, checks = st.api.observe(probe())
    assert check(checks, "transit").heal and _healed(scene) == 1
    resolver = check(checks, "resolver")
    assert resolver.ok is None and resolver.note.code == "pending" and resolver.note.names == (OTHER,), resolver


def test_the_loopback_not_held_by_the_own_instance_is_a_refusal(tmp_path):
    """Как `dns_bound` скрипта: 127.0.0.1 — тот же адрес резолвера, что и адрес шлюза."""
    st, scene, _ = lan_stand(tmp_path)
    scene.resolver_own = (LAN_ADDR,)
    scene.foreign = (Listener(addr="127.0.0.1", proc="named"),)                    # type: ignore[arg-type]
    resolver, _ = _resolver(st)
    assert resolver.ok is False and resolver.note.names == ("lan_port53", "named", "127.0.0.1"), resolver
    scene.foreign = ()
    resolver, _ = _resolver(st)
    assert resolver.ok is False and resolver.note.code == "missing" and resolver.note.names == ("127.0.0.1",), resolver


def test_one_busy_port_is_said_once_when_both_checks_name_it(tmp_path):
    st, scene, _ = lan_stand(tmp_path)
    scene.resolver_own = ("127.0.0.1",)
    scene.foreign = (Listener(addr=LAN_ADDR, proc="pihole-FTL"),)                 # type: ignore[arg-type]
    _, checks = st.api.observe(probe(lan_fail="lan_port53", holder=("pihole-FTL", LAN_ADDR)))
    lines = [own.transit_check(check_field(c)) for c in (check(checks, "transit"), check(checks, "resolver"))]
    assert lines[0] == lines[1], lines
    shown = own.transit_broken(lines)
    assert shown.count("pihole-FTL") == 1, shown


def test_a_stopped_unit_is_down(tmp_path):
    st, scene, _ = lan_stand(tmp_path)
    for active in ("inactive", "failed", "activating"):
        scene.resolver = active
        resolver, upstream = _resolver(st)
        assert resolver.ok is False and resolver.note is not None and resolver.note.code == "down", (active, resolver)
        assert resolver.note.names == (status.RESOLVER,) and status.RESOLVER == "awg-gw-dns.service", resolver.note
        assert upstream.ok is None, upstream


def test_unread_addresses_with_a_running_unit_are_unknown_not_down(tmp_path):
    st, scene, _ = lan_stand(tmp_path)
    scene.refuse("iface.addrs_all")
    resolver, _ = _resolver(st)
    assert resolver.ok is None and resolver.note is not None and resolver.note.code == "unread", resolver


def test_a_foreign_port_holder_reaches_the_admin_with_its_name_and_address(tmp_path):
    st, _, _ = lan_stand(tmp_path)
    _, checks = st.api.observe(probe(lan_fail="lan_port53", holder=("pihole-FTL", "192.0.2.10")))
    transit = check(checks, "transit")
    assert transit.ok is False and transit.note is not None, transit
    assert transit.note.names == ("lan_port53", "pihole-FTL", "192.0.2.10"), transit.note
    field = check_field(transit)
    shown = own.transit_broken([own.transit_check(field)])
    assert "pihole-FTL" in shown and "192.0.2.10" in shown and "lan_port53" not in shown, shown


def test_a_holder_without_a_name_or_an_address_keeps_what_is_known(tmp_path):
    st, _, _ = lan_stand(tmp_path)
    _, checks = st.api.observe(probe(lan_fail="lan_port53", holder=("named", None)))
    assert check(checks, "transit").note.names == ("lan_port53", "named")
    shown = own.transit_check(check_field(check(checks, "transit")))
    assert "named" in shown and "lan_port53" not in shown, shown
    _, checks = st.api.observe(probe(lan_fail="lan_port53", holder=("", "192.0.2.10")))
    assert check(checks, "transit").note.names == ("lan_port53", "", "192.0.2.10")
    shown = own.transit_check(check_field(check(checks, "transit")))
    assert "192.0.2.10" in shown and "процессом «" not in shown and "lan_port53" not in shown, shown
    _, checks = st.api.observe(probe(lan_fail="dnsmasq_down", holder=("named", "192.0.2.10")))
    assert check(checks, "transit").note.names == ("dnsmasq_down",)
    _, checks = st.api.observe(probe(lan_fail="lan_port53"))
    assert check(checks, "transit").note.names == ("lan_port53",)
