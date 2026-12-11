"""`dns.resolver_bind`: привязка своего экземпляра резолвера сервера по факту — адреса экземпляра по обоим его файлам,
состояние и главный процесс юнита (`systemctl show`), слушатели UDP :53 (`ss`) по правилу части скрипта резолвера
`install/lib/dnsport.sh`, системная служба dnsmasq — по группе процесса от корня.

Цена ошибки: свой экземпляр, чей главный процесс стоит в строке `ss` не первым, — «чужой держит порт», тревога при
живом резолвере; слушатель на `*` не узнан — чужой на всех адресах не виден; `[::]` или системный резолвер на
127.0.0.53 принят за помеху — ложная тревога; dnsmasq контейнера или libvirt назван системной службой — монитор
советует выключить чужую службу хоста; адреса перехвата не прочитаны — мёртвый перехват не слышит никто; отказ
программы, отданный пустым ответом, — «никто не слушает»; свой юнит на перезапуске (MainPID=0) назван чужим; совет
выключить системную службу, через которую ищет имена сам сервер, — хост без DNS; программы на каждом такте у сервера
без экземпляра.
"""
from __future__ import annotations

import pytest

from awgbot.core.dns.bind import bind_of
from tests5.core.dns._make import USERS_CONF
from tests5.kit.core import outcome

MINE = 4242
SHOW = ["show", "awgbot-dns.service", "--property=ActiveState", "--property=MainPID",
        "--property=ActiveEnterTimestampMonotonic"]
SS = ["-Hlnup", "sport = :53"]
INTERCEPT_CONF = "/etc/awgbot-dns/conf.d/awgbot-intercept.conf"
USERS, CATCH = "10.8.1.1", "10.255.53.1"
SYS_V2 = "0::/system.slice/dnsmasq.service\n"


def _line(loc: str, *owners: tuple[str, int]) -> str:
    users = ",".join(f'("{n}",pid={p},fd=4)' for n, p in owners)
    return f"UNCONN 0 0 {loc}:53 0.0.0.0:*" + (f" users:({users})" if users else "") + "\n"


def _pids(got):
    return [(str(a), n, p) for a, n, p in got[1]]


def test_the_main_process_not_first_in_the_line_is_still_ours():
    out = _line(USERS, ("dnsmasq", 4300), ("dnsmasq", MINE)) + _line(CATCH, ("dnsmasq", 4300), ("dnsmasq", MINE))
    assert bind_of(out, MINE) == ((USERS, CATCH), ())


@pytest.mark.parametrize("loc, want", [("*", "0.0.0.0"), ("0.0.0.0", "0.0.0.0"), (f"{USERS}%awg0", USERS)])
def test_foreign_listeners_on_ipv4_are_named_with_their_address_and_pids(loc, want):
    assert _pids(bind_of(_line(loc, ("pihole-FTL", 77), ("pihole-FTL", 78)), MINE)) == [(want, "pihole-FTL", (77, 78))]


@pytest.mark.parametrize("loc", ["[::]", "[::1]", "[fe80::1]%eth0", "127.0.0.53%lo", "127.0.0.54"])
def test_ipv6_and_the_system_resolver_are_not_in_the_way(loc):
    assert bind_of(_line(loc, ("systemd-resolve", 9)), MINE) == ((), ())


def test_a_socket_without_a_visible_process_is_foreign_without_a_name():
    assert _pids(bind_of(_line(CATCH), MINE)) == [(CATCH, None, ())]


def _unit(core_system, state="active", pid=MINE):
    core_system.program("systemctl", out=f"ActiveState={state}\nMainPID={pid}\n", args=SHOW)


def test_the_read_names_both_files_own_and_foreign_listeners(core_system, core_as):
    core_system.file("/etc/resolv.conf", "nameserver 1.1.1.1\n")
    core_system.file(USERS_CONF, f"listen-address={USERS}\n")
    core_system.file(INTERCEPT_CONF, f"# перехват\nlisten-address={CATCH}\n")
    _unit(core_system)
    core_system.program("ss", out=_line(USERS, ("dnsmasq", 11), ("dnsmasq", MINE)) + _line("*", ("pihole-FTL", 77)),
                        args=SS)
    core_system.file("/proc/77/cgroup", "0::/system.slice/pihole-FTL.service\n")
    got = core_as("agent").call("dns.resolver_bind")
    assert (got.active, tuple(got.users), tuple(got.intercept), tuple(got.own)) == (True, (USERS,), (CATCH,), (USERS,))
    assert [(str(h.addr), h.proc, h.group) for h in got.holders] == [("0.0.0.0", "pihole-FTL", "other")], got
    assert got.host_dns is False


def test_the_groups_are_known_from_the_root_system_dnsmasq_own_unit_container_and_unknown(core_system, core_as):
    core_system.file("/etc/resolv.conf", "nameserver 1.1.1.1\n")
    core_system.file(INTERCEPT_CONF, f"listen-address={CATCH}\n")
    _unit(core_system, "activating", 0)
    core_system.program("ss", out=_line("*", ("dnsmasq", 50), ("dnsmasq", 51)) + _line(CATCH, ("dnsmasq", 60))
                        + _line("192.0.2.10", ("dnsmasq", 70)) + _line(USERS, ("dnsmasq", 80)), args=SS)
    core_system.file("/proc/50/cgroup", SYS_V2)
    core_system.file("/proc/51/cgroup", "4:pids:/system.slice/dnsmasq.service\n3:cpuset:/\n"
                                        "1:name=systemd:/system.slice/dnsmasq.service\n")
    core_system.file("/proc/60/cgroup", "0::/lxc.payload.c1/system.slice/dnsmasq.service\n")
    core_system.file("/proc/80/cgroup", "0::/system.slice/awgbot-dns.service\n")
    got = core_as("agent").call("dns.resolver_bind")
    assert tuple(got.users) == () and tuple(got.own) == () and got.active is False, got
    assert [(str(h.addr), h.group) for h in got.holders] == [("0.0.0.0", "system_dnsmasq"), (CATCH, "other"),
                                                             ("192.0.2.10", None), (USERS, "own_unit")]
    assert got.host_dns is False


