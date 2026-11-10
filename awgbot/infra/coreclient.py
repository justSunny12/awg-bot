"""coreclient.py — прежний процесс зовёт core.

Что слой `infra` раньше делал на хосте сам, по мере переезда исполняет core;
сюда сходятся вызовы к нему. Соединений несколько — вызовы идут из потоков
домена; перезапуск core (обновление) вызов пережидает, а без core дольше
нескольких секунд — отказывает сразу (`proto/transport/patient.py`).

Где сокет, говорит то же окружение, что и самому core (`AWG_CORE_SOCK`), по
умолчанию — путь из его юнита.

Гостевой экземпляр (`config.GUEST`) к core хоста не ходит: он работает от
того же пользователя, и core принял бы его за бота хоста — команды гостя
легли бы в состояние самого хоста. Любой вызов оттуда — отказ `denied`
ещё до соединения; что гостю нужно на его стороне, он делает в своём
сетевом пространстве сам.
"""
from __future__ import annotations

import os
import threading
from typing import Any, Final, TypeVar, cast

from awgbot.common import config
from awgbot.core.dns import api as dns_api
from awgbot.core.fw import api as fw_api
from awgbot.core.iface import api as iface_api
from awgbot.core.route import api as route_api
from awgbot.core.unit import api as unit_api
from awgbot.core.link import api as link_api
from awgbot.core.job import api as job_api
from awgbot.core.host import api as host_api
from awgbot.core.lan import api as lan_api
from awgbot.core.zone import api as zone_api
from awgbot.core.update import api as update_api
from awgbot.proto.client import remote
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.base import Caller
from awgbot.proto.transport.patient import Patient
from awgbot.proto.transport.pool import Pool
from awgbot.proto.transport.sync import SyncClient

T = TypeVar("T")

SOCK_ENV: Final = "AWG_CORE_SOCK"
SOCK_DEFAULT: Final = "/run/awg-core/core.sock"
CONNECTIONS: Final = 4                   # меньше доли класса `agent` у core: место остаётся терминалу и повторам

_lock = threading.Lock()
_caller: Caller | None = None
_stubs: dict[str, Any] = {}


def caller() -> Caller:
    """Вызывающая сторона к core — одна на процесс, собирается при первом вызове."""
    global _caller
    with _lock:
        if _caller is None:
            path = os.environ.get(SOCK_ENV, SOCK_DEFAULT)
            _caller = Patient(Pool(lambda: SyncClient(path, part="agent", via="core"), CONNECTIONS, via="core"))
        return _caller


def use(other: Caller | None) -> None:
    """Подставить вызывающую сторону (тесты — core в том же процессе); `None` —
    вернуть настоящую."""
    global _caller
    with _lock:
        _caller = other
        _stubs.clear()


def _stub(module: str, api: type[T]) -> T:
    if config.GUEST:
        raise RemoteError("denied", {"why": "guest"}, via="core")
    link = caller()
    with _lock:
        if module not in _stubs:
            _stubs[module] = remote(api, module, link)
        return cast(T, _stubs[module])


def fw() -> fw_api.Api:
    """Файервол хоста: блокировки устройств."""
    return _stub("fw", fw_api.Api)


def iface() -> iface_api.Api:
    """Интерфейсы AWG: пиры, параметры, перезапуск."""
    return _stub("iface", iface_api.Api)


def route() -> route_api.Api:
    """VPN-транзит: таблица маркировки."""
    return _stub("route", route_api.Api)


def dns() -> dns_api.Api:
    """DNS пользователей на хосте: таблица перехвата и отказа DoT."""
    return _stub("dns", dns_api.Api)


def unit() -> unit_api.Api:
    """Юниты systemd из реестра core: состояние, перезапуск, строки окружения юнита обвязки шлюза."""
    return _stub("unit", unit_api.Api)


def link() -> link_api.Api:
    """Линки и обвязка их скриптами поставки: сторона шлюза."""
    return _stub("link", link_api.Api)


def zone() -> zone_api.Api:
    """Гостевая зона резерва: скрипт зоны режимами, клон параметрами, юниты гостя."""
    return _stub("zone", zone_api.Api)


def lan() -> lan_api.Api:
    """Помощники локальной сети шлюза: списки VPN-транзита, свои списки доменов, записи сервисов соседних сетей."""
    return _stub("lan", lan_api.Api)


def host() -> host_api.Api:
    """Сам хост: порт sshd — кто слушает, чей конфиг, смена порта; SMART, питание платы, модуль ядра AWG."""
    return _stub("host", host_api.Api)


def update() -> update_api.Api:
    """Установка выпуска: архив дескриптором, фиксация и откат набора, отметка жизни."""
    return _stub("update", update_api.Api)


def job() -> job_api.Api:
    """Итоги заданий core (работа дольше класса «скрипт»)."""
    return _stub("job", job_api.Api)
