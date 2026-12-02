"""Сеть закрыта: соединение по IPv4/IPv6 куда-либо, кроме петли, и разрешение имени — немедленный отказ и строка
в журнале попыток (`attempts`).

Тест, дошедший до соединения наружу, на машине без сети ждёт таймаута, а с сетью — зависит от чужой стороны;
поэтому отказ мгновенный, а журнал попыток нужен, чтобы провалить тест, даже если код поймал отказ и пошёл дальше.
Unix-сокеты и петля открыты (служба хоста и сокет агента в тестах — локальные).

Подмена — на процесс: процесс тестов ставит её из `tests5/conftest.py`, процесс роли стенда экранов — при входе
(`bot/screens/kit/proc_child.py`); у каждого свой журнал попыток.
"""
from __future__ import annotations

import ipaddress
import socket
from typing import Any

# Один объект на процесс: его читают и чистят фикстуры по имени модуля, перепривязывать нельзя.
attempts: list[str] = []
_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex
_real_getaddrinfo = socket.getaddrinfo


def _loopback(host: object) -> bool:
    if not isinstance(host, str):
        return False
    if host == "localhost":
        return True
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    return addr.is_loopback or addr.is_unspecified


def _guard(sock: socket.socket, address: Any) -> None:
    if sock.family not in (socket.AF_INET, socket.AF_INET6):
        return
    host = address[0] if isinstance(address, tuple) and address else address
    if not _loopback(host):
        attempts.append(f"соединение → {address!r}")
        raise OSError(f"сеть в тестах закрыта: {address!r}")


def _connect(self: socket.socket, address: Any) -> None:
    _guard(self, address)
    _real_connect(self, address)


def _connect_ex(self: socket.socket, address: Any) -> int:
    _guard(self, address)
    return _real_connect_ex(self, address)


def _getaddrinfo(host: Any, *args: Any, **kw: Any) -> Any:
    if host is not None and not _loopback(host):
        try:
            ipaddress.ip_address(str(host))
        except ValueError:
            attempts.append(f"имя → {host!r}")
            raise socket.gaierror(socket.EAI_NONAME, f"сеть в тестах закрыта: {host!r}") from None
    return _real_getaddrinfo(host, *args, **kw)


def install() -> None:
    """Закрыть сеть процессу. Повторный вызов ничего не меняет: подмена одна, журнал тот же."""
    setattr(socket.socket, "connect", _connect)
    setattr(socket.socket, "connect_ex", _connect_ex)
    setattr(socket, "getaddrinfo", _getaddrinfo)


def take() -> list[str]:
    """Попытки с прошлого `take` — и журнал пуст."""
    tried = list(attempts)
    attempts.clear()
    return tried


__all__ = ["attempts", "install", "take"]
