"""dispatch.py — диспетчер операций службы хоста: классы клиентов, правила доступа, шаги жизни.

Классы клиентов службы хоста (класс считает она сама — по тому, кого назвало ядро на том
конце сокета, `SO_PEERCRED`, а не по словам клиента):
- `agent` — процесс агента (его пользователь, `AWG_CORE_AGENT_UID`): все операции, кроме
  закрытых ему реестром;
- `open` — процесс открытия резерва (юнит `awg-bot-rsvopen*` при любом uid; юнит проверяется
  раньше uid): только операции подъёма зоны, у `zone.guest_put` — только отметка `tg_take`
  (права класса на значение аргумента — `CLASS_ARGS`);
- `cli` — root из терминала и скрипты установщика вне юнитов частей: чтения состояния хоста
  (аварийный путь при остановленном агенте, занятость установки, готовность таблиц), снятие
  резервной зоны и её прямое открытие. Всё, что меняет хост, терминал зовёт у агента.
Гостевой экземпляр и часть бота класса не получают вовсе: их процессам на сокете службы хоста
делать нечего (каталог сокета им закрыт и юнитом — здесь второй рубеж).

Какому классу открыта операция — запись `[op."модуль.метод"] clients` реестра владения
(`proto/owners.toml`); без записи — только классу `agent`. Закрытая классу операция —
`denied{why: class}` до разбора аргументов (а не «такой операции нет»: перечень операций
договора открыт, отказ называет причину). Акторов служба хоста не принимает (`denied{why:
actor}`): кто из людей стоит за командой, знает агент. Привет — только своей частью класса
(`denied{why: part}`).

Модули приходят собранными (`os/base.py::Built`): договор, исполнитель и шаги жизни
процесса; тела модулей и их конструкторы диспетчеру не нужны.
"""
from __future__ import annotations

import io
import os
from dataclasses import dataclass
from typing import Any, Callable, Final, Mapping, Sequence

from awgbot.common import callers
from awgbot.core.os.base import Built, Step
from awgbot.core.os.fileops import under
from awgbot.proto import owners
from awgbot.proto.dispatch import Dispatcher, Op, Session
from awgbot.proto.errors import ApiError
from awgbot.proto.hello import Greeter
from awgbot.proto.ops import ops_of
from awgbot.proto.transport.fds import Cred

CLASSES: Final = frozenset({"agent", "open", "cli"})
PRIMARY: Final = frozenset({"agent"})                 # кому операция открыта без записи в реестре
PARTS: Final = {"agent": frozenset({"agent"}), "open": frozenset({"open"}), "cli": frozenset({"cli"})}
SHARES: Final = {"agent": 8, "open": 1, "cli": 1}     # потоков исполнителя на класс

# Аргументы, открытые классу уже внутри открытой ему операции: процесс открытия кладёт гостю только
# отметку «ставь вебхук» (`tg_take`, после факта записи DNS); снимок реплики и пул Telegram — только агенту
CLASS_ARGS: Final = {("open", "zone.guest_put"): ("name", frozenset({"tg_take"}))}


@dataclass(frozen=True)
class Core:
    """Собранная служба хоста: исполнитель операций и то, что она делает сама."""
    dispatcher: Dispatcher
    restore: Step                        # старт: ограждающие ресурсы — из принятого состояния, до первой команды
    check: Step                          # такт: хост разошёлся с принятым — вернуть
    stop: Step                           # остановка: что модули сохраняют напоследок
    settle: Step                         # сразу после открытия сокета: уборка прежнего и долгие шаги


def assemble(built: Sequence[Built], *, registry: owners.Registry | None = None) -> Core:
    """Диспетчер над собранными модулями: операции `модуль.метод`, классы по реестру владения,
    шаги жизни — в порядке модулей (остановка — в обратном). Запись реестра об операции
    модуля службы хоста, которой нет в его договоре, или о классе, которого у службы хоста
    нет, — ошибка сборки: опечатка в реестре иначе молча закрыла бы операцию."""
    reg = registry if registry is not None else owners.load()
    granted: dict[str, frozenset[str]] = {}
    out = Dispatcher(classes=CLASSES, primary=PRIMARY, greeter=Greeter("core", parts=PARTS), actor_rules=None,
                     authorize=by_class(granted), authorize_args=by_args)
    present: dict[str, frozenset[str]] = {}
    for one in built:
        if one.module in present:
            raise ValueError(f"модуль {one.module} собран дважды")
        present[one.module] = frozenset(ops_of(one.api, one.module))
        clients = reg.op_clients(one.module)
        names = [f"{one.module}.{name}" for name in present[one.module]]
        granted.update({op: clients.get(op, PRIMARY) for op in names})
        # операцию видит каждый класс службы хоста, а пускает её класс `by_class`: закрытая
        # классу операция — отказ `denied{why: class}`, а не «такой операции нет»
        out.add(one.module, one.api, one.impl, clients={op: CLASSES for op in names})
    _check_registry(reg, present)
    return Core(out, _each(*(b.restore for b in built)), _each(*(b.check for b in built)),
                _each(*(b.stop for b in reversed(built))), _each(*(b.settle for b in built)))


