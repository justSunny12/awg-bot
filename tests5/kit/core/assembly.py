"""Сборка службы хоста над подставной системой — единственная точка стыковки обвязки с телом.

Договор службы хоста называет, что открыто какому классу и как отвечают операции, но не
называет, как собрать её исполнителя в процессе теста. Обвязка берёт его одним входом —
`ENTRY`: функция `(env: Mapping[str, str]) -> Core` с полем `dispatcher`
(`proto.dispatch.Dispatcher`), та же сборка, что у процесса `awg-core` по его окружению, но
без сокета. Корень хоста и программы она берёт из окружения (`FakeSystem.env()`:
`AWG_CORE_ROOT` — корень, остальные пути — внутри него). Сменится вход — правится только
`ENTRY`.

Модули службы хоста пишутся порциями: у модуля без тела ещё нет `build.py`. Сборка их
не переживёт, поэтому обвязка ставит на место недостающего `build.py` заместителя: модуль
регистрируется своим договором (классы клиентов по реестру действуют как у настоящего), а
вызов, дошедший до исполнителя, — сбой `internal` (у сборки гостя — `AbsentModule` прямо).
Тест модуля без тела проверяет только класс клиента; исполнение — тесты модулей из
`PRESENT`. Появится `build.py` — заместителя нет, правки обвязки не нужны.

Сборка для зоны — договор `core/guest.py::build` над подставным исполнителем зоны.
"""
from __future__ import annotations

import functools
import importlib
import sys
import types
from pathlib import Path
from typing import Any, Callable, Final, Mapping

from awgbot.core import guest as core_guest
from awgbot.core.os.base import Base, Built
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.ops import ops_of

from tests5.kit.core import contract
from tests5.kit.core.system import FakeSystem
from tests5.kit.core.zone import FakeZoneRunner

ENTRY: Final = "awgbot.core.main:assemble"


class AbsentModule(AssertionError):
    """Вызов дошёл до исполнителя модуля, у которого ещё нет тела (`build.py`)."""


def _stand_in(module: str) -> types.ModuleType:
    """Заместитель `awgbot/core/<module>/build.py`: договор модуля без исполнения."""
    api: type = importlib.import_module(f"awgbot.core.{module}.api").Api

    def refusing(fn: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(fn)
        def run(*_args: Any, **_kwargs: Any) -> Any:
            raise AbsentModule(f"{module}.{fn.__name__}: тела модуля {module} в этой ветке нет — тест основания "
                               "проверяет у его операций только класс клиента")
        return run

    absent = type(f"Absent_{module}", (), {name: refusing(fn) for name, fn in ops_of(api, module).items()})
    built = types.ModuleType(f"awgbot.core.{module}.build", f"заместитель build.py модуля {module} (обвязка тестов)")

    def build(base: Base) -> Built:
        return Built(module, api, absent())
    setattr(built, "build", build)
    return built


def _present(module: str) -> bool:
    name = f"awgbot.core.{module}.build"
    try:
        importlib.import_module(name)
    except ModuleNotFoundError as e:
        if e.name != name:
            raise
        return False
    return True


PRESENT: Final = frozenset(m for m in contract.MODULES if _present(m))
ABSENT: Final = frozenset(contract.MODULES) - PRESENT
for _module in sorted(ABSENT):
    sys.modules[f"awgbot.core.{_module}.build"] = _stand_in(_module)
    setattr(importlib.import_module(f"awgbot.core.{_module}"), "build", sys.modules[f"awgbot.core.{_module}.build"])


def present(op_or_module: str) -> bool:
    """У модуля (или модуля операции `модуль.метод`) есть тело в этой ветке."""
    return op_or_module.split(".", 1)[0] in PRESENT


def assemble(env: Mapping[str, str]) -> Any:
    """Собранная служба хоста по окружению `env` (объект с `dispatcher`)."""
    module, name = ENTRY.split(":")
    build = getattr(importlib.import_module(module), name, None)
    if build is None:
        raise AssertionError(f"нет входа сборки службы хоста {ENTRY} — его ждёт обвязка tests5/kit/core "
                             "(сборка по окружению без сокета; см. README обвязки)")
    return build(env)


def dispatcher_of(core: Any) -> Dispatcher:
    found = getattr(core, "dispatcher", None)
    assert found is not None, f"у собранной службы хоста нет диспетчера: {core!r}"
    disp: Dispatcher = found
    return disp


def close(core: Any) -> None:
    """Остановить собранную службу хоста, если у сборки есть остановка (потоки заданий)."""
    stop = getattr(core, "close", None) or getattr(core, "stop", None)
    if callable(stop):
        stop()


def guest_host(system: FakeSystem, runner: FakeZoneRunner, *, state: Path | None = None,
               dns_reload: core_guest.DnsReload = "watch") -> core_guest.GuestHost:
    """Сборка службы хоста для зоны над `runner`: каталоги клона и списков — под корнем системы."""
    conf_dir = system.dir("/var/lib/awg-bot-guest/awg", 0o700)
    dnsmasq = system.file("/var/lib/awg-bot-guest/dnsmasq/lists.conf", b"", 0o644)
    return core_guest.build(runner, conf_dir=str(conf_dir), state=state, dnsmasq_conf=str(dnsmasq),
                            dns_reload=dns_reload)


__all__ = ["ENTRY", "AbsentModule", "PRESENT", "ABSENT", "present", "assemble", "dispatcher_of", "close",
           "guest_host"]
