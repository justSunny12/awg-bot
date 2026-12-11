"""bind.py — привязка своего резолвера шлюза по факту: состояние и главный процесс юнита, слушатели UDP :53.

Правило разбора — то же, что у скрипта обвязки (`port53_list`, `dns_bound` в `routing-gw-setup.sh`), иначе
монитор и применение разошлись бы в том, чей сокет: у сокета бывает несколько владельцев (дети dnsmasq наследуют
сокеты), и главный процесс может стоять в строке `ss` не первым — в счёт все pid строки; `%интерфейс` у адреса
снимается. Вердикт (работает, ожидание, занят чужим) — у агента: адрес шлюза в локальной сети знает он.
"""
from __future__ import annotations

import ipaddress
import re
import time
from typing import Callable, Final, get_args

from awgbot.common import timeouts
from awgbot.core.lan._res import DNS_UNIT
from awgbot.core.lan.model import LISTENERS, PROC, Listener, ResolverBind
from awgbot.core.os import unitup
from awgbot.core.os.host import Host
from awgbot.core.unit.model import ActiveState
from awgbot.proto.types import Addr4

# две программы в одном классе «чтение» — каждой половина срока без запаса на ответ
PROG_S: Final = (timeouts.LOCAL_READ - 1.0) / 2
ALL: Final = "0.0.0.0"
# системный резолвер (systemd-resolved) на своих адресах петли адресам шлюза не мешает
_SYSTEM: Final = frozenset({"127.0.0.53", "127.0.0.54"})
_PID: Final = re.compile(r"pid=(\d+)")
_NAME: Final = re.compile(r'\(\("([^"]*)"')
_PROC: Final = re.compile(r"[A-Za-z0-9._@:+-]{1,%d}" % PROC)


def resolver_bind(host: Host, *, clock: Callable[[], float] = time.monotonic) -> ResolverBind:
    """`clock` — монотонные часы хоста, против которых считается, сколько юнит запущен."""
    shown = host.run(["systemctl", "show", DNS_UNIT, "--property=ActiveState", "--property=MainPID",
                      f"--property={unitup.PROP}"], timeout=PROG_S).out
    got = dict(line.split("=", 1) for line in shown.splitlines() if "=" in line)
    active = got.get("ActiveState", "").strip()
    raw = got.get("MainPID", "").strip()
    pid = int(raw) if raw.isascii() and raw.isdigit() and 0 < int(raw) < 1 << 31 else None
    known = active in get_args(ActiveState) and active != ""
    if active != "active":
        # не запущен (или не узнать) — привязка вердикту не нужна, слушателей не читаем
        return ResolverBind(active=False if known else None, own=(), foreign=(), up_s=None)
    up = unitup.up_s(got.get(unitup.PROP, ""), clock())
    out = host.run(["ss", "-Hlnup", "sport = :53"], timeout=PROG_S).out
    own, foreign = bind_of(out, pid)
    return ResolverBind(active=True, own=own, foreign=foreign, up_s=up)


def bind_of(out: str, main_pid: int | None) -> tuple[tuple[Addr4, ...], tuple[Listener, ...]]:
    """Строки `ss -Hlnup 'sport = :53'` → (адреса, где порт держит `main_pid`; прочие слушатели). `*` — все адреса
    обоих семейств (`0.0.0.0`); IPv6 и 127.0.0.53/54 — мимо; повтор адреса — один раз."""
    own: list[Addr4] = []
    foreign: list[Listener] = []
    for line in out.splitlines():
        cols = line.split()
        if len(cols) < 4 or not cols[3].endswith(":53"):
            continue
        loc = cols[3][:-3].split("%", 1)[0]
        if loc == "*":
            loc = ALL
        try:
            ipaddress.IPv4Address(loc)
        except ValueError:
            continue
        if loc in _SYSTEM:
            continue
        addr = Addr4(loc)
        if main_pid is not None and main_pid in {int(p) for p in _PID.findall(line)}:
            if addr not in own:
                own.append(addr)
            continue
        m = _NAME.search(line)
        name = m.group(1) if m is not None and _PROC.fullmatch(m.group(1)) else None
        item = Listener(addr=addr, proc=name)
        if item not in foreign:
            foreign.append(item)
    return tuple(own[:LISTENERS]), tuple(foreign[:LISTENERS])


__all__ = ["ALL", "PROG_S", "bind_of", "resolver_bind"]
