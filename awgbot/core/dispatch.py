"""dispatch.py — диспетчер операций службы хоста: классы клиентов, правила доступа, шаги жизни.

Классы клиентов службы хоста (класс считает она сама — по тому, кого назвало ядро на том
конце сокета, `SO_PEERCRED`, а не по словам клиента):
- `agent` — процесс агента (его пользователь, `AWG_CORE_AGENT_UID`): все операции, кроме
  закрытых ему реестром;
- `cli` — root из терминала и скрипты установщика вне юнитов частей: чтения состояния хоста
  (аварийный путь при остановленном агенте, занятость установки, готовность таблиц). Всё, что
  меняет хост, терминал зовёт у агента.
Часть бота класса не получает вовсе: её процессу на сокете службы хоста делать нечего
(каталог сокета ей закрыт и юнитом — здесь второй рубеж).

Какому классу открыта операция — запись `[op."модуль.метод"] clients` реестра владения
(`proto/owners.toml`); без записи — только классу `agent`. Закрытая классу операция —
`denied{why: class}` до разбора аргументов (а не «такой операции нет»: перечень операций
договора открыт, отказ называет причину). Акторов служба хоста не принимает (`denied{why:
actor}`): кто из людей стоит за командой, знает агент. Привет — только своей частью класса
(`denied{why: part}`).

Модули приходят собранными (`os/base.py::Built`): договор, исполнитель, перечень операций
по ролям хоста и шаги жизни процесса; тела модулей и их конструкторы диспетчеру не нужны.

Роль хоста решает, какие операции у службы хоста есть вообще: регистрируются только операции
её роли (`SERVED` договора модуля), операция другой роли — `unknown_op`, как операция, которой
нет. Служба хоста — единственная часть с правами root, и агент шлюза (ошибка разводки или
чужой код под его пользователем) не должен дотягиваться до таблиц и интерфейсов сервера.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Callable, Final, Mapping, Sequence

from awgbot.core.os.base import ROLES, Built, Role, Step
from awgbot.core.os.fileops import sweep_staged, under
from awgbot.proto import owners
from awgbot.proto.dispatch import Dispatcher, Op, Session
from awgbot.proto.errors import ApiError
from awgbot.proto.hello import Greeter
from awgbot.proto.ops import ops_of
from awgbot.proto.transport.fds import Cred

log = logging.getLogger("awgbot.core")

CLASSES: Final = frozenset({"agent", "cli"})
PRIMARY: Final = frozenset({"agent"})                 # кому операция открыта без записи в реестре
PARTS: Final = {"agent": frozenset({"agent"}), "cli": frozenset({"cli"})}
SHARES: Final = {"agent": 8, "cli": 1}                # потоков исполнителя на класс


@dataclass(frozen=True)
class Core:
    """Собранная служба хоста: исполнитель операций и то, что она делает сама."""
    dispatcher: Dispatcher
    restore: Step                        # старт: ограждающие ресурсы — из принятого состояния, до первой команды
    check: Step                          # такт: хост разошёлся с принятым — вернуть
    stop: Step                           # остановка: что модули сохраняют напоследок
    settle: Step                         # сразу после открытия сокета: уборка прежнего и долгие шаги


def assemble(built: Sequence[Built], *, role: Role, registry: owners.Registry | None = None,
             refuse: Callable[[BaseException], ApiError | None] | None = None,
             staged: Sequence[str] = ()) -> Core:
    """Диспетчер роли `role` над собранными модулями: операции `модуль.метод` из перечня роли
    модуля (`Built.served`), классы по реестру владения, шаги жизни — в порядке модулей
    (остановка — в обратном). Операция договора, не отданная ни одной роли, перечень роли вне
    договора или роли, которых у хоста нет, — ошибка сборки: забытая в перечне операция иначе
    молча пропала бы у обеих ролей. Модуль, у которого роли не досталось ни одной операции, в
    сборку не входит — ни операций, ни шагов жизни; остатки оборванных записей в его каталогах
    старт убирает, как у всех: каталог мог остаться от прежней роли хоста. Запись
    реестра об операции модуля службы хоста, которой нет в его договоре, или о классе, которого
    у службы хоста нет, — ошибка сборки: опечатка в реестре иначе молча закрыла бы операцию;
    запись об операции другой роли законна. Старт (`restore`) первым убирает остатки оборванных
    записей в каталогах модулей и `staged` сборки. `refuse` — хук отказов исполнителя
    диспетчера (стенды)."""
    reg = registry if registry is not None else owners.load()
    granted: dict[str, frozenset[str]] = {}
    out = Dispatcher(classes=CLASSES, primary=PRIMARY, greeter=Greeter("core", parts=PARTS), actor_rules=None,
                     authorize=by_class(granted), refuse=refuse)
    present: dict[str, frozenset[str]] = {}
    kept: list[Built] = []
    for one in built:
        if one.module in present:
            raise ValueError(f"модуль {one.module} собран дважды")
        present[one.module] = frozenset(ops_of(one.api, one.module))
        mine = _served(one, present[one.module], role)
        if not mine:
            continue
        kept.append(one)
        clients = reg.op_clients(one.module)
        names = [f"{one.module}.{name}" for name in mine]
        granted.update({op: clients.get(op, PRIMARY) for op in names})
        # операцию видит каждый класс службы хоста, а пускает её класс `by_class`: закрытая
        # классу операция — отказ `denied{why: class}`, а не «такой операции нет»
        out.add(one.module, one.api, one.impl, clients={op: CLASSES for op in names}, only=mine)
    _check_registry(reg, present)
    leftovers = _leftovers((*staged, *(d for b in built for d in b.staged)),
                           tuple(d for b in built for d in b.scratch),
                           tuple(pair for b in built for pair in b.owned))
    return Core(out, _each(leftovers, *(b.restore for b in kept)), _each(*(b.check for b in kept)),
                _each(*(b.stop for b in reversed(kept))), _each(*(b.settle for b in kept)))


def _served(one: Built, ops: frozenset[str], role: Role) -> frozenset[str]:
    """Операции модуля `one`, открытые роли `role`, — после сверки перечня ролей с договором."""
    if set(one.served) != set(ROLES):
        raise ValueError(f"модуль {one.module}: перечень операций назван ролям {sorted(one.served)}, "
                         f"а ролей хоста {sorted(ROLES)}")
    given = frozenset().union(*one.served.values())
    lost = ops - given
    if lost:
        raise ValueError(f"операция {one.module}.{sorted(lost)[0]} не отдана ни одной роли")
    alien = given - ops
    if alien:
        raise ValueError(f"роли отдана операция {one.module}.{sorted(alien)[0]}, которой нет в договоре модуля")
    return frozenset(one.served[role])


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


UNREAD: Final = "?"                     # процесс назван, а его контрольная группа не прочитана

# Юниты, чьим процессам на сокете службы хоста делать нечего, — гостевой экземпляр резерва прежних
# выпусков (бот второй стороны пары) и его резолвер: они обрабатывали данные второй стороны и
# заперты в песочнице без прав на сеть хоста, а команды над хостом сняли бы эту границу. Юнит,
# оставшийся на хосте, класса не получает и с uid агента или root.
FOREIGN_UNITS: Final = ("awg-bot-guest",)


def _unit_in(text: str) -> str:
    """Юнит из текста `/proc/<pid>/cgroup`; пусто — юнита не видно."""
    for line in text.splitlines():
        # Юнит — первое от корня звено пути с именем службы, а не последнее: процесс от root
        # может завести внутри группы своего юнита вложенную и перейти в неё, и последним
        # звеном стало бы имя, которое он выбрал сам.
        for part in line.split(":", 2)[-1].split("/"):
            if part.endswith((".service", ".scope")):
                return part
    return ""


def unit_of(pid: int, *, root: str = "/") -> str | None:
    """Юнит systemd процесса — по его контрольной группе в `/proc` под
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
    return _unit_in(text)


