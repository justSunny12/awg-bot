"""server.py — сборка исполнителя core: классы клиентов, привет, модули.

Классы клиентов core:
- `agent` — агент хоста: весь словарь команд, кроме аварийного;
- `guest` — гостевой агент: только то, что реестр владения открыл гостю;
- `open` — процесс открытия резерва: команды зоны;
- `cli` — root в терминале: аварийные команды.
Акторов core не принимает: кто из людей стоит за командой, знает агент.

Пока прежний процесс работает от root (до разделения пользователей частей),
root на сокете core — это агент: отличить его от терминала нечем, и границы
привилегий между ними ещё нет. С отдельным пользователем агента класс `agent`
получает его uid, а root остаётся классом `cli`.
"""
from __future__ import annotations

from typing import Callable, Final

from awgbot.core.iface import api as iface_api
from awgbot.core.iface.ops import Iface
from awgbot.core.os.host import Host
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.hello import Greeter
from awgbot.proto.transport.fds import Cred

CLASSES: Final = frozenset({"agent", "guest", "open", "cli"})
PRIMARY: Final = frozenset({"agent"})
PARTS: Final = {"agent": frozenset({"agent"}), "guest": frozenset({"guest"}),
                "open": frozenset({"open"}), "cli": frozenset({"cli"})}
SHARES: Final = {"agent": 8, "guest": 2, "open": 1, "cli": 1}     # потоков исполнителя на класс


def dispatcher(host: Host) -> Dispatcher:
    """Исполнитель core над хостом: все перенесённые модули."""
    out = Dispatcher(classes=CLASSES, primary=PRIMARY, greeter=Greeter("core", parts=PARTS), actor_rules=None)
    out.add("iface", iface_api.Api, Iface(host))
    return out


def classify(agent_uid: int = 0) -> Callable[[Cred], str | None]:
    """Класс клиента по тому, кого назвало ядро. `agent_uid` — пользователь
    агента; пока это root, терминал от агента не отличается и класса `cli` нет."""
    def of(cred: Cred) -> str | None:
        if cred.uid == agent_uid:
            return "agent"
        if cred.uid == 0:
            return "cli"
        return None
    return of
