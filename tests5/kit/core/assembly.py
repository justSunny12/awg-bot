"""Сборка службы хоста над подставной системой — единственная точка стыковки обвязки с телом.

Договор службы хоста называет, что открыто какому классу и как отвечают операции, но не
называет, как собрать её исполнителя в процессе теста. Обвязка берёт его одним входом —
`ENTRY`: функция `(env: Mapping[str, str]) -> Core` с полем `dispatcher`
(`proto.dispatch.Dispatcher`), та же сборка, что у процесса `awg-core` по его окружению, но
без сокета. Корень хоста и программы она берёт из окружения (`FakeSystem.env()`:
`AWG_CORE_ROOT` — корень, `AWG_CORE_ROLE` — роль хоста, остальные пути — внутри корня).
Сменится вход — правится только `ENTRY`. Шаги жизни старта (`restore`, `settle`) сборка
по окружению не исполняет — их, как процесс, исполняет `start`; такт сверки (`check`, у
процесса — раз в минуту) — `tick`, по слову теста.

У каждого модуля договора есть сборка (`awgbot/core/<модуль>/build.py`): модуля без неё обвязка
ничем не подменяет — его нет, и это ошибка сборки стенда (`AssemblyError` при загрузке
обвязки), как у процесса — отказ старта. Иначе договорные тесты модуля, потерявшего сборку при
делении, оставались бы зелёными, а исполнения в сборке не было бы вовсе.

Сборка для зоны — договор `core/guest.py::build` над подставным исполнителем зоны.
"""
from __future__ import annotations

import importlib
import logging
from pathlib import Path
from typing import Any, Collection, Final, Mapping

from awgbot.core import guest as core_guest
from awgbot.proto.dispatch import Dispatcher

from tests5.kit.core import contract
from tests5.kit.core.system import FakeSystem
from tests5.kit.core.zone import FakeZoneRunner

ENTRY: Final = "awgbot.core.main:assemble"
log = logging.getLogger("awgbot.core")


class AssemblyError(AssertionError):
    """У модуля договора службы хоста нет сборки (`build.py`): стенд не собирается."""


def builds(modules: Collection[str]) -> dict[str, Any]:
    """`build.py` каждого из `modules`; модуля без сборки — `AssemblyError` с именами всех
    недостающих (сбой внутри самой сборки поднимается как есть)."""
    found: dict[str, Any] = {}
    missing: list[str] = []
    for module in sorted(modules):
        name = f"awgbot.core.{module}.build"
        try:
            found[module] = importlib.import_module(name)
        except ModuleNotFoundError as e:
            if e.name not in (name, f"awgbot.core.{module}"):       # пропал не модуль и не его сборка — сбой внутри
                raise
            missing.append(module)
    if missing:
        raise AssemblyError(f"у модулей службы хоста нет сборки (build.py): {missing} — стенд не собирается")
    return found


BUILDS: Final = builds(contract.MODULES)


def assemble(env: Mapping[str, str]) -> Any:
    """Собранная служба хоста по окружению `env` (объект с `dispatcher`)."""
    module, name = ENTRY.split(":")
    build = getattr(importlib.import_module(module), name, None)
    if build is None:
        raise AssertionError(f"нет входа сборки службы хоста {ENTRY} — его ждёт обвязка tests5/kit/core "
                             "(сборка по окружению без сокета; см. README обвязки)")
    return build(env)


def start(core: Any) -> None:
    """Шаги жизни процесса при старте — как у `awg-core`: принятое состояние на хост
    (`restore`, до первой операции), затем отложенное до открытия сокета (`settle`). Отказ
    шага, как у процесса, — строка журнала: служба хоста поднимается и без него."""
    for name in ("restore", "settle"):
        step = getattr(core, name, None)
        if not callable(step):
            continue
        try:
            step()
        except Exception:                        # noqa: BLE001 — как у процесса: отказ шага старт не держит
            log.exception("шаг старта %s службы хоста не прошёл", name)


def tick(core: Any) -> None:
    """Один такт сверки — как у процесса раз в минуту (`core/tick.py`): `check` всех модулей;
    отказ или сбой, как у процесса, — строка журнала: следующий такт идёт как обычно. Тест
    зовёт такт сам — минуты по настоящим часам он не ждёт."""
    step = getattr(core, "check", None)
    assert callable(step), f"у собранной службы хоста нет такта check: {core!r}"
    try:
        step()
    except Exception:                            # noqa: BLE001 — как у процесса: такт живёт дальше
        log.exception("такт сверки службы хоста: отказ")


def dispatcher_of(core: Any) -> Dispatcher:
    found = getattr(core, "dispatcher", None)
    assert found is not None, f"у собранной службы хоста нет диспетчера: {core!r}"
    disp: Dispatcher = found
    return disp


def close(core: Any) -> None:
    """Остановить собранную службу хоста, если у сборки есть остановка (потоки заданий). Отказ
    остановки, как у процесса, — строка журнала: тест, оставивший хост сломанным (отказ
    чтения ядра), не падает на разборке."""
    stop = getattr(core, "close", None) or getattr(core, "stop", None)
    if callable(stop):
        try:
            stop()
        except Exception:                        # noqa: BLE001 — как у процесса: остановку это не держит
            log.exception("остановка службы хоста: отказ")


ZONE_LISTS: Final = "/var/lib/awg-bot-guest/dnsmasq/lists.conf"   # файл списков резолвера зоны (пишет гость)
ZONE_APPLIED_DIR: Final = "/run/awg-bot/rsv"                        # каталог отметки применённых списков (пишет юнит зоны)


def guest_host(system: FakeSystem, runner: FakeZoneRunner, *, state: Path | None = None,
               dns_reload: core_guest.DnsReload = "watch", applied: bool = False,
               scale: float = 1.0) -> core_guest.GuestHost:
    """Сборка службы хоста для зоны над `runner`: каталоги клона и списков — под корнем системы
    (настоящими путями: гость работает в своём процессе без корня хоста). Каталог отметки
    применённых списков называется всегда, а заводится только при `applied` — зона с юнитом
    перезапуска резолвера (без каталога запись списков отказывает сразу, не дожидаясь срока);
    `scale` — множитель сроков процесса гостя (`fixtures.FAST` — тестам срока)."""
    conf_dir = system.dir("/var/lib/awg-bot-guest/awg", 0o700)
    dnsmasq = system.file(ZONE_LISTS, b"", 0o644)
    if applied:
        system.dir(ZONE_APPLIED_DIR, 0o755)
    return core_guest.build(runner, conf_dir=str(conf_dir), state=state, dnsmasq_conf=str(dnsmasq),
                            dns_applied=str(system.path(ZONE_APPLIED_DIR)), dns_reload=dns_reload, scale=scale)


__all__ = ["ENTRY", "AssemblyError", "builds", "BUILDS", "assemble", "start", "tick", "dispatcher_of", "close",
           "ZONE_LISTS", "ZONE_APPLIED_DIR", "guest_host"]
