"""hosts.py — адреса сервера: для пользователей и собственный.

`app.network.self_host` — непереключаемый IP или второе имя этого сервера: адрес для пользователей
(`server_host`) может указывать не на сам сервер, а линки своих шлюзов должны смотреть на сам сервер. Пусто — как раньше: `server_host`. Значение
читается при каждом обращении: после смены домена документ шлюза не должен нести прежний адрес до
перезапуска.

Проверки владельца ключей адреса и имени сервера (`Built.setting_checks`): значение уезжает в каждую
следующую ссылку, а сломанную ссылку человек увидит только при импорте — и без единого сообщения об
ошибке. Отказ — `invalid{why}` кодами модуля настроек.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Final

from awgbot.agent.settings.model import EMPTY, HOST, IP_TYPO, LONG
from awgbot.proto.errors import invalid

_HOST_LIKE: Final = re.compile(r"[A-Za-z0-9.-]{1,253}\Z")
_HOSTNAME: Final = re.compile(r"[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?)+")
SERVER_NAME_MAX: Final = 64


def own_host(self_host: str, server_host: str) -> str:
    """Собственный адрес, если задан и похож на адрес, иначе адрес для пользователей; пусто — не задан ни
    один."""
    own = str(self_host or "").strip()
    if own and _HOST_LIKE.match(own):
        return own
    host = str(server_host or "").strip()
    return host if _HOST_LIKE.match(host) else ""


def server_host_check(word: str) -> object:
    """IPv4 или доменное имя. «10.8.1.300» — опечатка в адресе, а не имя: цифры и точки проходят проверку
    имени, и ссылка ушла бы в никуда. IPv6 — отказ: продукт выдаёт и слушает только IPv4, и адрес IPv6 в
    ссылке дал бы конфигурацию, которая не подключится."""
    text = word
    if not text:
        raise invalid("$.value", EMPTY)
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        ip = None
    if ip is not None:
        if ip.version == 4:
            return text
        raise invalid("$.value", HOST)
    if re.fullmatch(r"[0-9.]+", text):
        raise invalid("$.value", IP_TYPO)
    if _HOSTNAME.fullmatch(text):
        return text
    raise invalid("$.value", HOST)


def server_name_check(word: str) -> object:
    text = word
    if not text:
        raise invalid("$.value", EMPTY)
    if len(text) > SERVER_NAME_MAX:
        raise invalid("$.value", LONG, str(SERVER_NAME_MAX))
    return text


__all__ = ["SERVER_NAME_MAX", "own_host", "server_host_check", "server_name_check"]
