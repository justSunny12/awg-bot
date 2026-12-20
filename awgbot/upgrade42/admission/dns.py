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
from ..source import dnsmasq, host
from ..source.host import Listener
from .common import DNS, About

_SERVER: Final = (f"{dnsmasq.D}/awgbot-resolver.conf", f"{dnsmasq.D}/awgbot-base.conf")
_ANY: Final = frozenset({"0.0.0.0", "*"})
_STUB: Final = frozenset({"127.0.0.53", "127.0.0.54"})


def _own_files(a: About) -> tuple[str, ...]:
    return _SERVER if a.site.role == "server" else dnsmasq.ours(a.site.tree)


def _wanted(a: About) -> frozenset[str]:
    """Адреса, которые займёт экземпляр 5.0.0, — те, что слушает 4.2.0."""
    said = (line.partition("=") for path in _own_files(a) for line in dnsmasq.lines(a.site.tree, path))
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
    """Чьи ещё настройки у общей службы шлюза, — пока наши адреса у неё, без её остановки их не освободить."""
    if _holders(a)[0]:
        yield from dnsmasq.foreign(a.site.tree)
