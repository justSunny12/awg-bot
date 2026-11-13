"""server.py — сборка исполнителя core: классы клиентов, привет, модули.

Классы клиентов core:
- `agent` — агент хоста: весь словарь команд, кроме аварийного;
- `guest` — гостевой агент: только то, что реестр владения открыл гостю;
- `open` — процесс открытия резерва: команды зоны (у `zone.guest_put` — только
  отметка `tg_take`: права на значение аргумента — `CLASS_ARGS`);
- `cli` — root в терминале: аварийные команды.
Акторов core не принимает: кто из людей стоит за командой, знает агент.

Пока прежний процесс работает от root (до разделения пользователей частей),
root на сокете core — это агент: отличить его от терминала нечем, и границы
привилегий между ними ещё нет. С отдельным пользователем агента класс `agent`
получает его uid, а root остаётся классом `cli`.
"""
from __future__ import annotations

import os  # noqa: F401 — /proc процесса тесты подменяют через этот модуль (`server.os.path`, `server.open`)
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Final, Mapping

from awgbot.core import callers
from awgbot.core.desired import Desired
from awgbot.core.dns import api as dns_api
from awgbot.core.dns.ops import Dns
from awgbot.core.dns.records import Records
from awgbot.core.dns.setup import Setup as DnsSetup
from awgbot.core.files import api as files_api
from awgbot.core.files.ops import SIDE_DIR, Files
from awgbot.core.fw import api as fw_api
from awgbot.core.fw.host import guard as fw_guard
from awgbot.core.fw.ops import Fw
from awgbot.core.iface import api as iface_api
from awgbot.core.iface.ops import AWG_DIR, Iface
from awgbot.core.os.host import Host
from awgbot.core.route import api as route_api
from awgbot.core.route import lists
from awgbot.core.route.ops import Route
from awgbot.core.route.provision import Provision
from awgbot.core.unit import api as unit_api
from awgbot.core.unit.ops import Units
from awgbot.core.link import api as link_api
from awgbot.core.link.gw import GwLink
from awgbot.core.link.pair import Pair
from awgbot.core.link.slot import Slot
from awgbot.core.os import applylock
from awgbot.core.os.applylock import ApplyLock
from awgbot.core.link.ops import Link
from awgbot.core.job import api as job_api
from awgbot.core.job.ops import JobReads
from awgbot.core.os.jobs import Jobs
from awgbot.core.host import api as host_api
from awgbot.core.host.ops import HostOps
from awgbot.core.lan import api as lan_api
from awgbot.core.lan.ops import Lan
from awgbot.core.zone import api as zone_api
from awgbot.core.zone.opener import OPEN_DIR
from awgbot.core.zone.ops import QUO_NS, ZONE, Zone
from awgbot.core.net import api as net_api
from awgbot.core.net.ops import Net
from awgbot.core.os.programs import AWG_BOT
from awgbot.core.update import api as update_api
from awgbot.core.update.ops import Update
from awgbot.proto.dispatch import Dispatcher, Op, Session
from awgbot.proto.errors import ApiError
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
    settle: Callable[[], None] = lambda: None  # сразу после открытия сокета: уборка прежнего и долгие генераторы