def _check_registry(reg: owners.Registry, present: Mapping[str, frozenset[str]]) -> None:
    for rec in reg.of_kind("op"):
        if rec.part != "core":
            continue
        module, _, method = rec.name.rpartition(".")
        if module in present and method not in present[module]:
            raise ValueError(f"реестр владения: операции {rec.name} нет в договоре модуля {module}")
        extra = rec.clients - CLASSES
        if extra:
            raise ValueError(f"реестр владения: у {rec.name} класс {sorted(extra)[0]!r}, которого у службы хоста нет")


def by_class(granted: Mapping[str, frozenset[str]]) -> Callable[[Session, str | None, Op], None]:
    """Класс клиента на операцию (`granted`: операция → классы по реестру) — до разбора
    аргументов: тот, кому операция закрыта, не узнаёт, годятся ли его аргументы. Закрыта —
    `denied{why: class}`; дескрипторы закрывает диспетчер, исполнитель не зовётся."""
    def check(session: Session, actor: str | None, op: Op) -> None:
        if session.client not in granted.get(op.name, PRIMARY):
            session.note("class")
            raise ApiError("denied", {"why": "class"})
    return check


def by_args(session: Session, actor: str | None, op: Op, args: Mapping[str, Any]) -> None:
    """Права класса на значение аргумента (`CLASS_ARGS`); иное — `denied{why: class}`
    до исполнения (дескриптор закрывает диспетчер)."""
    rule = CLASS_ARGS.get((session.client, op.name))
    if rule is not None and args.get(rule[0]) not in rule[1]:
        raise ApiError("denied", {"why": "class"})


UNREAD: Final = "?"                     # процесс назван, а его контрольная группа не прочитана


def unit_of(pid: int, *, root: str = "/") -> str | None:
    """Юнит systemd процесса — по его контрольной группе (`callers.unit_of`) в `/proc` под
    корнем хоста `root`. `None` — узнать негде (под корнем нет `/proc/self`: не Linux);
    `UNREAD` — группа не прочитана (процесс уже ушёл, отказ чтения); пустая строка — группа
    прочитана, а юнита в ней не видно."""
    try:
        with open(under(root, f"/proc/{pid}/cgroup"), encoding="ascii", errors="replace") as src:
            text = src.read()
    except FileNotFoundError:
        return None if not os.path.isdir(under(root, "/proc/self")) else UNREAD
    except OSError:
        return UNREAD
    return callers.unit_of(pid, opener=lambda _path, **_kw: io.StringIO(text))


def classify(agent_uid: int | None, *,
             unit: Callable[[int], str | None] = unit_of) -> Callable[[Cred], str | None]:
    """Класс клиента по тому, кого назвало ядро. Юнит решает раньше uid: процессу из чужого
    юнита (гостевой экземпляр) класс не выдаётся вовсе, процесс открытия резерва — `open`
    при любом uid, юнит, который называет класс другой части (бот), — тоже без класса.
    Дальше по uid: пользователь агента — `agent`, root — `cli`, прочие — без класса.
    Процесс назван, а его юнит не узнать (`UNREAD`: ушёл до проверки) — без класса.
    `agent_uid` — `None`: пользователя агента на хосте нет, класса `agent` нет."""
    if agent_uid == 0:
        raise ValueError("пользователь агента не root: root на сокете службы хоста — терминал")

    def of(cred: Cred) -> str | None:
        if cred.pid:
            name = unit(cred.pid)
            if name == UNREAD:
                # процесс ушёл, передав сокет потомку, или группа не читается: юнит не узнать, а
                # класс по одному uid выдал бы права root процессу из чужого юнита
                return None
            by_unit = callers.unit_class(name)
            if by_unit == callers.FOREIGN:
                return None
            if by_unit:
                return by_unit if by_unit in CLASSES else None
        if agent_uid is not None and cred.uid == agent_uid:
            return "agent"
        if cred.uid == 0:
            return "cli"
        return None
    return of


def _each(*steps: Step | None) -> Step:
    """Все шаги по очереди: отказ одного модуля не отменяет остальные; первый
    отказ поднимается, когда отработали все."""
    todo = tuple(s for s in steps if s is not None)

    def run() -> None:
        first: Exception | None = None
        for step in todo:
            try:
                step()
            except Exception as e:               # noqa: BLE001 — следующий модуль обязан получить свой ход
                if first is None:
                    first = e
        if first is not None:
            raise first
    return run


__all__ = ["CLASSES", "PRIMARY", "PARTS", "SHARES", "CLASS_ARGS", "Core", "assemble", "by_class", "by_args",
           "UNREAD", "unit_of", "classify"]
