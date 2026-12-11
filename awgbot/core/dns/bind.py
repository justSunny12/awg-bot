"""bind.py — привязка своего экземпляра резолвера сервера по факту: состояние и главный процесс юнита, слушатели UDP :53.

Правило разбора — то же, что у части скрипта резолвера `install/lib/dnsport.sh` (`port_holder`, `system_dnsmasq`),
иначе монитор и применение разошлись бы в том, чей сокет: у сокета бывает несколько владельцев (дети dnsmasq
наследуют сокеты), и главный процесс может стоять в строке `ss` не первым — в счёт все pid строки; `%интерфейс` у
адреса снимается. Системная служба dnsmasq и свой юнит узнаются по группе каждого процесса сокета, путь от корня, а не
по имени; DNS ли системная служба самому серверу — по правилу `host_dns` той же части (совет выключить её иначе оставил
бы хост без DNS). Вердикт (держит свой, держит чужой, юнит не запущен, запущен, а адрес не держит никто) — у агента: какие адреса судить и в каком режиме,
решает он.
"""
from __future__ import annotations

import ipaddress
import re
import time
from typing import Callable, Final

from awgbot.common import timeouts
from awgbot.core.dns.model import LISTENERS, PROC, DnsBind, HolderGroup, PortHolder
from awgbot.core.os import unitup
from awgbot.core.os.host import Host
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4

# до трёх программ в одном классе «чтение» (третья, `ip`, — только когда системная служба держит все адреса) — каждой
# треть срока без запаса на ответ
PROG_S: Final = (timeouts.LOCAL_READ - 1.0) / 3
ALL: Final = "0.0.0.0"
CGROUP_MAX: Final = 1 << 16
RESOLV: Final = "/etc/resolv.conf"
RESOLVED: Final = "/run/systemd/resolve/resolv.conf"     # серверы, которые спрашивает заглушка systemd-resolved
# системный резолвер (systemd-resolved) на своих адресах петли адресам экземпляра не мешает
_SYSTEM: Final = frozenset({"127.0.0.53", "127.0.0.54"})
_ALIVE: Final = frozenset({"active", "reloading"})
# запуск идёт или пауза перед перезапуском по `Restart=`: systemd переводит подсостояние `auto-restart` в `activating`
_STARTING: Final = "activating"
_PID: Final = re.compile(r"pid=(\d+)")
_NAME: Final = re.compile(r'\(\("([^"]*)"')
_PROC: Final = re.compile(r"[A-Za-z0-9._@:+-]{1,%d}" % PROC)
# cgroup v2 (`0::/…`) и v1 (`N:контроллер:/…`); служба внутри контейнера (`/lxc.payload.c1/system.slice/…`) — не наша
_GROUP: Final = re.compile(r"^[0-9]+:[^:\n]*:(/[^\n]*)$", re.M)
_NS: Final = re.compile(r"^[ \t]*nameserver[ \t]+(\S+)", re.M)


def resolver_bind(host: Host, unit: str, *, users: tuple[Addr4, ...], intercept: tuple[Addr4, ...],
                  clock: Callable[[], float] = time.monotonic) -> DnsBind:
    """`clock` — монотонные часы хоста, против которых считается, сколько юнит запущен."""
    name = unit if unit.endswith(".service") else f"{unit}.service"
    shown = host.run(["systemctl", "show", name, "--property=ActiveState", "--property=MainPID",
                      f"--property={unitup.PROP}"], timeout=PROG_S).out
    got = dict(line.split("=", 1) for line in shown.splitlines() if "=" in line)
    state = got.get("ActiveState", "").strip()
    raw = got.get("MainPID", "").strip()
    pid = int(raw) if raw.isascii() and raw.isdigit() and 0 < int(raw) < 1 << 31 else None
    up = unitup.up_s(got.get(unitup.PROP, ""), clock()) if state in _ALIVE else None
    out = host.run(["ss", "-Hlnup", "sport = :53"], timeout=PROG_S).out
    own, others = bind_of(out, pid)
    groups = {"/system.slice/dnsmasq.service": "system_dnsmasq", f"/system.slice/{name}": "own_unit"}
    held = tuple(PortHolder(addr=addr, proc=proc, group=group_of(host, pids, groups)) for addr, proc, pids in others)
    system = [str(h.addr) for h in held if h.group == "system_dnsmasq"]
    return DnsBind(active=(state in _ALIVE) if state else None, users=users, intercept=intercept, own=own,
                   holders=held, host_dns=bool(system) and host_dns(host, system), up_s=up,
                   starting=state == _STARTING)


