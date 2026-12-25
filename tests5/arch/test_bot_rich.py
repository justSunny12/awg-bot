"""Вид богатого сообщения отдаёт Telegram один модуль бота — `tg/rich.py`; обычное сообщение мимо общей отправки
(`tg/body.py`, `tg/send.py`) шлют только модули закрытого перечня `PLAIN`, каждый — по своей причине.

Цена ошибки: отправка мимо `tg/rich.py` теряет запрет подсветки — Telegram сам делает нажимаемыми адреса и порты в
тексте; экран, отправленный обычным сообщением в обход показа, — без пути и панели и вторым меню в чате.
"""
from __future__ import annotations

import ast
from collections.abc import Iterator

from tests5.kit.arch import ROOT

BOT = ROOT / "awgbot" / "bot"
HOME = "tg/rich.py"
WORDS = {"InputRichMessage", "send_rich_message", "answer_rich"}
SENDS = {"send_message", "edit_message_text", "edit_text", "reply", "answer_photo", "answer_document", "send_photo",
         "send_document", "send_media_group", "edit_message_media", "edit_message_caption", "edit_media", "edit_caption"}
PLAIN = {
    "errors.py": "отказ на ввод: ответ строкой, экран на месте",
    "handlers/code.py": "ответы незнакомцу: меню и панели у него нет",
    "issue.py": "ссылка и файл настроек: из богатого сообщения телефон текст не копирует",
    "lists/msgs/heal.py": "правка уже отправленного обычного сообщения",
    "media.py": "картинка с подписью",
    "restart.py": "«перезапущен» на месте прежнего текста",
    "show.py": "итог, когда экрана нет",
}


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


def _plain(tree: ast.Module) -> Iterator[int]:
    """Строки, где шлют или правят обычное сообщение. `answer` с текстом — и у нажатия (всплывашка): его узнаём по
    `show_alert` и по имени получателя."""
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        to, name = node.func.value, node.func.attr
        press = isinstance(to, ast.Name) and to.id in ("cb", "press") or any(k.arg == "show_alert" for k in node.keywords)
        if name in SENDS or name == "answer" and node.args and not press:
            yield node.lineno


def test_a_plain_message_goes_around_the_common_sending_only_where_it_is_named():
    seen = {rel for p in sorted(BOT.rglob("*.py")) if not (rel := str(p.relative_to(BOT))).startswith("tg/")
            and any(_plain(ast.parse(p.read_text(encoding="utf-8"))))}
    assert seen == set(PLAIN)


def test_the_guard_tells_a_message_from_a_toast():
    src = ("message.answer(x)\ncb.answer(x)\nevent.answer(x, show_alert=True)\nevent.answer()\nbot.send_message(7, x)\n"
           "bot.edit_message_text(text=x)\nm.answer_document(d)\n")
    assert sorted(_plain(ast.parse(src))) == [1, 5, 6, 7]