def classify(agent_uid: int | None, *,
             unit: Callable[[int], str | None] = unit_of) -> Callable[[Cred], str | None]:
    """Класс клиента по тому, кого назвало ядро. Юнит решает раньше uid: процессу из чужого
    юнита (`FOREIGN_UNITS`) класс не выдаётся вовсе.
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
            if name and name.startswith(FOREIGN_UNITS):
                return None
        if agent_uid is not None and cred.uid == agent_uid:
            return "agent"
        if cred.uid == 0:
            return "cli"
        return None
    return of


def _leftovers(staged: Sequence[str], scratch: Sequence[str],
               owned: Sequence[tuple[str, tuple[str, ...]]]) -> Step:
    """Остатки записей подменой, оборванных прежним процессом (в них бывают закрытые ключи), — прочь
    до первой операции: идущих записей ещё нет, сверять «свои» не с чем. Общий каталог системы
    (`owned`) — только остатки имён, которые там пишут модули; каталог, который другой модуль назвал
    своим, убирается целиком по общему правилу. В журнал — только числа: пути и имена остатков
    назвали бы файлы с ключами."""
    names: dict[str, dict[str, None]] = {}
    for folder, own in owned:
        names.setdefault(folder, {}).update(dict.fromkeys(own))
    plain = dict.fromkeys(staged)

    def run() -> None:
        counts = [sweep_staged(d) for d in plain]
        counts += [sweep_staged(d, scratch=True) for d in dict.fromkeys(scratch)]
        counts += [sweep_staged(d, names=tuple(own)) for d, own in names.items() if d not in plain]
        done, left = sum(c[0] for c in counts), sum(c[1] for c in counts)
        if done:
            log.warning("старт: убраны остатки оборванных записей — %d", done)
        if left:
            log.warning("старт: не сняты остатки оборванных записей — %d", left)
    return run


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


__all__ = ["CLASSES", "PRIMARY", "PARTS", "SHARES", "Core", "assemble", "by_class",
           "UNREAD", "unit_of", "classify"]
