"""`lan.resolver_bind`: привязка своего резолвера шлюза по факту — состояние и главный процесс юнита
(`systemctl show`), слушатели UDP :53 (`ss`), разобранные тем же правилом, что у скрипта обвязки.

Цена ошибки: свой экземпляр, чей главный процесс стоит в строке `ss` не первым, — «чужой держит порт», тревога при
живом резолвере; слушатель на `*` не узнан — чужой на всех адресах не виден; системный резолвер на 127.0.0.53 или
`[::]` принят за помеху — ложный отказ; отказ программы, отданный пустым ответом, — «никто не слушает».
"""
from __future__ import annotations

import pytest

from awgbot.core.lan.bind import bind_of
from awgbot.core.lan.model import Listener
from tests5.kit.core import outcome

MINE = 4242
SHOW = ["show", "awg-gw-dns.service", "--property=ActiveState", "--property=MainPID",
        "--property=ActiveEnterTimestampMonotonic"]


def _line(loc: str, *owners: tuple[str, int]) -> str:
    users = ",".join(f'("{n}",pid={p},fd=4)' for n, p in owners)
    return f"UNCONN 0 0 {loc}:53 0.0.0.0:*" + (f" users:({users})" if users else "") + "\n"


def test_the_main_process_not_first_in_the_line_is_still_ours():
    """Дети dnsmasq держат те же сокеты: первым pid строки может стоять не главный процесс."""
    out = _line("127.0.0.1", ("dnsmasq", 4300), ("dnsmasq", MINE)) + _line("192.168.1.10", ("dnsmasq", 4300),
                                                                           ("dnsmasq", MINE))
    assert bind_of(out, MINE) == (("127.0.0.1", "192.168.1.10"), ())


@pytest.mark.parametrize("loc, want", [("*", "0.0.0.0"), ("0.0.0.0", "0.0.0.0"), ("192.168.1.10%eth0", "192.168.1.10"),
                                       ("127.0.0.1", "127.0.0.1")])
def test_foreign_listeners_on_ipv4_are_named_with_their_address(loc, want):
    assert bind_of(_line(loc, ("pihole-FTL", 77)), MINE) == ((), (Listener(addr=want, proc="pihole-FTL"),))  # type: ignore[arg-type]


@pytest.mark.parametrize("loc", ["[::]", "[::1]", "[fe80::1]%eth0", "127.0.0.53%lo", "127.0.0.54"])
def test_ipv6_and_the_system_resolver_are_not_in_the_way(loc):
    assert bind_of(_line(loc, ("systemd-resolve", 9)), MINE) == ((), ())


def test_a_socket_without_a_visible_process_is_foreign_without_a_name():
    assert bind_of(_line("192.168.1.10"), MINE) == ((), (Listener(addr="192.168.1.10", proc=None),))  # type: ignore[arg-type]


def test_a_name_out_of_form_is_unknown_and_an_unknown_main_process_owns_nothing():
    got = bind_of(_line("0.0.0.0", ("bad name<b>", MINE)), None)
    assert got == ((), (Listener(addr="0.0.0.0", proc=None),)), got                              # type: ignore[arg-type]


def test_the_read_names_state_own_and_foreign_listeners(core_gateway, core_system, core_as):
    core_system.program("systemctl", out=f"ActiveState=active\nMainPID={MINE}\n", args=SHOW)
    core_system.program("ss", out=_line("127.0.0.1", ("dnsmasq", MINE)) + _line("192.168.1.10", ("dnsmasq", MINE))
                        + _line("*", ("pihole-FTL", 77)), args=["-Hlnup", "sport = :53"])
    got = core_as("agent").call("lan.resolver_bind")
    assert got.active is True and tuple(got.own) == ("127.0.0.1", "192.168.1.10"), got
    assert [(str(x.addr), x.proc) for x in got.foreign] == [("0.0.0.0", "pihole-FTL")], got


def test_a_stopped_unit_owns_nothing_and_listeners_are_not_read(core_gateway, core_system, core_as):
    """Не запущен — вердикту привязка не нужна: `ss` не зовётся (здесь он отказал бы)."""
    core_system.program("systemctl", out="ActiveState=inactive\nMainPID=0\n", args=SHOW)
    core_system.program("ss", code=1, err="DUMMY\n")
    got = core_as("agent").call("lan.resolver_bind")
    assert got.active is False and not got.own and not got.foreign, got


def test_a_state_word_this_release_does_not_know_is_unknown(core_gateway, core_system, core_as):
    core_system.program("systemctl", out="ActiveState=refreshing\nMainPID=0\n", args=SHOW)
    core_system.program("ss", out="", args=["-Hlnup", "sport = :53"])
    assert core_as("agent").call("lan.resolver_bind").active is None


def test_ss_that_refuses_is_a_refusal_not_nobody_listening(core_gateway, core_system, core_as):
    core_system.program("systemctl", out=f"ActiveState=active\nMainPID={MINE}\n", args=SHOW)
    core_system.program("ss", code=1, err="Cannot open netlink socket: Permission denied\n")
    outcome.assert_refusal(core_as("agent").refused("lan.resolver_bind"), "failed", "exit", program="ss", code=1)
