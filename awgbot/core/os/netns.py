"""netns.py — привязка сокета к интерфейсу.

Приём требует прав (`SO_BINDTODEVICE` до Linux 5.7 — CAP_NET_RAW), поэтому живёт у службы
хоста: процесс агента получает готовый сокет дескриптором (операция `net.socket`) и сам к
интерфейсу его не привязывает.

Тесты подменяют `bind_device` на этом модуле — исполнитель зовёт его через имя модуля в
момент вызова.
"""
from __future__ import annotations

import socket
from typing import Final

SO_BINDTODEVICE: Final = int(getattr(socket, "SO_BINDTODEVICE", 25))   # в модуле socket macOS его нет


def bind_device(sock: socket.socket, iface: str) -> None:
    """Привязать сокет к интерфейсу: принимает и шлёт только через него. Отказ —
    `OSError` как есть (вызывающий называет его причиной, а не глотает)."""
    sock.setsockopt(socket.SOL_SOCKET, SO_BINDTODEVICE, iface.encode() + b"\x00")
