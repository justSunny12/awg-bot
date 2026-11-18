"""_net.py — проба резолвера: запрос A-записи `UDP :53` из процесса агента, без внешних программ.

Такт зовёт пробу каждый свой период, и тянуть ради неё программу незачем. Ответ с нашим номером и
флагом ответа — резолвер жив (что в нём — неважно: NXDOMAIN тоже значит «жив»). Повтор — от
потерянной датаграммы и от апстрима дольше срока: к повтору его ответ уже в кэше резолвера.
"""
from __future__ import annotations

import os
import socket
import struct
from typing import Final, Protocol

from awgbot.agent.resolver.model import PROBE_S, PROBE_TRIES

NAME: Final = "example.com"
PORT: Final = 53


class Net(Protocol):
    def answers(self, addr: str) -> bool:
        """Ответил ли адрес на запрос DNS (с повторами)."""
        ...


class Udp53:
    def __init__(self, *, timeout: float = PROBE_S, tries: int = PROBE_TRIES) -> None:
        self._timeout: Final = float(timeout)
        self._tries: Final = max(1, int(tries))

    def answers(self, addr: str) -> bool:
        if not addr:
            return False
        return any(self._once(addr) for _ in range(self._tries))

    def _once(self, addr: str) -> bool:
        qid = os.urandom(2)
        header = qid + struct.pack(">HHHHH", 0x0100, 1, 0, 0, 0)
        qname = b"".join(bytes([len(p)]) + p.encode("ascii") for p in NAME.split(".")) + b"\x00"
        packet = header + qname + struct.pack(">HH", 1, 1)
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.settimeout(self._timeout)
                s.sendto(packet, (addr, PORT))
                data, _ = s.recvfrom(512)
        except (OSError, socket.timeout):
            return False
        return len(data) >= 12 and data[:2] == qid and bool(data[2] & 0x80)


__all__ = ["Net", "Udp53"]
