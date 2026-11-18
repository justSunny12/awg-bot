"""_net.py — сеть модуля routing из процесса агента: загрузка общих списков и фидов локальной сети, запрос к
своему резолверу пользователей для досева.

Загрузка — только IPv4 (`common/net4`: соединение 5 с с повтором, запрос — не дольше `LISTS_FETCH_S`). Ответ —
(тело, текст ошибки, код ответа), а не исключение: «не достучались», «файла нет по адресу» и «ответили
пустым» лечатся в разных местах, и различить их можно только здесь (код 0 — HTTP-ответа не было вовсе: DNS,
TLS, срок). Досев — A-запрос `UDP :53` к своему резолверу: адреса ответа в набор кладёт сам резолвер своей
директивой, она действует на любой ответ, и спросивший агент для неё ничем не отличается от устройства.
"""
from __future__ import annotations

import logging
import os
import socket
import struct
import urllib.error
import urllib.request
from typing import Final, Protocol

from awgbot.agent.routing.model import LISTS_FETCH_S
from awgbot.common import net4

log = logging.getLogger("awgbot.agent.routing")

ERR_MAX: Final = 200                     # знаков текста ошибки загрузки
BODY_MAX: Final = 32 * 1024 * 1024       # байт тела источника
DNS_PORT: Final = 53


class Net(Protocol):
    def fetch(self, url: str) -> tuple[str | None, str, int]:
        """Текст по адресу: (тело или `None`, текст ошибки, код ответа; 0 — ответа не было)."""
        ...

    def ask(self, server: str, domain: str, timeout: float) -> bool:
        """A-запрос к резолверу; `True` — в ответе есть адреса."""
        ...


class Web:
    def fetch(self, url: str) -> tuple[str | None, str, int]:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "awg-bot"})
            with net4.urlopen(req, timeout=float(LISTS_FETCH_S)) as resp:
                return resp.read(BODY_MAX).decode("utf-8", errors="replace"), "", 200
        except urllib.error.HTTPError as e:
            log.warning("routing: не скачался %s (%s)", url, e)
            return None, (str(e) or e.__class__.__name__)[:ERR_MAX], int(e.code)
        except (OSError, ValueError) as e:
            log.warning("routing: не скачался %s (%s)", url, e)
            return None, (str(e) or e.__class__.__name__)[:ERR_MAX], 0

    def ask(self, server: str, domain: str, timeout: float) -> bool:
        qid = os.urandom(2)
        try:
            qname = b"".join(bytes([len(p)]) + p.encode("ascii") for p in domain.split(".") if p) + b"\x00"
        except UnicodeEncodeError:
            return False
        packet = qid + struct.pack(">HHHHH", 0x0100, 1, 0, 0, 0) + qname + struct.pack(">HH", 1, 1)
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.settimeout(max(0.1, float(timeout)))
                s.sendto(packet, (server, DNS_PORT))
                data, _ = s.recvfrom(4096)
        except (OSError, socket.timeout):
            return False
        return _has_a(data, qid)


def _has_a(data: bytes, qid: bytes) -> bool:
    """В ответе с нашим номером есть запись A."""
    if len(data) < 12 or data[:2] != qid or not data[2] & 0x80 or data[3] & 0x0F:
        return False
    qd, an = struct.unpack(">HH", data[4:8])
    pos = 12
    try:
        for _ in range(qd):
            pos = _skip_name(data, pos) + 4
        for _ in range(an):
            pos = _skip_name(data, pos)
            rtype, _cls, _ttl, rdlen = struct.unpack(">HHIH", data[pos:pos + 10])
            if rtype == 1:
                return True
            pos += 10 + rdlen
    except (struct.error, IndexError):
        return False
    return False


def _skip_name(data: bytes, pos: int) -> int:
    while True:
        n = data[pos]
        if n == 0:
            return pos + 1
        if n & 0xC0 == 0xC0:
            return pos + 2
        pos += 1 + n


__all__ = ["Net", "Web"]
