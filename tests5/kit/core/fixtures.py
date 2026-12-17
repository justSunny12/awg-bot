"""Фикстуры обвязки тестов службы хоста. Имена — с приставкой `core_` (общая обвязка
`tests5/kit` у тестов агента своя). Подключаются в `conftest.py` каталога тестов:

    from tests5.kit.core.fixtures import core_system, core_dispatcher, core_as   # noqa: F401
    __all__ = ["core_system", "core_dispatcher", "core_as"]
"""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Final, Iterator, Sequence

import pytest

from tests5.kit.core import assembly
from tests5.kit.core.client import CoreCaller
from tests5.kit.core.system import FakeSystem


@pytest.fixture()
def core_system(tmp_path: Path) -> FakeSystem:
    """Подставная система: корень хоста, программы, журнал."""
    return FakeSystem(tmp_path / "core5")


# Правило сроков под множителем: сжатый срок любой программы, которую запускает служба хоста, —
# не короче `START_S`. Программа, снятая по сроку раньше, чем успела стартовать и ответить (или
# оставить строку журнала, если она глуха), даёт красный под нагрузкой полного прогона: запуск
# подставной программы через запускатель — десятки миллисекунд на пустой машине и больше под
# нагрузкой. Множитель тест получает только через `core_scaled(<самый короткий срок программы на
# пути>)`; правило держит сторож `core_env` на каждом прогоне, а не только под нагрузкой.
START_S: Final = 2.0
SCALE_FLOOR: Final = 0.05   # множитель не меньше: 120 с скрипта — 6 с


def scale_for(deadline_s: float) -> float:
    """Множитель сроков для пути, где самый короткий срок программы — `deadline_s`: сжатый срок
    не короче `START_S`, множитель — от `SCALE_FLOOR` до 1."""
    return min(1.0, max(SCALE_FLOOR, START_S / deadline_s))


def squeeze_problem(launches: Sequence[assembly.Launch], floor: float = START_S) -> str | None:
    """Слова сторожа, если под множителем меньше 1 сжатый срок какого-то запуска короче `floor`;
    иначе `None`. Называет запуск с самым коротким сроком и нужный ему множитель."""
    short = [one for one in launches if one.scale < 1 and one.squeezed < floor * (1 - 1e-9)]
    if not short:
        return None
    worst = min(short, key=lambda one: one.timeout)
    others = sorted({one.program for one in short} - {worst.program})
    return (f"программа {worst.program}: срок {worst.timeout:g} с × {worst.scale:g} = {worst.squeezed:.3g} с, "
            f"меньше {floor:g} с; нужен множитель ≥ {floor / worst.timeout:.3g} — назови срок {worst.timeout:g} "
            "в core_scaled" + (f" (коротки и у: {', '.join(others)})" if others else ""))


@contextmanager
def guarded_env(system: FakeSystem, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, str]]:
    """Окружение службы хоста над `system` — и в окружении процесса теста (сборка вправе читать
    его); запуски программ — под шпионом (`assembly.watch_launches`). На выходе — сторож правила
    сроков под множителем (`squeeze_problem`): нарушение — отказ теста."""
    env = system.env()
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    launches = assembly.watch_launches(monkeypatch)
    yield env
    problem = squeeze_problem(launches)
    if problem is not None:
        pytest.fail(f"сроки под множителем: {problem}", pytrace=False)


@pytest.fixture()
def core_env(core_system: FakeSystem, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, str]]:
    """Окружение службы хоста под сторожем сроков (`guarded_env`)."""
    with guarded_env(core_system, monkeypatch) as env:
        yield env


@pytest.fixture()
def core_scaled(core_env: dict[str, str]) -> Callable[[float], float]:
    """`core_scaled(<срок>)` — сроки службы хоста в масштабе `scale_for(срок)`
    (`AWG_CORE_TIME_SCALE`): тест срока не ждёт его целиком. Срок — самый короткий у программ,
    которые запускает путь теста, константой продукта; звать до первого вызова операции (сборка
    ленивая). Ответ — множитель."""
    def scaled(deadline_s: float) -> float:
        scale = scale_for(deadline_s)
        core_env["AWG_CORE_TIME_SCALE"] = str(scale)
        return scale
    return scaled


@pytest.fixture()
def core_gateway(core_env: dict[str, str]) -> dict[str, str]:
    """Служба хоста шлюза (`AWG_CORE_ROLE=gateway`); без этой фикстуры — сервера."""
    core_env["AWG_CORE_ROLE"] = "gateway"
    return core_env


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


__all__ = ["LazyCore", "START_S", "SCALE_FLOOR", "scale_for", "squeeze_problem", "guarded_env", "core_system", "core_env", "core_gateway",
           "core_scaled",
           "core_built", "core_tick",
           "core_dispatcher", "core_as"]
