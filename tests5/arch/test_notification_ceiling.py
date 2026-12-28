"""Сторож: уведомлений с готовым текстом (`Notification(…)`) в агенте нет.

Место агента, строящее уведомление с готовым текстом, — текст для человека там,
где должно быть событие. Считаются вызовы `Notification(…)` по разбору кода (имя
или атрибут), не строки в описаниях.

Цена ошибки: каждое такое место — ещё один текст, который придётся выковыривать
из модуля, и ещё одно уведомление, которое интерфейс не сможет показать по-своему.
"""
from __future__ import annotations

import ast
from pathlib import Path


from tests5.kit.arch import PKG, parsed


def calls(src: str) -> int:
    n = 0
    for node in ast.walk(parsed(src)):
        if isinstance(node, ast.Call):
            fn = node.func
            name = fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else ""
            n += name == "Notification"
    return n


def count(root: Path = PKG / "agent") -> dict[str, int]:
    out = {}
    for path in sorted(root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        got = calls(path.read_text(encoding="utf-8"))
        if got:
            out[path.relative_to(PKG.parent).as_posix()] = got
    return out


def test_the_agent_builds_no_notifications():
    found = count()
    assert found == {}, f"Notification(…) в агенте — место агента говорит событием, а не текстом в модуле: {found}"


def test_the_count_sees_a_name_and_an_attribute_and_skips_text():
    src = ('"""Notification(1, "x") в описании не считается"""\n'
           "from awgbot.agent.kernel import transit\n"
           "a = Notification(1, 'x')\n"
           "b = transit.Notification(1, text='y')\n"
           "c = 'Notification(2)'\n")
    assert calls(src) == 2


def test_the_count_walks_the_files_of_the_agent():
    """Сторож не зелёный по пустоте: обход видит сотни файлов агента."""
    files = [p for p in (PKG / "agent").rglob("*.py") if "__pycache__" not in p.parts]
    assert len(files) >= 500, f"файлов агента в обходе {len(files)} — сторож смотрит не туда"
