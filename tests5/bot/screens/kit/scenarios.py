"""Сценарии стенда: модули `tests5/bot/screens/test_*.py` с перечнем снимков `SHOTS` находятся сами — новый раздел
общего перечня не правит. Рядом с `SHOTS` модуль объявляет своё расхождение с набором экранов 4.2.0: `ADDED` — id
экранов, которых в 4.2.0 не было, `REMOVED` — id экранов 4.2.0, которых больше нет (с причиной в комментарии).
"""
from __future__ import annotations

import ast
import functools
import importlib
import pathlib
from types import ModuleType

from .catalog import HERE

NAME = "SHOTS"
PACKAGE = "tests5.bot.screens"


def declares(source: str) -> bool:
    """Модуль объявляет перечень снимков: имя присвоено на верхнем уровне. По тексту — чтобы не загружать модули,
    которые сами спрашивают перечень сценариев."""
    for node in ast.parse(source).body:
        names = (node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign)
                 else [])
        if any(isinstance(n, ast.Name) and n.id == NAME for n in names):
            return True
    return False


def found(folder: pathlib.Path = HERE) -> list[str]:
    """Имена модулей сценариев каталога."""
    return [p.stem for p in sorted(folder.glob("test_*.py")) if declares(p.read_text(encoding="utf-8"))]


@functools.cache
def modules() -> tuple[ModuleType, ...]:
    return tuple(importlib.import_module(f"{PACKAGE}.{name}") for name in found())


def _union(attr: str) -> set[str]:
    out: set[str] = set()
    for m in modules():
        mine = set(getattr(m, attr, ()))
        assert not out & mine, f"{attr}: {sorted(out & mine)} объявлены двумя модулями"
        out |= mine
    return out


def covered() -> set[str]:
    """id эталонов под сценарием; один снимок в двух модулях — ошибка: они сравнивали бы один эталон дважды."""
    ids = [s.id for m in modules() for s in getattr(m, NAME)]
    twice = sorted({i for i in ids if ids.count(i) > 1})
    assert not twice, f"снимки повторены: {twice}"
    return set(ids)


def added() -> set[str]:
    return _union("ADDED")


def removed() -> set[str]:
    return _union("REMOVED")


__all__ = ["added", "covered", "declares", "found", "modules", "removed"]
