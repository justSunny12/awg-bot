"""target.py — что 5.0.0 ждёт от новой установки: схема базы роли, её настройки, где они лежат и примет ли она собранное.

Единственный файл программы, который знает части 5.0.0: берёт их объявления (таблицы модулей роли), а не исполнение.
Своей копии схемы у программы нет — она разошлась бы с продуктом молча. Исполняет 5.0.0 одно место — `opens`: роль
собирается над одноразовой копией, как её собирает вход процесса агента, но без тактов, задач и шагов старта.
"""
from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path
from typing import Any, Callable, Final, Mapping

from awgbot.agent import roles
from awgbot.agent.kernel import migrate, schema
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Files
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import KERNEL, Queue
from awgbot.agent.kernel.host import HostClient
from awgbot.agent.kernel.schedrun import Scheduler
from awgbot.agent.kernel.wiring import Base, ModuleDef
from awgbot.agent.settings import model as settings
from awgbot.common import conflayout
from awgbot.core.iface import conf as iface_conf
from awgbot.core.iface import store as iface_store
from awgbot.core.link import _res as link_names
from awgbot.core.link import allow
from awgbot.proto.errors import RemoteError

from .catalog import Role

DB_NAME: Final = "bot.db"


def create(con: sqlite3.Connection, role: Role) -> None:
    """Пустая база роли в открытой транзакции вызывающего: таблицы, номер схемы, линия базы."""
    if not con.in_transaction:
        raise RuntimeError("схему создают в транзакции, которая кладёт и строки")
    schema.create(con, schema.collect(roles.defs(role)))


def version() -> int:
    """Номер схемы базы 5.0.0."""
    return migrate.latest()


def owners(role: Role) -> frozenset[str]:
    """Владельцы записей, которые у этой роли есть: её модули и ядро."""
    return frozenset({"agent.kernel", *(f"agent.{d.name}" for d in roles.defs(role))})


def declared(role: Role) -> frozenset[str]:
    """Настройки, которые читает роль: «основа.путь», как и в 4.2.0."""
    return frozenset(s.key for s in settings.collect(tuple(d.model for d in roles.defs(role))))


def place(key: str) -> tuple[str, str]:
    """Где 5.0.0 держит настройку: файл от `/etc/awg-bot` и путь в нём."""
    return conflayout.locate(key)


def link_reads(text: str) -> bool:
    """Прочтёт ли служба хоста этот конфиг линка: не прочтёт — не узнает и ключей канала."""
    try:
        allow.lines_of(text, "link")
    except ValueError:
        return False
    return True


def link_named(name: str) -> bool:
    """Откроет ли служба хоста линк слота с этим именем: иное она не примет, и канала со шлюзом не будет."""
    return link_names.SLOT_NAME.fullmatch(name) is not None


def peer_address(addresses: tuple[str, ...], allowed: tuple[str, ...]) -> str | None:
    """Адрес, с которым пир останется на интерфейсе с адресами `addresses`; `None` — служба хоста его не возьмёт."""
    return iface_store.peer_ip(iface_conf.nets_of(addresses), allowed)


def _files(etc: Path, found: tuple[ModuleDef, ...]) -> Files:
    files = Files(etc, read_only=True)
    files.declare(settings.collect(tuple(d.model for d in found)))
    return files


def held(etc: Path, role: Role) -> tuple[dict[str, object], tuple[str, ...]]:
    """Настройки из каталога `etc`, как их читает 5.0.0: «основа.путь» → значение; и файлы, которые она не прочла."""
    files = _files(etc, roles.defs(role))
    return {key: value for found in files.files().values() for key, value in found.items()}, tuple(sorted(files.broken()))


# ── пробная сборка роли ─────────────────────────────────────────────────────

class _NoHost:
    """Служба хоста, которой нет: любой вызов отказывает, как при лежащем сокете."""

    def __getattr__(self, name: str) -> Callable[..., Any]:
        if name.startswith("_"):
            raise AttributeError(name)

        def call(*_args: object, **_kw: object) -> Any:
            raise RemoteError("unavailable", {"why": "connect"}, via="core")
        return call


class _NoJobs:
    """Расписание, в котором ничего не идёт."""

    def add_job(self, func: Callable[[], None], trigger: str, **kw: Any) -> None:
        pass

    def remove_job(self, job_id: str) -> None:
        pass


def _builder(role: Role) -> Callable[[Base, HostClient, roles.Site], roles.Assembled]:
    if role == "server":
        from awgbot.agent.roles.server import server
        return server
    from awgbot.agent.roles.gateway import gateway
    return gateway


def opens(db: Path, etc: Path, work: Path, role: Role, keys: Mapping[str, tuple[str, ...]]) -> None:
    """Собрать роль в строгом режиме над копией базы и настроек в пустом каталоге `work` и прочесть ключи `keys`
    (таблица состояния → её ключи). Не вышло — исключение самой 5.0.0: его текст никому не показывать."""
    from awgbot.agent.kernel.state import State
    found = roles.defs(role)
    shutil.copy(db, work / DB_NAME)
    if etc.is_dir():
        shutil.copytree(etc, work / "etc")
    (work / "etc").mkdir(exist_ok=True)
    files = _files(work / "etc", found)
    kernel = Kernel(work / DB_NAME)
    try:
        migrate.run(kernel, schema=tuple(s for t in schema.collect(found) for s in t.statements))
        clock = Clock()
        queue = Queue(kernel, clock=clock, strict=True, owner="notify.eventq")
        sched = Scheduler(_NoJobs(), files, role=role, clock=clock)
        sched.layers(roles.ORDER[role])
        base = Base(role, kernel, clock, queue.emitter_of(KERNEL), files, sched.timer(), lambda: None, strict=True)
        host = HostClient(lambda _module, _api, _waiting: _NoHost(), lambda: None)
        _builder(role)(base, host, roles.Site(queue=queue, files=files, setting_changed=sched.setting_changed,
                                              data_dir=work, conf_dir=work / "etc"))
        for table, names in keys.items():
            state = State(kernel, table, owner="upgrade42", strict=True)
            for name in names:
                if state.get(name) is None:
                    raise LookupError(table)
    finally:
        kernel.close()
