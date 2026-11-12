"""live.py — сопряжение шлюза: то, что живёт только в памяти процесса, и общие числа.

Эфемерные ключи, код и ключ сопряжения в базу не пишутся — только здесь, в
памяти процесса: перезапуск сервера рвёт сессию, шлюз переподключается, новая
сессия даёт новый код (сообщение говорит об этом). Замок — один на модуль и
прежние места: запись сопряжения и память процесса меняются под ним вместе.
"""
from __future__ import annotations

import logging
import secrets
import threading
import types
from typing import Any, Final

from awgbot.agent.kernel.transit import ServiceError, ServiceErrorHtml

log = logging.getLogger("awgbot.services")             # журнал прежнего пакета сопряжения — тот же

JOIN_TTL: Final = 3600           # команда — чтобы выполнить её сейчас, а не хранить
MAX_SESSIONS: Final = 10          # сессий по токену
MAX_ATTEMPTS: Final = 3           # неверных кодов на токен

# состояния записи: код ещё не введён; сопряжение идёт (код верный, смена ключей
# не зафиксирована); запись живая — слот занят (возврат ещё не сделан); до
# кода или в возврате — строки слота нет и команду можно отменить
OPEN: Final = frozenset({"waiting", "connected"})
PAIRING: Final = OPEN | {"accepted"}
LIVE: Final = PAIRING | {"closing"}
OPEN_OR_CLOSING: Final = OPEN | {"closing"}
GW_NEW_NAME: Final = "Шлюз"       # устройство, которое заводит код: «Шлюз» / «Шлюз N»

# {слот: {"sid": id сессии, "code", "kp": ключ сопряжения, "eph": открытый ключ сервера}}
_LIVE: dict[int, dict[str, Any]] = {}
_LOCK: Final = threading.RLock()


def slot_ns(slot: int | str, link_if: str, port: int | str, cidr: str) -> Any:
    """Слот без строки в `gateways` — для окружения скрипта линка и токена."""
    return types.SimpleNamespace(id=int(slot), link_if=link_if, link_port=int(port), link_cidr=cidr)


def slot_of(st: dict[str, Any]) -> Any:
    """То же по записи сопряжения."""
    return slot_ns(st["slot"], st["link_if"], st["port"], st["cidr"])


def new_device_name(slot: int) -> str:
    """Имя устройства, которое заводит верный код нового слота."""
    return GW_NEW_NAME if int(slot) == 1 else f"{GW_NEW_NAME} {int(slot)}"


def new_id() -> str:
    """id сопряжения: 8 случайных байт, hex."""
    return secrets.token_hex(8)


def refuse(text: str, why: str, *, html: bool = False, **data: object) -> ServiceError:
    """Отказ словами для прежних мест и причиной договора (`why`, `data`) для операций
    модуля: класс — тот же, что бросало прежнее тело."""
    e = ServiceErrorHtml(text) if html else ServiceError(text)
    setattr(e, "why", why)
    setattr(e, "data", dict(data))
    return e


def live(slot: int) -> dict[str, Any]:
    with _LOCK:
        return dict(_LIVE.get(int(slot)) or {})


def live_set(slot: int, data: dict[str, Any] | None) -> None:
    with _LOCK:
        if data:
            _LIVE[int(slot)] = dict(data)
        else:
            _LIVE.pop(int(slot), None)
