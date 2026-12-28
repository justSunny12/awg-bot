"""Кнопка экрана-диалога любого раздела бота берёт данные диалога только через «диалог жив?» (`awgbot/bot/dialog.py`):
обработчик нажатия (первый параметр — `cb`) не читает данные диалога сам — ни `state.get_data()`, ни
`notify.notify_on(...)`. Обработчики ввода текста и помощники без нажатия правилу не подлежат: ввод приходит только в
своём шаге диалога.

Цена ошибки: кнопка закрытого или чужого диалога действует по пустым данным — умолчание вместо того, что видел
человек; двойной тап повторяет действие.
"""
from __future__ import annotations

import ast
from pathlib import Path

from tests5.kit.arch import ROOT, parsed
from tests5.kit.arch.sections import ROLES, sections


def _reads(fn: ast.AsyncFunctionDef | ast.FunctionDef) -> list[int]:
    out = []
    for n in ast.walk(fn):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
            f = n.func
            if f.attr == "get_data" and isinstance(f.value, ast.Name) and f.value.id == "state":
                out.append(n.lineno)
            if f.attr == "notify_on" and isinstance(f.value, ast.Name) and f.value.id == "notify":
                out.append(n.lineno)
    return out


def bare_reads(root: Path) -> list[str]:
    out = []
    files = sorted(f for s in sections(root) for f in s.packs["h"].glob("*.py"))
    for f in files:
        for fn in ast.walk(parsed(f.read_text())):
            if not isinstance(fn, (ast.AsyncFunctionDef, ast.FunctionDef)):
                continue
            args = fn.args.posonlyargs + fn.args.args
            if not args or args[0].arg != "cb":
                continue
            out += [f"{f.relative_to(root)}:{line}: {fn.name} читает диалог мимо «диалог жив?»" for line in _reads(fn)]
    return out


def test_a_button_of_any_section_reads_the_dialog_only_through_the_alive_check():
    assert bare_reads(ROOT) == []


def test_the_guard_sees_the_sections_of_every_role():
    seen = {(s.role, s.name) for s in sections(ROOT)}
    assert {("admin", "profiles"), ("admin", "devices"), ("client", "devices")} <= seen
    assert {("", "guide"), ("", "rfaccess")} <= seen, "раздел нескольких ролей сторожу не виден"
    assert {role for role, _ in seen} == {"", *ROLES}


def test_the_guard_sees_a_bare_read(tmp_path):
    (tmp_path / "awgbot/bot/handlers/admin/profiles").mkdir(parents=True)
    sec = tmp_path / "awgbot/bot/handlers/client/devices"
    sec.mkdir(parents=True)
    (sec / "x.py").write_text("async def on_x(cb, state):\n    return (await state.get_data()).get('notify')\n\n"
                              "async def on_y(cb, state):\n    return await notify.notify_on(state)\n\n"
                              "async def on_input(message, state):\n    return await state.get_data()\n")
    assert [line.split(": ")[1] for line in bare_reads(tmp_path)] == ["on_x читает диалог мимо «диалог жив?»",
                                                                      "on_y читает диалог мимо «диалог жив?»"]
