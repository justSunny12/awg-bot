"""Временная база схемой ядра и объявление модуля по форме пакета.

`kernel_db(path, defs)` — ядро (`kernel.db.Kernel`) над новой базой: схема собрана ядром
(`kernel.schema.collect(defs)` — таблицы модулей, службы ядра, таблицы состояния по реестру) и
создана `kernel.schema.create` с номером схемы `migrate.BASE`, как на первом старте службы.
`module_def("notify.eventq")` — `wiring.ModuleDef` модуля по форме пакета
(`agent/<модуль>/{model,api}.py`, `store/schema.py` либо `store.py`, `events.py`).
"""
from __future__ import annotations

import importlib
from pathlib import Path
from types import ModuleType
from typing import Sequence

from awgbot.agent.kernel import schema
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.wiring import ModuleDef


def _optional(name: str) -> ModuleType | None:
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as e:
        if e.name is not None and name.startswith(e.name):
            return None                                   # модуля такого вида у пакета нет
        raise                                              # пакет есть, а внутри — сломанный импорт


def package_of(module: str) -> str:
    """Пакет Python модуля агента по имени на проводе («notify.eventq» → awgbot.agent.notify.eventq)."""
    return "awgbot.agent." + module


def module_def(module: str) -> ModuleDef:
    """Статическое объявление модуля, как его собирает `agent.roles.defs` (без создания модуля)."""
    pkg = package_of(module)
    store = _optional(pkg + ".store.schema")
    if store is None:
        flat = _optional(pkg + ".store")
        store = flat if flat is not None and hasattr(flat, "TABLES") else None
    return ModuleDef(name=module, model=importlib.import_module(pkg + ".model"),
                     api=importlib.import_module(pkg + ".api"), schema=store,
                     events=_optional(pkg + ".events"))


def kernel_db(path: str | Path, defs: Sequence[ModuleDef] = ()) -> Kernel:
    """Ядро над свежей базой со схемой модулей `defs` и служб ядра."""
    kernel = Kernel(path)
    with kernel.tx(immediate=True):
        schema.create(kernel.conn(), schema.collect(defs))
    kernel.rehook()
    return kernel


__all__ = ["kernel_db", "module_def", "package_of"]
