"""Сторож причин отказов провода: причина — кодовое слово, а не фраза.

В `awgbot/proto/**/*.py` значение ключа `"why"` в словарных литералах (данные
`ApiError`) и аргумент `why` функции `invalid(…)` — строковый литерал вида
`[a-z][a-z0-9_]*` или имя переменной. Кириллица, пробел, f-строка, склейка —
провал.

Цена ошибки: причина уходит по проводу в другую часть и в журнал; фраза в ней
— это текст для человека, который провод выдаёт вместо клиента: язык и
формулировку не поменять без новой версии провода, клиент не может разобрать
причину и выбрать реакцию, а сторож терминов и вычитка таких строк не видят.
Текст для человека рисует клиент по кодовому слову.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from tests.archkit import PKG, ROOT

pytestmark = pytest.mark.unit

WORD = re.compile(r"[a-z][a-z0-9_]*")
RULE = "причина отказа — кодовое слово [a-z][a-z0-9_]*, текст для человека рисует клиент"


def _bad_value(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return None if WORD.fullmatch(node.value) else repr(node.value)
    return ast.unparse(node)


def bad_reasons(src: str) -> list[str]:
    """«строка: значение» каждой причины не по правилу."""
    out = []
    for node in ast.walk(ast.parse(src)):
        values: list[ast.expr] = []
        if isinstance(node, ast.Dict):
            values = [v for k, v in zip(node.keys, node.values)
                      if isinstance(k, ast.Constant) and k.value == "why"]
        elif isinstance(node, ast.Call):
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
            if name == "invalid":
                if len(node.args) > 1:
                    values.append(node.args[1])
                values += [k.value for k in node.keywords if k.arg == "why"]
        for v in values:
            bad = _bad_value(v)
            if bad is not None:
                out.append(f"{v.lineno}: {bad}")
    return out


def _proto() -> list[Path]:
    return [p for p in sorted((PKG / "proto").rglob("*.py")) if "__pycache__" not in p.parts]


def test_every_refusal_reason_in_proto_is_a_code_word():
    bad = [f"{p.relative_to(ROOT)}:{hit}" for p in _proto() for hit in bad_reasons(p.read_text(encoding="utf-8"))]
    assert not bad, f"{RULE}:\n" + "\n".join(bad)


def test_the_scan_has_something_to_check():
    """Сторож не пуст: причины в proto находятся (иначе он зелёный по пустоте)."""
    src = "\n".join(p.read_text(encoding="utf-8") for p in _proto())
    assert src.count('"why"') >= 5 and "invalid(" in src


@pytest.mark.parametrize("line, bad", [
    ('raise ApiError("frame", {"why": "meta_extra"})', False),
    ('raise ApiError("frame", {"why": why})', False),
    ('raise invalid(path, "not_listed")', False),
    ('raise invalid(path, why="type", want="str")', False),
    ('raise ApiError("frame", {"why": "params — объект"})', True),
    ('raise ApiError("frame", {"why": "no such fd"})', True),
    ('raise ApiError("frame", {"why": "Meta"})', True),
    ('raise ApiError("frame", {"why": f"fd_{n}"})', True),
    ('raise ApiError("frame", {"why": "fd_" + str(n)})', True),
    ('raise ApiError("frame", {**data, "why": "нет поля"})', True),
    ('raise invalid(path, "нужен объект")', True),
    ('raise invalid(path, why=f"type {name}")', True),
    ('x = {"path": "$", "want": "нужен объект"}', False),
])
def test_the_guard_catches_phrases_and_spares_code_words(line, bad):
    """Сторож сторожа: кириллица, пробел, заглавные, f-строка и склейка ловятся;
    кодовое слово, имя переменной и другие ключи — нет."""
    assert bool(bad_reasons(line + "\n")) is bad, (line, bad_reasons(line + "\n"))
