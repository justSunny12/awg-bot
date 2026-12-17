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

Вторая точка стыковки — хост сборки (`HOST`): его запуски программ смотрит шпион
`watch_launches` (ничего не меняет, только записывает программу, названный срок и множитель
хоста) — по нему фикстура `core_env` сверяет правило сроков под множителем (`fixtures.py`).
"""
from __future__ import annotations

import importlib
import logging
import os
from dataclasses import dataclass
from typing import Any, Collection, Final, Mapping, Sequence

import pytest

from awgbot.proto.dispatch import Dispatcher

from tests5.kit.core import contract

ENTRY: Final = "awgbot.core.main:assemble"
HOST: Final = "awgbot.core.os.host:LinuxHost"          # хост сборки: запуски программ (`run`) и множитель (`_scale`)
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


@dataclass(frozen=True)
class Launch:
    """Запуск программы хостом сборки: программа (имя файла и первое слово), срок, который
    назвал модуль, и множитель сроков хоста."""
    program: str
    timeout: float
    scale: float

    @property
    def squeezed(self) -> float:
        """Срок, который программа получила на деле."""
        return self.timeout * self.scale


def _program(argv: Sequence[str]) -> str:
    words = [os.path.basename(argv[0])] if argv else ["?"]
    if len(argv) > 1 and not argv[1].startswith("-"):
        words.append(argv[1])
    return " ".join(words)


def watch_launches(monkeypatch: pytest.MonkeyPatch) -> list[Launch]:
    """Шпион на `run` хоста сборки до конца теста: настоящий метод зовётся как есть, каждый
    запуск записывается до него (и не стартовавший — правило сроков одно на все). Список
    пополняется и из потоков заданий службы хоста."""
    module, name = HOST.split(":")
    host = getattr(importlib.import_module(module), name)
    real = host.run
    seen: list[Launch] = []

    def run(self: Any, argv: Sequence[str], *, timeout: float, **kwargs: Any) -> Any:
        seen.append(Launch(_program(argv), float(timeout), float(self._scale)))
        return real(self, argv, timeout=timeout, **kwargs)
    monkeypatch.setattr(host, "run", run)
    return seen


__all__ = ["ENTRY", "HOST", "AssemblyError", "builds", "BUILDS", "assemble", "start", "tick", "dispatcher_of", "close",
           "Launch", "watch_launches"]
