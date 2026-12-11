"""Сколько секунд свой резолвер запущен: `ActiveEnterTimestampMonotonic` из того же `systemctl show` против монотонных
часов хоста — в ответе `lan.resolver_bind` и `dns.resolver_bind` полем `up_s`.

Цена ошибки: отметка 0 (юнит в «active» не входил), мусор или отметка позже «сейчас», отданные числом, дают льготу
вердикта там, где её нет, — живая беда «адрес не держит никто» молчит; «не узнать», отданное нулём, — то же самое.
"""
from __future__ import annotations

import pytest

from awgbot.core.dns import bind as dns_bind
from awgbot.core.lan import bind as lan_bind
from awgbot.core.os.host import Done
from awgbot.core.os.unitup import up_s
from awgbot.proto.types import Addr4

MINE = 4242
NOW = 1000.0                                    # секунд монотонных часов хоста


@pytest.mark.parametrize("raw, want", [
    ("995000000", 5), ("995000001", 4), ("969000000", 31), ("1000000000", 0), (" 970000000\n", 30),
    ("0", None), ("", None), ("n/a", None), ("-5", None), ("1.5", None), ("٣", None), ("1000000001", None),
])
def test_the_timestamp_is_whole_seconds_against_the_monotonic_clock_or_unknown(raw, want):
    assert up_s(raw, NOW) == want


class _Host:
    """Хост с выводом программ по имени; файлов нет."""

    def __init__(self, show: str, ss: str = "") -> None:
        self.out = {"systemctl": show, "ss": ss}
        self.argv: list[list[str]] = []

    def run(self, argv, *, timeout, stdin=None, env=None, ok=(0,)):
        self.argv.append(list(argv))
        return Done(code=0, out=self.out[argv[0]], err="")

    def read(self, path, *, limit=0):
        raise FileNotFoundError(path)


def _line(loc: str) -> str:
    return f'UNCONN 0 0 {loc}:53 0.0.0.0:* users:(("dnsmasq",pid={MINE},fd=4))\n'


def test_the_gateway_read_counts_the_running_time_by_the_given_clock():
    host = _Host(f"ActiveState=active\nMainPID={MINE}\nActiveEnterTimestampMonotonic=995000000\n", _line("127.0.0.1"))
    got = lan_bind.resolver_bind(host, clock=lambda: NOW)          # type: ignore[arg-type]
    assert (got.active, got.up_s) == (True, 5), got
    assert host.argv[0][-1] == "--property=ActiveEnterTimestampMonotonic", "срок — тем же вызовом systemctl"
    assert len(host.argv) == 2, "новой программы ради срока нет"


@pytest.mark.parametrize("show", ["ActiveState=active\nMainPID=1\n",
                                  "ActiveState=active\nMainPID=1\nActiveEnterTimestampMonotonic=0\n"])
def test_the_gateway_read_without_a_timestamp_is_unknown_not_zero(show):
    assert lan_bind.resolver_bind(_Host(show), clock=lambda: NOW).up_s is None   # type: ignore[arg-type]


def test_a_stopped_gateway_unit_has_no_running_time():
    host = _Host("ActiveState=inactive\nMainPID=0\nActiveEnterTimestampMonotonic=995000000\n")
    assert lan_bind.resolver_bind(host, clock=lambda: NOW).up_s is None          # type: ignore[arg-type]


@pytest.mark.parametrize("state, want", [("active", 31), ("reloading", 31), ("inactive", None), ("failed", None),
                                         ("", None)])
def test_the_server_read_counts_the_running_time_only_for_a_running_unit(state, want):
    host = _Host(f"ActiveState={state}\nMainPID={MINE}\nActiveEnterTimestampMonotonic=969000000\n",
                 _line("10.8.1.1"))
    got = dns_bind.resolver_bind(host, "awgbot-dns", users=(Addr4("10.8.1.1"),), intercept=(),  # type: ignore[arg-type]
                                 clock=lambda: NOW)
    assert got.up_s == want, got
    assert host.argv[0][-1] == "--property=ActiveEnterTimestampMonotonic" and len(host.argv) == 2, host.argv


def test_the_read_over_the_wire_carries_the_running_time(core_gateway, core_system, core_as):
    """Через службу хоста: поле доходит до агента; отметка 0 — «не узнать», а не ноль секунд."""
    show = ["show", "awg-gw-dns.service", "--property=ActiveState", "--property=MainPID",
            "--property=ActiveEnterTimestampMonotonic"]
    core_system.program("systemctl", out=f"ActiveState=active\nMainPID={MINE}\nActiveEnterTimestampMonotonic=0\n",
                        args=show)
    core_system.program("ss", out=_line("127.0.0.1"), args=["-Hlnup", "sport = :53"])
    got = core_as("agent").call("lan.resolver_bind")
    assert got.active is True and got.up_s is None, got