def bind_of(out: str, main_pid: int | None
            ) -> tuple[tuple[Addr4, ...], tuple[tuple[Addr4, str | None, tuple[int, ...]], ...]]:
    """Строки `ss -Hlnup 'sport = :53'` → (адреса, где порт держит `main_pid`; прочие слушатели — адрес, имя, pid
    строки). `*` — все адреса обоих семейств (`0.0.0.0`); IPv6 и 127.0.0.53/54 — мимо; повтор слушателя — один раз."""
    own: list[Addr4] = []
    foreign: list[tuple[Addr4, str | None, tuple[int, ...]]] = []
    seen: set[tuple[str, str | None]] = set()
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
        pids = tuple(dict.fromkeys(int(p) for p in _PID.findall(line)))
        if main_pid is not None and main_pid in pids:
            if addr not in own:
                own.append(addr)
            continue
        m = _NAME.search(line)
        name = m.group(1) if m is not None and _PROC.fullmatch(m.group(1)) else None
        if (addr, name) not in seen:
            seen.add((addr, name))
            foreign.append((addr, name, pids))
    return tuple(own[:LISTENERS]), tuple(foreign[:LISTENERS])


def group_of(host: Host, pids: tuple[int, ...], groups: dict[str, str]) -> HolderGroup | None:
    """Группа процессов сокета: у всех одна из `groups` (путь группы → вид) — её вид; хоть один иначе — `other`;
    процессов не видно или группа хоть одного не прочитана (процесс ушёл) — `None`."""
    if not pids:
        return None
    seen: set[str] = set()
    unknown = False
    for pid in pids:
        try:
            text = host.read(f"/proc/{pid}/cgroup", limit=CGROUP_MAX).decode("utf-8", "replace")
        except (OSError, ApiError):
            unknown = True
            continue
        # как `system_dnsmasq` части скрипта: процесс в группе, если её путь есть хоть в одной строке (у cgroup v1 —
        # строка на контроллер, часть контроллеров показывает корень)
        kinds = {groups[p] for p in _GROUP.findall(text) if p in groups}
        if len(kinds) != 1:
            return "other"
        seen |= kinds
    if len(seen) > 1:
        return "other"
    if unknown or not seen:
        return None
    return "own_unit" if seen == {"own_unit"} else "system_dnsmasq"


def _servers(host: Host, path: str) -> list[str]:
    """Серверы имён файла; нет файла или не прочитан — пусто (как `ns_of` части скрипта)."""
    try:
        text = host.read(path, limit=CGROUP_MAX).decode("utf-8", "replace")
    except (OSError, ApiError):
        return []
    return _NS.findall(text)


def host_dns(host: Host, addrs: list[str]) -> bool:
    """Сам сервер спрашивает DNS у системной службы dnsmasq, которая слушает `addrs`: правило `host_dns` части
    скрипта резолвера. Сервер имён — она, если это петля, её адрес или (она на всех адресах) любой свой IPv4-адрес
    хоста; без серверов имён библиотека спрашивает 127.0.0.1."""
    names = _servers(host, RESOLV)
    if not names:
        return True
    mine: list[str] | None = None

    def is_her(n: str) -> bool:
        nonlocal mine
        if n.startswith("127.") or n == "::1" or n in addrs:
            return True
        if ALL not in addrs:
            return False
        if mine is None:                                    # адреса хоста — только когда нужны
            try:
                listed = host.run(["ip", "-4", "-o", "addr", "show"], timeout=PROG_S).out
            except ApiError:                                # отказ ip — «своих адресов нет», как у скрипта
                listed = ""
            mine = [c[3].split("/", 1)[0] for c in (ln.split() for ln in listed.splitlines()) if len(c) > 3]
        return n in mine

    for n in names:
        if n in _SYSTEM:
            if any(is_her(m) for m in _servers(host, RESOLVED) if m not in _SYSTEM):
                return True
            continue
        if is_her(n):
            return True
    return False


__all__ = ["ALL", "PROG_S", "bind_of", "group_of", "host_dns", "resolver_bind"]
