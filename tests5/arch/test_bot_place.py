"""Вкладку сообщения называет каркас, а не раздел: `message_thread_id` в пакете бота пишут только показ (и экраны с картинкой),
доставка и сам тип места; раздел берёт место готовым — из нажатия (`show.origin`) или из входящего (`Place.of`).

Цена ошибки: раздел, пославший сообщение по номеру чата, — его экран уходит в общую вкладку мимо той, где человек.
"""
from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

from tests5.kit.arch import ROOT

BOT = ROOT / "awgbot" / "bot"
WORD = "message_thread_id"
FRAME = {"place.py", "show.py", "media.py", "tg/send.py", "tg/rich.py", "tg/body.py", "tg/pictures.py"}
# разделы: обработчики и клавиатуры; `stale` — каркас: место нажатия без сообщения взять неоткуда, кроме человека
SECTIONS = "handlers"
FRAME_HANDLERS = {"handlers/stale.py"}


def _names(tree: ast.Module) -> Iterator[int]:
    """Строки, где назван номер вкладки: атрибутом, именем аргумента или строкой."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == WORD or isinstance(node, ast.Constant) and node.value == WORD:
            yield node.lineno
        elif isinstance(node, ast.keyword) and node.arg == WORD:
            yield node.value.lineno


def _past(tree: ast.Module) -> Iterator[int]:
    """Строки, где раздел собирает место сам или шлёт прямо ботом (`bot.send_…`), минуя показ и доставку."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if isinstance(f, ast.Name) and f.id == "Place":
            yield node.lineno
        elif isinstance(f, ast.Attribute) and f.attr.startswith("send_") and (
                isinstance(f.value, ast.Name) and f.value.id == "bot"
                or isinstance(f.value, ast.Attribute) and f.value.attr == "bot"):
            yield node.lineno


def _found(paths: list[Path], see) -> list[str]:
    return [f"{p.relative_to(BOT)}:{n}" for p in paths for n in see(ast.parse(p.read_text(encoding="utf-8")))]


def test_only_the_frame_names_the_tab():
    paths = sorted(BOT.rglob("*.py"))
    assert len(paths) > 100
    assert _found([p for p in paths if str(p.relative_to(BOT)) not in FRAME], _names) == []


def test_a_section_neither_builds_a_place_nor_sends_past_the_show():
    paths = [p for p in sorted((BOT / SECTIONS).rglob("*.py")) if str(p.relative_to(BOT)) not in FRAME_HANDLERS]
    assert len(paths) > 20
    assert _found(paths, _past) == []


def test_the_guards_see_what_they_forbid():
    src = 'm.message_thread_id\nf(message_thread_id=1)\ngetattr(m, "message_thread_id")\n'
    assert list(_names(ast.parse(src))) == [1, 2, 3]
    src = "Place(7)\nbot.send_message(7, 'x')\nmessage.bot.send_photo(7, p)\nPlace.of(m)\nshow.send_menu_to(bot, db, p)\n"
    assert list(_past(ast.parse(src))) == [1, 2, 3]
