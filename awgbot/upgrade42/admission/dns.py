"""dns.py — освободится ли порт 53 адресов резолвера.

4.2.0 держит его общей службой dnsmasq, 5.0.0 — своим экземпляром. Служба уйдёт с порта, только если она наша: чужой
держатель, служба, у которой спрашивает DNS сам сервер, и служба с чужими настройками — отказ. Суждение о сервере — то же, что у
`install/lib/dnsport.sh:free_port`: разошлись бы — отказ пришёл бы посреди переключения.

Ответы системы — файлами рядом с прочими (`source.host`): `resolv` — /etc/resolv.conf, за ним, если он ведёт на
заглушку systemd-resolved, /run/systemd/resolve/resolv.conf; `addr` — `ip -4 -o addr show`.
"""
from __future__ import annotations

import re
from typing import Final, Iterator

from ..errors import SourceError
from ..source import host
from ..source.host import Listener
from .common import DNS, About

D: Final = "/etc/dnsmasq.d"
_SERVER: Final = (f"{D}/awgbot-resolver.conf", f"{D}/awgbot-base.conf")
_GATEWAY: Final = re.compile(r"awg-gw.*\.conf")
_INSTALLED: Final = "/etc/awg-gw/dnsmasq.installed"            # общую службу ставила 4.2.0
_DISTRO: Final = frozenset({"README", "ubuntu-fan"})           # кладёт пакет, службы не требует
_ANY: Final = frozenset({"0.0.0.0", "*"})
_STUB: Final = frozenset({"127.0.0.53", "127.0.0.54"})


def _lines(a: About, path: str) -> list[str]:
    """Действующие строки файла dnsmasq; файла нет — пусто."""
    return [line for raw in (a.site.tree.text(path) or "").splitlines() if (line := raw.partition("#")[0].strip())]


def _own_files(a: About) -> tuple[str, ...]:
    if a.site.role == "server":
        return _SERVER
    return tuple(f"{D}/{n}" for n in a.site.tree.names(D) or {} if _GATEWAY.fullmatch(n))


def _wanted(a: About) -> frozenset[str]:
    """Адреса, которые займёт экземпляр 5.0.0, — те, что слушает 4.2.0."""
    said = (line.partition("=") for path in _own_files(a) for line in _lines(a, path))
    return frozenset(addr.strip() for name, _eq, value in said if name.strip() == "listen-address" for addr in value.split(","))


def _holders(a: About) -> tuple[list[Listener], list[Listener]]:
    """Кто держит наши адреса: общая служба dnsmasq и все прочие."""
    wanted = _wanted(a)
    on = [x for x in host.listeners(a.site.tree, a.facts) if wanted and x.address in wanted | _ANY]
    pid = a.units[DNS].pid
    ours = [x for x in on if pid and x.holders and all(p == pid for _n, p in x.holders)]
    return ours, [x for x in on if x not in ours]


def _fact(a: About, name: str) -> str:
    text = a.site.tree.text(f"{a.facts}/{name}")
    if text is None:
        raise SourceError(f"{a.facts}/{name}", "missing")
    return text


def _of_host(a: About, ours: list[Listener]) -> bool:
    """Спрашивает ли DNS у общей службы сам сервер; без `nameserver` библиотека спрашивает 127.0.0.1."""
    asked = set(re.findall(r"^\s*nameserver\s+(\S+)", _fact(a, "resolv"), re.MULTILINE))
    if not asked:
        return True
    hears = {x.address for x in ours}
    if hears & _ANY:
        hears |= set(re.findall(r"\sinet\s+([0-9.]+)", _fact(a, "addr")))
    return any(n in hears or n == "::1" or n.startswith("127.") for n in asked - _STUB)


def busy(a: About) -> Iterator[str]:
    ours, others = _holders(a)
    yield from dict.fromkeys(f"{x.address} {x.holders[0][0] if x.holders else '?'}" for x in others)
    # на шлюзе хосту по-прежнему ответит 127.0.0.1: его слушает и экземпляр 5.0.0
    if ours and a.site.role == "server" and _of_host(a, ours):
        yield from dict.fromkeys(f"{x.address} {DNS}" for x in ours)


def shared(a: About) -> Iterator[str]:
    """Что ещё держит на себе общая служба шлюза, — пока наши адреса у неё, без её остановки их не освободить."""
    if not _holders(a)[0]:
        return
    tree, own = a.site.tree, _own_files(a)
    if tree.raw(_INSTALLED) is None:
        yield DNS
    # dnsmasq читает каталог весь, кроме имён с точкой впереди, тильдой или решёткой
    files = ("/etc/dnsmasq.conf", *(f"{D}/{n}" for n, kind in (tree.names(D) or {}).items()
                                    if kind == "file" and n not in _DISTRO and n[0] not in ".#" and n[-1] not in "~#"))
    for path in files:
        if path not in own and [x for x in _lines(a, path) if not x.startswith("conf-dir=")]:
            yield path
