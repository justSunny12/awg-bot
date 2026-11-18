"""Конструкторы объектов ядра, которые договор называет только протоколом.

Договор ядра описывает очередь событий (`events.Events`), планировщик (`sched.Sched`) и настройки
процесса (`conf.Conf` + `conf.Table`) протоколами; конструкторы называет только вход процесса
(`agent/main.py`): `Events(kernel, clock=clock, strict=False)`, `Sched(engine(conf), conf)`,
`Conf(paths.conf_root)`. Тесты ядра создают их здесь — в одном месте, по форме входа процесса;
чего форма входа не называет (каталог очереди в тесте, порядок слоёв планировщику, объявления
настройкам), передаётся ключевым аргументом с тем же смыслом, что у прежнего ядра.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Sequence

from awgbot.agent.kernel import conf as kconf
from awgbot.agent.kernel import events as kevents
from awgbot.agent.kernel import sched as ksched
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel


def queue(kernel: Kernel, clock: Clock, *, strict: bool = True, catalog: Any = None) -> Any:
    """Очередь событий процесса над ядром; `catalog` — разобранный каталог (`events_load.parse`) теста."""
    make: Callable[..., Any] = kevents.Events                       # type: ignore[assignment]
    return make(kernel, clock=clock, strict=strict, catalog=catalog)


def sched(engine: Any, conf: Any, *, order: Sequence[str]) -> Any:
    """Планировщик над исполнителем расписания; `order` — порядок слоёв роли (для правила `wake`)."""
    make: Callable[..., Any] = ksched.Sched                          # type: ignore[assignment]
    return make(engine, conf, order=tuple(order))


def conf(root: Path, declared: Sequence[Any]) -> Any:
    """Настройки процесса (`Conf` и `Table` — один объект) над каталогом части с объявлениями роли."""
    make: Callable[..., Any] = kconf.Conf                            # type: ignore[assignment]
    return make(root, declared)


__all__ = ["conf", "queue", "sched"]
