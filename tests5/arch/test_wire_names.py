"""Сторож словаря провода: имя псевдонима из `proto/types.py` не объявляется заново в агенте.

Псевдоним словаря (`Count`, `Version`, `KeyPrint`, `BotToken`, `UiPrint`, …) — одно понятие с одним пределом и одной
формой. Своя копия под тем же именем в модуле (`Count = Annotated[int, Min(0)]`) — то же слово с другим смыслом или
пределом: договоры, которые зовут друг друга одной подписью, расходятся молча. Взять имя импортом можно, объявить
присваиванием верхнего уровня — нет.

Бот читает тот же словарь (`BotToken`, `Fd`) — ему одно имя с двумя смыслами так же вредно. Служба хоста
не сторожится: её `Version` (`core/update/model.py`) — свой тип с пределом номера архива выпуска, не форма провода
агента; агент этот тип по имени не берёт (поле `version` ответа службы хоста читает значением).
"""
from __future__ import annotations

import ast
from pathlib import Path
from typing import Annotated, NewType, get_origin

from awgbot.proto import types as wire
from tests5.kit.arch import ROOT, parsed

TREES = ("awgbot/agent", "awgbot/bot")


def names() -> frozenset[str]:
    """Псевдонимы словаря: `NewType` и `Annotated[…]` верхнего уровня `proto/types.py`."""
    out = set()
    for name, value in vars(wire).items():
        if name.startswith("_"):
            continue
        if isinstance(value, NewType) or get_origin(value) is Annotated:
            out.add(name)
    return frozenset(out)


def declared(source: str, taken: frozenset[str]) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for node in parsed(source).body:
        targets: list[ast.expr] = []
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        elif isinstance(node, ast.TypeAlias):
            targets = [node.name]
        for t in targets:
            if isinstance(t, ast.Name) and t.id in taken:
                found.append((node.lineno, t.id))
        if isinstance(node, ast.ClassDef) and node.name in taken:
            found.append((node.lineno, node.name))
    return found


def problems(root: Path) -> list[str]:
    taken = names()
    out = []
    for tree in TREES:
        for path in sorted((root / tree).rglob("*.py")):
            for line, name in declared(path.read_text(encoding="utf-8"), taken):
                out.append(f"{path.relative_to(root)}:{line}: {name} — псевдоним словаря провода объявлен заново")
    return out


def test_the_aliases_of_the_wire_vocabulary_are_not_declared_again():
    found = problems(ROOT)
    assert not found, "\n".join(found)


def test_the_vocabulary_holds_the_shared_forms():
    assert {"Count", "Version", "KeyPrint", "BotToken", "UiPrint", "Moment", "SysText"} <= names()


def test_the_guard_sees_a_local_copy_and_lets_an_import_pass():
    taken = names()
    assert declared("from typing import Annotated\nCount = Annotated[int, Min(0)]\n", taken) == [(2, "Count")]
    assert declared("Version: object = str\n", taken) == [(1, "Version")]
    assert declared("class KeyPrint(str):\n    pass\n", taken) == [(1, "KeyPrint")]
    assert declared("from awgbot.proto.types import Count as Count\nX = Count\n", taken) == []
