"""_wire.py — сборка прежних примесей резерва из функций модулей агента.

Тело резерва лежит в модулях агента функциями: первый аргумент — пространство
имён резерва (сегодня — объект сервисов). Прежний путь файла собирает из них
прежний класс-примесь и ставит модулю имена соседей, которых агенту импортировать
нельзя: значение имени, импортированного на уровне модуля, — при импорте, как было;
имени, импортированного внутри функции, — в момент обращения (подмена атрибута
источника видна, кругового импорта нет).
"""
from __future__ import annotations

import importlib
from types import ModuleType
from typing import Any


def _resolve(mod: str, attr: str | None) -> Any:
    if attr is None:
        return importlib.import_module(mod)
    src = importlib.import_module(mod)
    try:
        return getattr(src, attr)
    except AttributeError:
        return importlib.import_module(f"{mod}.{attr}")           # подмодуль, ещё не загруженный


class Late:
    """Имя соседа, которое прежде импортировалось внутри функции: модуль или функция.
    Каждое обращение берёт значение у источника заново."""

    __slots__ = ("_mod", "_attr")

    def __init__(self, mod: str, attr: str | None) -> None:
        self._mod, self._attr = mod, attr

    def __getattr__(self, name: str) -> Any:
        return getattr(_resolve(self._mod, self._attr), name)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return _resolve(self._mod, self._attr)(*args, **kwargs)

    def __repr__(self) -> str:
        return f"<поздно: {self._mod}{'.' + self._attr if self._attr else ''}>"


def inject(module: ModuleType, names: dict[str, tuple[str, str | None]]) -> None:
    """Имена соседей, импортированные прежде на уровне модуля: значение — сейчас."""
    for name, (mod, attr) in names.items():
        setattr(module, name, _resolve(mod, attr))


def late(module: ModuleType, names: dict[str, tuple[str, str | None]]) -> None:
    """Имена соседей, импортированные прежде внутри функций: значение — при обращении."""
    for name, (mod, attr) in names.items():
        setattr(module, name, Late(mod, attr))


def mixin(name: str, module: ModuleType, doc: str = "", *, methods: tuple[str, ...] = (),
          statics: tuple[str, ...] = (), classmethods: tuple[str, ...] = (), props: tuple[str, ...] = (),
          consts: tuple[str, ...] = (), bases: tuple[type, ...] = ()) -> type:
    """Прежний класс-примесь из функций и констант модуля агента. `bases` — части, которые
    прежний класс наследовал (в том же порядке): голая примесь получает их, как прежде."""
    ns: dict[str, Any] = {"__doc__": doc or None, "__module__": module.__name__}
    for n in methods:
        ns[n] = getattr(module, n)
    for n in statics:
        ns[n] = staticmethod(getattr(module, n))
    for n in classmethods:
        ns[n] = classmethod(getattr(module, n))
    for n in props:
        ns[n] = property(getattr(module, n))
    for n in consts:
        ns[n] = getattr(module, n)
    return type(name, bases, ns)
