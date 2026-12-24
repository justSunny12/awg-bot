"""Вид богатого сообщения отдаёт Telegram один модуль бота — `tg/rich.py`.

Цена ошибки: отправка мимо него теряет запрет подсветки — Telegram сам делает нажимаемыми адреса и порты в тексте.
"""
from __future__ import annotations

import ast
from collections.abc import Iterator

from tests5.kit.arch import ROOT

BOT = ROOT / "awgbot" / "bot"
HOME = "tg/rich.py"
WORDS = {"InputRichMessage", "send_rich_message", "answer_rich"}


def _builds(tree: ast.Module) -> Iterator[int]:
    """Строки, где тело богатого сообщения собирают или шлют: именем, атрибутом, аргументом `rich_message=`."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in WORDS or isinstance(node, ast.Attribute) and node.attr in WORDS:
            yield node.lineno
        elif isinstance(node, ast.keyword) and node.arg == "rich_message":
            yield node.value.lineno


def test_only_one_module_gives_telegram_a_rich_body():
    seen = {str(p.relative_to(BOT)) for p in sorted(BOT.rglob("*.py"))
            if any(_builds(ast.parse(p.read_text(encoding="utf-8"))))}
    assert seen == {HOME}


def test_the_guard_sees_what_it_forbids():
    src = "InputRichMessage(html=x)\nbot.send_rich_message(7, y)\nbot.edit_message_text(rich_message=y)\nm.answer_rich(y)\nm.rich_message\n"
    assert sorted(_builds(ast.parse(src))) == [1, 2, 3, 4]
