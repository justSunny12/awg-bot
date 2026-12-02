"""Фикстуры обвязки тестов службы хоста. Имена — с приставкой `core_` (общая обвязка
`tests5/kit` у тестов агента своя). Подключаются в `conftest.py` каталога тестов:

    from tests5.kit.core.fixtures import core_system, core_dispatcher, core_as   # noqa: F401
    __all__ = ["core_system", "core_dispatcher", "core_as"]
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Final, Iterator

import pytest

from tests5.kit.core import assembly
from tests5.kit.core.client import CoreCaller
from tests5.kit.core.system import FakeSystem


@pytest.fixture()
def core_system(tmp_path: Path) -> FakeSystem:
    """Подставная система: корень хоста, программы, журнал."""
    return FakeSystem(tmp_path / "core5")


@pytest.fixture()
def core_env(core_system: FakeSystem, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Окружение службы хоста — и в окружении процесса теста (сборка вправе читать его)."""
    env = core_system.env()
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return env


FAST: Final = 0.05          # множитель сроков для тестов срока: 120 с скрипта — 6 с, 3 с до SIGKILL — 0,15 с
# Нижний предел сжатого срока, когда тест смотрит на запуск не ответившей программы (её строку
# журнала и номер процесса): программа, снятая по сроку раньше своей строки журнала, не даёт
# проверить, добита ли она. Запуск через прогретый общий запускатель под нагрузкой полного
# прогона укладывается в него с запасом.
START_S: Final = 2.0


def scale_for(deadline_s: float) -> float:
    """Множитель сроков для теста, который смотрит на запуск не ответившей программы со сроком
    `deadline_s`: `FAST`, но сжатый срок не короче `START_S`."""
    return min(1.0, max(FAST, START_S / deadline_s))


@pytest.fixture()
def core_gateway(core_env: dict[str, str]) -> dict[str, str]:
    """Служба хоста шлюза (`AWG_CORE_ROLE=gateway`); без этой фикстуры — сервера."""
    core_env["AWG_CORE_ROLE"] = "gateway"
    return core_env


@pytest.fixture()
def core_fast(core_env: dict[str, str]) -> float:
    """Сроки службы хоста в масштабе `FAST` (`AWG_CORE_TIME_SCALE`): тест срока не ждёт его
    целиком. Только тестам, где программа не отвечает или ждут слушателя: короткие сроки
    остальным программам — лишняя гонка с запуском подставной программы."""
    core_env["AWG_CORE_TIME_SCALE"] = str(FAST)
    return FAST


FASTER: Final = 0.02        # для тестов, где ждут снятия программы, которая не отвечает: 120 с скрипта — 2,4 с


@pytest.fixture()
def core_faster(core_env: dict[str, str]) -> float:
    """Сроки службы хоста в масштабе `FASTER`: тесту срока, где дольше всего ждут снятия
    программы, которая не отвечает (скрипт, задание). Прочим программам на том же пути срок
    короче десятой доли секунды — подставная программа укладывается в него, пока запуск идёт
    через общий запускатель (`system.launcher`), но не с запасом: только там, где без
    этого тест ждал бы секунды."""
    core_env["AWG_CORE_TIME_SCALE"] = str(FASTER)
    return FASTER


class LazyCore:
    """Служба хоста, собранная при первом обращении: тест настраивает систему (файлы,
    программы, каталог скриптов) до сборки — как хост, на котором служба хоста стартует.
    Сборка исполняет шаги старта, как процесс: `restore`, затем `settle`."""

    def __init__(self, env: dict[str, str]) -> None:
        self.env = env
        self._core: Any = None

    @property
    def built(self) -> bool:
        return self._core is not None

    @property
    def core(self) -> Any:
        if self._core is None:
            core = assembly.assemble(self.env)
            assembly.start(core)
            self._core = core
        return self._core

    @property
    def dispatcher(self) -> Any:
        return assembly.dispatcher_of(self.core)

    # вход диспетчера, который зовёт клиент в процессе (`InProc`)
    def handle(self, *args: Any, **kwargs: Any) -> Any:
        return self.dispatcher.handle(*args, **kwargs)

    def handle_batch(self, *args: Any, **kwargs: Any) -> Any:
        return self.dispatcher.handle_batch(*args, **kwargs)

    def tick(self) -> None:
        """Такт сверки службы хоста — как у процесса раз в минуту (`assembly.tick`)."""
        assembly.tick(self.core)

    def close(self) -> None:
        if self._core is not None:
            assembly.close(self._core)


@pytest.fixture()
def core_built(core_env: dict[str, str]) -> Iterator[LazyCore]:
    """Служба хоста над подставной системой; собирается при первом вызове операции."""
    lazy = LazyCore(core_env)
    try:
        yield lazy
    finally:
        lazy.close()


@pytest.fixture()
def core_tick(core_built: LazyCore) -> Callable[[], None]:
    """Такт сверки той же службы хоста, что у `core_as`: `core_tick()` — один круг `check` всех
    модулей, как раз в минуту у процесса."""
    return core_built.tick


@pytest.fixture()
def core_dispatcher(core_built: LazyCore) -> Any:
    """Диспетчер службы хоста (ленивый: сборка — при первом кадре)."""
    return core_built


@pytest.fixture()
def core_as(core_dispatcher: Any) -> Callable[[str], CoreCaller]:
    """Клиент класса: `core_as("agent").call("host.boot")`. Один клиент на класс."""
    made: dict[str, CoreCaller] = {}

    def caller(cls: str) -> CoreCaller:
        if cls not in made:
            made[cls] = CoreCaller(core_dispatcher, cls)
        return made[cls]
    return caller


__all__ = ["LazyCore", "FAST", "FASTER", "START_S", "scale_for", "core_system", "core_env", "core_gateway", "core_fast", "core_faster",
           "core_built", "core_tick",
           "core_dispatcher", "core_as"]
