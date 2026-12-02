"""Слова каркаса бота — те же, что у выпущенного бота.

Перенесённые слова сверяются с исходником тега `v4.2.0` (константы и литералы своих мест: ответ на
устаревшую кнопку и снятое действие раздела, внутренняя ошибка, подписи хвостов, отмены и «скрыть», описание
команды меню) —
читаются из тега, а не цитируются. Всплывашки каркаса не длиннее предела Telegram.

Цена ошибки: после обновления та же кнопка подписана иначе, чем в прежних сообщениях чата; длинная
всплывашка Telegram отвергает, и нажатие остаётся без ответа.
"""
from __future__ import annotations

import ast
import subprocess
from functools import cache

import pytest

from awgbot.render import chat
from awgbot.render.textfmt.atoms import TOAST_MAX
from tests5.kit.arch import CYRILLIC, ROOT

TAG = "v4.2.0"


@cache
def _tag_tree(path: str) -> ast.Module:
    done = subprocess.run(["git", "show", f"{TAG}:{path}"], cwd=ROOT, capture_output=True, text=True,
                          timeout=10, check=False)
    if done.returncode != 0:
        pytest.skip(f"нет исходника тега {TAG}: {path}")
    return ast.parse(done.stdout)


def _const(path: str, name: str) -> str:
    for node in _tag_tree(path).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            assert isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
            return node.value.value
    raise AssertionError(f"{path}: нет {name}")


def _func(path: str, name: str) -> ast.AST:
    for node in ast.walk(_tag_tree(path)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    raise AssertionError(f"{path}: нет {name}")


def _words_in(path: str, name: str) -> list[str]:
    """Литералы с кириллицей в теле функции тега, кроме докстроки и вызовов журнала."""
    fn = _func(path, name)
    assert isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef))
    body = fn.body[1:] if isinstance(fn.body[0], ast.Expr) else fn.body
    logged = {id(n) for st in body for c in ast.walk(st)
              if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
              and isinstance(c.func.value, ast.Name) and c.func.value.id == "log"
              for n in ast.walk(c)}
    return [n.value for st in body for n in ast.walk(st)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and CYRILLIC.search(n.value)
            and id(n) not in logged]


@pytest.mark.parametrize("ours, path, name", [
    ("STALE_MENU", "awgbot/bot/handlers/stale.py", "STALE_BUTTON"),
    ("INTERNAL", "awgbot/bot/errors.py", "INTERNAL"),
    ("BACK", "awgbot/bot/ui.py", "BACK_LABEL"),
    ("TO_MENU", "awgbot/bot/ui.py", "MENU_LABEL"),
    ("CANCEL", "awgbot/bot/keyboards/common.py", "BTN_CANCEL"),
])
def test_named_words_are_the_release_words(ours, path, name):
    assert getattr(chat, ours) == _const(path, name)


def test_the_stale_action_words_are_the_release_toast():
    for node in _tag_tree("awgbot/util/textfmt/atoms.py").body:
        if isinstance(node, ast.ClassDef) and node.name == "Toast":
            found = [st.value.value for st in node.body if isinstance(st, ast.Assign)
                     and any(isinstance(t, ast.Name) and t.id == "stale" for t in st.targets)
                     and isinstance(st.value, ast.Constant)]
            assert found == [chat.STALE]
            return
    raise AssertionError("в теге нет Toast")


@pytest.mark.parametrize("ours, path, name", [
    ("HIDE", "awgbot/bot/keyboards/common.py", "hide_only"),
    ("HIDE", "awgbot/bot/keyboards/common.py", "append_hide_row"),
    ("CONFIRM_CANCEL", "awgbot/bot/keyboards/common.py", "confirm"),
    ("MENU_COMMAND", "awgbot/runtime/main/startup.py", "_menu_command"),
])
def test_inline_words_are_the_release_words(ours, path, name):
    """Слово, стоявшее литералом в теле функции тега, — единственное слово для человека в ней."""
    assert _words_in(path, name) == [getattr(chat, ours)]


TOASTS = ("STALE_MENU", "STALE", "INTERNAL", "DENIED", "HOST_SILENT", "HOST_BUSY", "TIMED_OUT", "INTERRUPTED",
          "AGENT_SILENT", "SHOWN_ONCE")


@pytest.mark.parametrize("name", TOASTS)
def test_toast_words_fit_the_telegram_limit(name):
    word = getattr(chat, name)
    assert word and len(word.encode("utf-16-le")) // 2 <= TOAST_MAX


@pytest.mark.parametrize("name", TOASTS)
def test_refusal_words_start_with_a_capital_and_have_no_markup(name):
    """Слово годится и во всплывашку как есть, и в строку «⚠️ …» без экранирования."""
    word = getattr(chat, name)
    assert word[0].isupper() and not set(word) & set("<>&")
    assert not word.endswith("."), "всплывашки и строки итога — без точки в конце"


def test_words_are_distinct():
    """Разные исходы — разными словами: человек различает «нельзя», «не ответила» и «неизвестно»."""
    words = [getattr(chat, n) for n in TOASTS]
    assert len(set(words)) == len(words)
