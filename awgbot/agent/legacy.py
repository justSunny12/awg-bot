"""legacy.py — фасад перехода: прежние имена методов поверх договоров модулей.

Пока код переезжает в модули, прежние места вызова держатся за прежние имена.
Фасад отдаёт такой вызов методу `api` модуля по таблице имён — и только:
своей логики у него нет, наследования нет, таблица — данные. Запись в таблице
появляется, когда метод переехал в модуль, и уходит, когда последнее место
вызова перешло на договор модуля; когда уйдут все — уходит и файл.
"""
from __future__ import annotations

from typing import Any, Final, Mapping

# прежнее имя метода → (модуль агента, метод его Api)
NAMES: Final[Mapping[str, tuple[str, str]]] = {}


class Legacy:
    """Прежние имена методов: `legacy.devices_add(…)` → `apis["devices"].add(…)`."""

    def __init__(self, apis: Mapping[str, object]) -> None:
        """`apis` — исполнители договоров включённых модулей по имени модуля."""
        self._apis: Final = dict(apis)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):                         # служебные имена — не из таблицы (и до конструктора тоже)
            raise AttributeError(name)
        try:
            module, method = NAMES[name]
            return getattr(self._apis[module], method)
        except KeyError:
            raise AttributeError(name) from None