def _system_on(core_system, loc):
    core_system.file(INTERCEPT_CONF, f"listen-address={CATCH}\n")
    _unit(core_system)
    core_system.program("ss", out=_line(loc, ("dnsmasq", 50)), args=SS)
    core_system.file("/proc/50/cgroup", SYS_V2)


@pytest.mark.parametrize("resolv, resolved, loc, want", [
    (None, None, "*", True),                                      # без файла библиотека спрашивает 127.0.0.1
    ("nameserver 127.0.0.1\n", None, CATCH, True),
    ("nameserver 1.1.1.1\n", None, "*", False),
    (f"nameserver {CATCH}\n", None, CATCH, True),
    ("nameserver 127.0.0.53\n", "nameserver 127.0.0.53\nnameserver 9.9.9.9\n", "*", False),
    ("nameserver 127.0.0.53\n", "nameserver 127.0.0.1\n", CATCH, True),
])
def test_the_system_dnsmasq_as_the_dns_of_the_server_follows_the_script_rule(core_system, core_as, resolv,
                                                                              resolved, loc, want):
    _system_on(core_system, loc)
    if resolv is not None:
        core_system.file("/etc/resolv.conf", resolv)
    if resolved is not None:
        core_system.file("/run/systemd/resolve/resolv.conf", resolved)
    core_system.program("ip", out="2: eth0    inet 198.51.100.7/24 brd 198.51.100.255 scope global eth0\n")
    assert core_as("agent").call("dns.resolver_bind").host_dns is want


def test_on_all_addresses_any_own_address_of_the_server_is_hers(core_system, core_as):
    _system_on(core_system, "*")
    core_system.file("/etc/resolv.conf", "nameserver 198.51.100.7\n")
    core_system.program("ip", out="2: eth0    inet 198.51.100.7/24 brd 198.51.100.255 scope global eth0\n")
    assert core_as("agent").call("dns.resolver_bind").host_dns is True


def test_a_stopped_unit_owns_nothing_and_a_silent_systemd_is_unknown(core_system, core_as):
    core_system.file(USERS_CONF, f"listen-address={USERS}\n")
    _unit(core_system, "inactive", 0)
    core_system.program("ss", out="", args=SS)
    got = core_as("agent").call("dns.resolver_bind")
    assert (got.active, tuple(got.own), tuple(got.holders)) == (False, (), ()), got


@pytest.mark.parametrize("state, active, starting", [
    ("active", True, False), ("reloading", True, False), ("activating", False, True),
    ("inactive", False, False), ("failed", False, False), ("deactivating", False, False),
])
def test_a_unit_that_is_coming_up_is_starting_not_active(core_system, core_as, state, active, starting):
    """Пауза перед перезапуском по `Restart=` systemd тоже показывает `activating` — тот же факт."""
    core_system.file(USERS_CONF, f"listen-address={USERS}\n")
    _unit(core_system, state, 0)
    core_system.program("ss", out="", args=SS)
    got = core_as("agent").call("dns.resolver_bind")
    assert (got.active, got.starting) == (active, starting), got


def test_a_systemd_without_the_state_is_unknown(core_system, core_as):
    core_system.file(USERS_CONF, f"listen-address={USERS}\n")
    core_system.program("systemctl", out="", args=SHOW)
    core_system.program("ss", out="", args=SS)
    got = core_as("agent").call("dns.resolver_bind")
    assert (got.active, got.starting) == (None, False), got


def test_without_addresses_no_program_runs(core_system, core_as):
    core_system.program("systemctl", out=f"ActiveState=activating\nMainPID={MINE}\n", args=SHOW)
    core_system.program("ss", out="", args=SS)
    got = core_as("agent").call("dns.resolver_bind")
    assert (got.active, tuple(got.users), tuple(got.intercept), tuple(got.holders)) == (None, (), (), ()), got
    assert got.starting is False
    assert core_system.calls("systemctl") == [] and core_system.calls("ss") == []


def test_an_unreadable_intercept_file_is_failed_read_not_no_addresses(core_system, core_as):
    core_system.unreadable(INTERCEPT_CONF)
    _unit(core_system)
    core_system.program("ss", out="", args=SS)
    outcome.assert_refusal(core_as("agent").refused("dns.resolver_bind"), "failed", "read")


def test_ss_that_refuses_is_a_refusal_not_nobody_listening(core_system, core_as):
    core_system.file(USERS_CONF, f"listen-address={USERS}\n")
    _unit(core_system)
    core_system.program("ss", code=1, err="Cannot open netlink socket: Permission denied\n")
    outcome.assert_refusal(core_as("agent").refused("dns.resolver_bind"), "failed", "exit", program="ss", code=1)


def test_the_read_is_served_to_the_server_only(core_system, core_as):
    from awgbot.core.dns.api import SERVED
    assert "resolver_bind" in SERVED["server"] and "resolver_bind" not in SERVED["gateway"]
