"""
netsock.py — сокеты, которые процессу открывает служба хоста (`net.socket`):
в пространстве зондов кворума, в гостевой зоне резерва и привязанные к
интерфейсу AWG. Сам процесс в чужое пространство не входит и сокет к
интерфейсу не привязывает: под пользователем без прав это ему недоступно.

Сокет приходит дескриптором и дальше целиком у вызывающего: режим блокировки
он ставит сам. Отказ службы хоста — `NetSockError` (это `OSError`: вызывающие
ловят его там же, где ловили отказ `socket()`/`bind()`) со словами отказа;
`code` и `why` — код и слово отказа для ветвления.
"""
from __future__ import annotations

import os
import socket
from typing import Any

from awgbot.common import config


class NetSockError(OSError):
    """Служба хоста сокет не открыла; текст — словами отказа. `os_word` — слово errno
    отказа ОС (`EADDRNOTAVAIL`), пусто — его нет."""
    code: str = ""
    why: str = ""
    os_word: str = ""


def quo_probe(addr: str) -> socket.socket:
    """UDP-сокет зонда кворума в пространстве зондов на своём адресе зонда."""
    return _open("пространство зондов", "quo_probe", addr=addr)


def quo_responder(iface: str, addr: str, port: int) -> socket.socket:
    """UDP-сокет ответчика кворума на адресе и порте, привязанный к интерфейсу AWG."""
    return _open("привязка к интерфейсу", "quo_responder", addr=addr, port=int(port), iface=iface)


def guest_channel(port: int) -> socket.socket:
    """Слушатель TCP гостевого канала в гостевой зоне на всех её адресах."""
    return _open("гостевая зона", "guest_channel", port=int(port))


def uplink_dns(iface: str) -> socket.socket:
    """UDP-сокет пробы через интерфейс AWG аплинка шлюза, без своего адреса."""
    return _open("привязка к аплинку", "uplink_dns", iface=iface)


def _open(what: str, purpose: str, **kw: Any) -> socket.socket:
    if config.GUEST:
        # гость живёт в своей зоне и свои сокеты открывает сам; к службе хоста он не ходит
        err = NetSockError(f"{what}: гостевой экземпляр сокеты у службы хоста не просит")
        err.code, err.why = "denied", "guest"
        raise err
    from awgbot.infra import coreclient, corewords
    from awgbot.proto.errors import RemoteError
    try:
        fd = coreclient.net().socket(purpose, **kw)               # type: ignore[arg-type]
    except RemoteError as e:
        err = NetSockError(corewords.refusal(what, e))
        err.code, err.why, err.os_word = e.name, str(e.data.get("why") or ""), corewords.os_word(e)
        raise err from None
    except ValueError as e:                                        # значение не по форме договора
        raise NetSockError(f"{what}: {e}") from None
    try:
        return socket.socket(fileno=fd)
    except OSError:
        os.close(fd)
        raise
