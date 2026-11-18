"""local.py — вопросы своему резолверу и обзор mDNS в локальной сети.

Оба — чтения без привилегий, но процесс на хосте запускает только служба хоста:
агент не исполняет программ. Запрос к резолверу — одной попыткой с коротким
сроком к 127.0.0.1; обзор — `avahi-browse -t`, который сам завершается, когда
сеть отвечает «пока всё». Ответы — записями: разбор вывода программ — здесь.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Final

from awgbot.common import timeouts
from awgbot.core.dns.model import ANSWER, ANSWERS, MDNS_FOUND, UPSTREAMS, MdnsFound, Upstream
from awgbot.core.os.host import Host, exit_failed
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import Addr4, Port

READ_S: Final = timeouts.LOCAL_READ - 1.0
DIG_TIME_S: Final = 3                                 # срок одной попытки у самой программы — меньше READ_S
BROWSE_S: Final = 15.0                                # обзор mDNS: класс операции «применение»
_NAME: Final = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,252}")
# строка `servers.bind`: «адрес#порт отправлено отказов» — счётчики по апстриму без запроса наружу
_SERVER: Final = re.compile(r'"([0-9a-fA-F.:#@\w-]+)\s+(\d+)\s+(\d+)"')
_ESCAPED: Final = re.compile(r"\\(\d{3})")             # avahi-browse -p экранирует «;» и пробелы десятичными \DDD
NAME_MAX: Final = 63
HOST_MAX: Final = 253


class Local:
    def __init__(self, host: Host) -> None:
        self._host: Final = host

    def query(self, name: str, qtype: str, qclass: str) -> tuple[str, ...]:
        if _NAME.fullmatch(name) is None:
            raise invalid("name", "shape")
        done = self._host.run(["dig", "+short", f"+time={DIG_TIME_S}", "+tries=1", "@127.0.0.1", name, qclass, qtype],
                              timeout=READ_S, ok=range(256))
        if done.code != 0:
            raise exit_failed("dig", done)
        lines = [ln.strip()[:ANSWER] for ln in done.out.splitlines() if ln.strip()]
        return tuple(lines[:ANSWERS])

    def upstreams(self) -> tuple[Upstream, ...]:
        """Апстримы своего резолвера и их счётчики (`servers.bind` класса CH). Строка не по
        форме — `failed{why: output}`; апстрим не IPv4 (IPv6, сокет по имени) — мимо."""
        out: list[Upstream] = []
        seen: set[tuple[str, int]] = set()
        for line in self.query("servers.bind", "TXT", "CH"):
            found = _SERVER.findall(line)
            if not found:
                raise ApiError("failed", {"why": "output", "program": "dig"})
            for server, sent, failed in found:
                addr, _, port = server.partition("#")
                try:
                    ip = str(ipaddress.IPv4Address(addr))
                    number = int(port) if port else 53
                except ValueError:
                    continue
                if not 1 <= number <= 65535 or (ip, number) in seen or len(out) >= UPSTREAMS:
                    continue
                seen.add((ip, number))
                out.append(Upstream(Addr4(ip), Port(number), int(sent), int(failed)))
        return tuple(out)

    def ready(self) -> bool:
        try:
            return self._host.run(["avahi-browse", "--version"], timeout=READ_S, ok=range(256)).code == 0
        except ApiError:
            return False

    def browse(self, service: str) -> tuple[MdnsFound, ...]:
        done = self._host.run(["avahi-browse", "-rtpk", service], timeout=BROWSE_S)
        return parse_browse(done.out, service)


def parse_browse(text: str, service: str) -> tuple[MdnsFound, ...]:
    """Разобрать вывод `avahi-browse -rtpk`: только разрешённые строки («=»), только IPv4 и
    названный тип сервиса; имя и хост — как объявлены (экранирование снято, имя длиннее
    предела — обрезано, хост длиннее — запись мимо); повторы — один раз, не больше
    `MDNS_FOUND` по порядку программы. Строки «+» (без адреса) и IPv6 — мимо."""
    out: list[MdnsFound] = []
    seen: set[MdnsFound] = set()
    for line in (text or "").splitlines():
        if not line.startswith("="):
            continue
        f = line.split(";")
        if len(f) < 9 or f[2] != "IPv4" or f[4].strip() != service:
            continue
        try:
            addr = str(ipaddress.IPv4Address(f[7].strip()))
            port = int(f[8])
        except ValueError:
            continue
        name = _unescape(f[3])[:NAME_MAX]
        host = _unescape(f[6])
        if not 1 <= port <= 65535 or not name or not host or len(host) > HOST_MAX:
            continue
        found = MdnsFound(name, host, Addr4(addr), Port(port))
        if found in seen:
            continue
        seen.add(found)
        out.append(found)
        if len(out) >= MDNS_FOUND:
            break
    return tuple(out)


def _unescape(s: str) -> str:
    return _ESCAPED.sub(lambda m: chr(int(m.group(1))), s)