def build(host: Host, desired: Desired, *, awg_dir: str = AWG_DIR, state: Path | None = None,
          scripts: str | None = None, dnsmasq_conf: str = lists.CONF, dnsmasq_unit: str = lists.UNIT,
          fw_rules: str = fw_guard.RULES_FILE, fw_conf: str = fw_guard.MAIN_CONF,
          gw_lock: str = applylock.PATH, links_dir: str | None = None,
          awg_bot: str = AWG_BOT, update_keys: Path | None = None, open_dir: str = OPEN_DIR,
          side_dir: str = SIDE_DIR) -> Core:
    """Core над хостом и хранилищем принятого состояния: все перенесённые модули.
    `awg_dir` — каталог конфигов интерфейсов AWG; `state` — каталог состояния
    core (по умолчанию — рядом с каталогом образов); `scripts` — каталог
    скриптов поставки (генераторы обвязки; нет — команды, которым они нужны,
    отказывают `unavailable`); `dnsmasq_conf` и `dnsmasq_unit` — файл списков
    доменов в конфиге резолвера пользователей и его служба; `fw_rules` и `fw_conf` —
    файл загрузки таблицы файервола хоста и общий конфиг nftables, куда он
    подключается; `gw_lock` — файл замка обвязки шлюза (тот же flock, что берёт
    её скрипт); `links_dir` — каталог сторон постоянных линков шлюзов у зоны резерва;
    `awg_bot` — установщик поставки (помощник хоста), `update_keys` — каталог ключей
    подписи выпусков (не назван — ключи установленной поставки); `open_dir` — каталог
    core в памяти для входа процесса открытия резерва (рядом с сокетом); `side_dir` —
    каталог выданных шлюзовых сторон линков."""
    out = Dispatcher(classes=CLASSES, primary=PRIMARY, greeter=Greeter("core", parts=PARTS), actor_rules=None,
                     authorize_args=by_args)
    fw = Fw(host, desired, state, rules_file=fw_rules, main_conf=fw_conf)
    names = lists.Lists(host, desired, conf=dnsmasq_conf, unit=dnsmasq_unit)
    jobs = Jobs()
    route = Route(host, desired, state if state is not None else desired.root.parent, lists=names,
                  provision=Provision(host, jobs, scripts))   # развёртывание обвязки — заданием
    dns = Dns(host, scripts, Records(host, desired), DnsSetup(host, jobs, scripts))
    out.add("iface", iface_api.Api, Iface(host, awg_dir, jobs=jobs, scripts=scripts))
    # файлы с ключами целиком (шлюзовая сторона линка, выгрузки копии, пакета и канала пары) — только агенту
    out.add("files", files_api.Api, Files(host, awg_dir, side_dir))
    out.add("fw", fw_api.Api, fw)
    out.add("route", route_api.Api, route)
    out.add("dns", dns_api.Api, dns)
    lock = ApplyLock(gw_lock)                                 # замок обвязки шлюза: правка юнита и транзакция аплинка
    # файл и юнит адаптера части бота (`unit.adapter_*`) — только агенту хоста: токен приходит от него
    # дескриптором; гость, процесс открытия резерва и терминал этих операций не видят
    units = Units(host, lock=lock)
    out.add("unit", unit_api.Api, units)
    gw_link = GwLink(host, units, lock, scripts=scripts, jobs=jobs,
                     state=state if state is not None else desired.root.parent)
    gw_link.sweep()                                           # временные конфиги прежнего процесса — прочь
    # линки стороны сервера (слот до шлюза, пара резерва): скрипты поставки с каталогом конфигов core
    out.add("link", link_api.Api, Link(gw_link, Slot(host, scripts=scripts, conf_dir=awg_dir),
                                       Pair(host, scripts=scripts, conf_dir=awg_dir)))
    agent_open = frozenset({"agent", "open"})
    out.add("job", job_api.Api, JobReads(jobs), clients={"job.wait": agent_open})
    # процесс открытия резерва (класс `open`): только то, что нужно, чтобы поднять зону (гостя запускает сам
    # `--take`), сертификат вебхука гостя и отметка «ставь вебхук» гостю после записи DNS (`guest_put`:
    # после `--take` каталоги — гостя, и root кладёт туда только закладкой службы хоста); запускает, читает
    # и останавливает сам процесс — только агент
    zone = Zone(host, jobs, scripts=scripts, links_dir=links_dir, awg_bot=awg_bot, open_dir=open_dir,
                state=state if state is not None else desired.root.parent)
    zone.sweep()
    out.add("zone", zone_api.Api, zone, clients={"zone.store_mount": agent_open, "zone.take": agent_open,
                                                 "zone.webhook_cert": agent_open, "zone.guest_put": agent_open})
    out.add("lan", lan_api.Api, Lan(host, jobs))              # помощники локальной сети шлюза: списки, свои домены, записи соседей
    out.add("host", host_api.Api, HostOps(host, jobs, scripts=scripts))   # сам хост: порт sshd, факты, уборка сборок модуля ядра
    # сокеты в пространствах зондов и зоны (те же имена, что у скриптов модуля zone) и привязанные к интерфейсу
    # AWG: только агенту хоста — гость в своей зоне открывает их сам, открытию резерва и терминалу они не нужны
    out.add("net", net_api.Api, Net(host, quo_ns=QUO_NS, zone_ns=ZONE))
    # установка выпуска и её служебные команды: только агенту хоста (гость и открытие резерва не обновляют)
    out.add("update", update_api.Api, Update(host, awg_bot=awg_bot) if update_keys is None
            else Update(host, awg_bot=awg_bot, keys_dir=update_keys))
    return Core(out, _each(fw.restore, route.restore), _each(fw.check, route.check, names.check, dns.check),
                _each(route.stop, fw.stop), _each(fw.settle, dns.settle))


# Аргументы, открытые классу уже внутри открытой ему операции: процесс открытия кладёт гостю только
# отметку «ставь вебхук» (`tg_take`, после факта записи DNS); снимок реплики и пул Telegram — только агенту
CLASS_ARGS: Final = {("open", "zone.guest_put"): ("name", frozenset({"tg_take"}))}


def by_args(session: Session, actor: str | None, op: Op, args: Mapping[str, Any]) -> None:
    """Права класса на значение аргумента (`CLASS_ARGS`); иное — `denied{why: class}`
    до исполнения (дескриптор закрывает диспетчер)."""
    rule = CLASS_ARGS.get((session.client, op.name))
    if rule is not None and args.get(rule[0]) not in rule[1]:
        raise ApiError("denied", {"why": "class"})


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


# Юниты, чьим процессам класс задаёт юнит (чужие — гостевой экземпляр и его резолвер;
# процесс открытия резерва — класс `open`), и чтение юнита процесса — в `callers`: по тем
# же именам клиент core выбирает часть привета, и правило у обеих сторон одно.
FOREIGN_UNITS: Final = callers.FOREIGN_UNITS
OPEN_UNITS: Final = callers.OPEN_UNITS


def unit_of(pid: int) -> str | None:
    """Юнит systemd процесса — по его контрольной группе (`callers.unit_of`).
    `None` — узнать негде (нет /proc: не Linux); пустая строка — процесс есть, а
    юнита не видно. Файл читает `open` этого модуля."""
    return callers.unit_of(pid, opener=open)


def classify(agent_uid: int = 0, *,
             unit: Callable[[int], str | None] = unit_of) -> Callable[[Cred], str | None]:
    """Класс клиента по тому, кого назвало ядро. `agent_uid` — пользователь
    агента; пока это root, терминал от агента не отличается и класса `cli` нет.
    Процессу из чужого юнита (`FOREIGN_UNITS`) класс не выдаётся вовсе; процесс
    открытия резерва (`OPEN_UNITS`) — класс `open` при любом uid."""
    def of(cred: Cred) -> str | None:
        if cred.pid:
            by_unit = callers.unit_class(unit(cred.pid))
            if by_unit == callers.FOREIGN:
                return None
            if by_unit:
                return by_unit
        if cred.uid == agent_uid:
            return "agent"
        if cred.uid == 0:
            return "cli"
        return None
    return of
