"""Общая обстановка тестов `tests5/`: ключ подписи выпусков недоступен, сеть закрыта.

Сеть. Тест, дошедший до соединения наружу, на машине без сети ждёт таймаута, а с сетью — зависит от
чужой стороны; поэтому соединение по IPv4/IPv6 куда-либо, кроме петли, — немедленный `OSError` и
провал теста. Unix-сокеты и петля открыты (служба хоста и сокет агента в тестах — локальные).
"""
from __future__ import annotations

import ipaddress
import os
import socket

import pytest

os.environ["AWG_RELEASE_NO_KEYCHAIN"] = "1"
os.environ.setdefault("AWG_BUILD_UNSIGNED", "1")

_attempts: list[str] = []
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


def _guard(sock: socket.socket, address: object) -> None:
    if sock.family not in (socket.AF_INET, socket.AF_INET6):
        return
    host = address[0] if isinstance(address, tuple) and address else address
    if not _loopback(host):
        _attempts.append(f"соединение → {address!r}")
        raise OSError(f"сеть в тестах закрыта: {address!r}")


def _connect(self: socket.socket, address: object) -> None:
    _guard(self, address)
    _real_connect(self, address)


def _connect_ex(self: socket.socket, address: object) -> int:
    _guard(self, address)
    return _real_connect_ex(self, address)


def _getaddrinfo(host: object, *args: object, **kw: object) -> object:
    if host is not None and not _loopback(host):
        try:
            ipaddress.ip_address(str(host))
        except ValueError:
            _attempts.append(f"имя → {host!r}")
            raise socket.gaierror(socket.EAI_NONAME, f"сеть в тестах закрыта: {host!r}") from None
    return _real_getaddrinfo(host, *args, **kw)       # type: ignore[arg-type]


socket.socket.connect = _connect                       # type: ignore[method-assign]
socket.socket.connect_ex = _connect_ex                 # type: ignore[method-assign]
socket.getaddrinfo = _getaddrinfo                      # type: ignore[assignment]


@pytest.fixture(autouse=True)
def _network_closed():
    """Попытка выйти в сеть — провал теста, даже если код поймал отказ и пошёл дальше."""
    _attempts.clear()
    yield
    tried = list(_attempts)
    _attempts.clear()
    assert not tried, "тест пытался выйти в сеть: " + "; ".join(tried)
