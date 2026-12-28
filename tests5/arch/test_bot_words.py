"""Сторож «слова бота — из `render`»: в коде бота нет строк для человека.

Слова, которые видит человек в чате, пишутся функциями `render` (там их ищет вычитка и там их
судят сторожа слов). В `awgbot/bot/**` строковый литерал с кириллицей бывает только докстрокой или
аргументом вызова журнала (`log.…`, `logger.…`); комментарии — не литералы и не судятся.

Цена ошибки: строка для человека, оставленная в обработчике, уходит мимо вычитки и правил текстов —
и при смене слова в `render` экран говорит по-старому.
"""
from __future__ import annotations

import ast
from pathlib import Path

from tests5.kit.arch import CYRILLIC, PKG, ROOT, parsed

LOG_NAMES = frozenset({"log", "_log", "logger", "_logger"})


def _docstrings(tree: ast.AST) -> set[int]:
    out: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) \
                    and isinstance(first.value.value, str):
                out.add(id(first.value))
    return out


def _log_args(tree: ast.AST) -> set[int]:
    """Узлы внутри аргументов вызова журнала: `log.info("…", …)`, `logger.warning(f"…")`."""
    out: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and isinstance(node.func.value, ast.Name) and node.func.value.id in LOG_NAMES:
            for a in (*node.args, *(k.value for k in node.keywords)):
                out |= {id(n) for n in ast.walk(a)}
    return out


def word_lines(src: str) -> list[int]:
    """Строки литералов с кириллицей вне докстрок и вызовов журнала."""
    tree = parsed(src)
    free = _docstrings(tree) | _log_args(tree)
    return sorted({n.lineno for n in ast.walk(tree)
                   if isinstance(n, ast.Constant) and isinstance(n.value, str)
                   and CYRILLIC.search(n.value) and id(n) not in free})


def _files() -> list[Path]:
    return [p for p in sorted((PKG / "bot").rglob("*.py")) if "__pycache__" not in p.parts]


def test_the_bot_holds_no_words_for_people():
    found = [f"{p.relative_to(ROOT).as_posix()}:{n}" for p in _files() for n in word_lines(p.read_text(encoding="utf-8"))]
    assert not found, "строка для человека в коде бота — допиши функцию в render:\n  " + "\n  ".join(found)


def test_the_walk_sees_the_bot_package():
    """Сторож не зелёный по пустоте: обход видит пакет бота."""
    assert (PKG / "bot" / "__init__.py") in _files()


def test_the_scan_catches_a_literal_and_spares_docstrings_logs_and_comments():
    """Сторож сторожа: литерал в теле функции, в аргументе ответа и в f-строке ловится; докстроки модуля,
    класса и функции, вызов журнала (и f-строка в нём), комментарий и латиница — нет."""
    src = ('"""Модуль бота."""\n'
           "import logging\n"
           "log = logging.getLogger(__name__)\n"
           "class Show:\n"
           '    """Показ."""\n'
           "    def edit(self, msg, n):\n"
           '        """Правит меню."""\n'
           "        # комментарий по-русски\n"
           '        log.info("меню не правится: %s", n)\n'
           '        log.warning(f"отказ {n} — молча")\n'
           '        text = "Кнопка устарела"\n'
           '        return msg.answer(f"Готово: {n}", cb="menu:main")\n')
    assert word_lines(src) == [11, 12]
    assert word_lines('def f():\n    print("Меню")\n') == [2], "вызов не журнала — не исключение"
    assert word_lines('"""Только докстрока."""\nX = "latin"\n') == []
