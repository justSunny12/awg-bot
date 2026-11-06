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

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Final

from awgbot.core.desired import Desired
from awgbot.core.dns import api as dns_api
from awgbot.core.dns.ops import Dns
from awgbot.core.fw import api as fw_api
from awgbot.core.fw.ops import Fw
from awgbot.core.iface import api as iface_api
from awgbot.core.iface.ops import AWG_DIR, Iface
from awgbot.core.os.host import Host
from awgbot.core.route import api as route_api
from awgbot.core.route.ops import Route
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.hello import Greeter
from awgbot.proto.transport.fds import Cred

CLASSES: Final = frozenset({"agent", "guest", "open", "cli"})
PRIMARY: Final = frozenset({"agent"})
PARTS: Final = {"agent": frozenset({"agent"}), "guest": frozenset({"guest"}),
                "open": frozenset({"open"}), "cli": frozenset({"cli"})}
SHARES: Final = {"agent": 8, "guest": 2, "open": 1, "cli": 1}     # потоков исполнителя на класс


@dataclass(frozen=True)
class Core:
    """Собранный core: исполнитель команд и то, что core делает сам."""
    dispatcher: Dispatcher
    restore: Callable[[], None]          # старт: ограждающие ресурсы — из принятого состояния, до первой команды
    check: Callable[[], None]            # такт: хост разошёлся с принятым — вернуть
    stop: Callable[[], None] = lambda: None   # остановка: что модули сохраняют напоследок


def build(host: Host, desired: Desired, *, awg_dir: str = AWG_DIR, state: Path | None = None,
          scripts: str | None = None) -> Core:
    """Core над хостом и хранилищем принятого состояния: все перенесённые модули.
    `awg_dir` — каталог конфигов интерфейсов AWG; `state` — каталог состояния
    core (по умолчанию — рядом с каталогом образов); `scripts` — каталог
    скриптов поставки (генераторы обвязки; нет — команды, которым они нужны,
    отказывают `unavailable`)."""
    out = Dispatcher(classes=CLASSES, primary=PRIMARY, greeter=Greeter("core", parts=PARTS), actor_rules=None)
    fw = Fw(host, desired)
    route = Route(host, desired, state if state is not None else desired.root.parent)
    dns = Dns(host, scripts)
    out.add("iface", iface_api.Api, Iface(host, awg_dir))
    out.add("fw", fw_api.Api, fw)
    out.add("route", route_api.Api, route)
    out.add("dns", dns_api.Api, dns)
    return Core(out, _each(fw.restore, route.restore, dns.restore), _each(fw.check, route.check, dns.check),
                route.stop)


def _each(*steps: Callable[[], None]) -> Callable[[], None]:
    """Все шаги по очереди: отказ одного модуля не отменяет остальные; первый
    отказ поднимается, когда отработали все."""
    def run() -> None:
        first: Exception | None = None
        for step in steps:
            try:
                step()
            except Exception as e:               # noqa: BLE001 — следующий модуль обязан получить свой ход
                if first is None:
                    first = e
        if first is not None:
            raise first
    return run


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
