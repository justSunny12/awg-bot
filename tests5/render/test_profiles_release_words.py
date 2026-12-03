"""Слова раздела профилей, перенесённые из выпущенного бота, — те же, что у тега `v4.2.0`, и собраны из одной
константы там, где ситуация одна (строка счёта паузы при выключенном потолке и пустом счёте — намеренно иная: её
нет), подсказки продления
бессрочной (из подписей кнопок «Изменить» и «Период»), слова устаревшей кнопки раздела и входа; частичное удаление
без имён — без пустого места в строке; строка ручной блокировки есть у каждой ручной причины договора.

Цена ошибки: строка выпущенного бота пропадает без решения; подсказка называет кнопку не той подписью, что на
экране; две равные строки одной ситуации расходятся при первой правке одной из них; ручная причина без строки на
карточке — блокировка не видна.
"""
from __future__ import annotations

import ast
import subprocess
from datetime import datetime, timedelta, timezone
from functools import cache
from typing import Any, get_args

import pytest

from awgbot.agent.blocks.model import ManualProfile
from awgbot.bot import errors
from awgbot.bot.handlers.admin.profiles import common
from awgbot.render import chat
from awgbot.render.clock import Clock
from awgbot.render.profiles import card as card_words
from awgbot.render.profiles import delete as delete_words
from awgbot.render.profiles import extend as extend_words
from awgbot.render.profiles import terms
from awgbot.render.textfmt.atoms import Toast
from tests5.kit.arch import ROOT

TAG = "v4.2.0"
PROFILES = "awgbot/bot/texts/admin/profiles.py"
TZ = timezone(timedelta(hours=5))
CLOCK = Clock(TZ, datetime(2026, 9, 15, 12, 0, tzinfo=TZ))


@cache
def _tag_tree(path: str) -> ast.Module:
    done = subprocess.run(["git", "show", f"{TAG}:{path}"], cwd=ROOT, capture_output=True, text=True,
                          timeout=10, check=False)
    if done.returncode != 0:
        pytest.skip(f"нет тега {TAG}")
    return ast.parse(done.stdout)


def _fn(name: str) -> ast.FunctionDef:
    return next(n for n in _tag_tree(PROFILES).body if isinstance(n, ast.FunctionDef) and n.name == name)


def _fill(js: Any, values: dict[str, int]) -> str:
    """Строка f-строки тега при значениях `values` её имён."""
    assert isinstance(js, ast.JoinedStr)
    return "".join(str(v.value) if isinstance(v, ast.Constant) else str(values[getattr(v.value, "id")])
                   for v in js.values)


@pytest.mark.parametrize("kind", ["month", "year"])
def test_an_empty_pause_count_without_a_cap_is_no_line_unlike_the_release(kind):
    """Намеренное отличие от выпущенного: там пустой счёт без потолка — строка «… 0 из 0», здесь строки нет."""
    last = _fn("_pause_of").body[-1]
    assert isinstance(last, ast.Return)
    assert _fill(last.value, {"bal": 0, "cap": 0}) and card_words.pause_line(0, 0, kind) == ""


def test_the_hints_of_extending_an_endless_subscription_are_the_release_words_from_the_labels():
    toast = next(n.value.value for n in _tag_tree(PROFILES).body if isinstance(n, ast.Assign)
                 and isinstance(n.targets[0], ast.Name) and n.targets[0].id == "EXTEND_FOREVER_TOAST"
                 and isinstance(n.value, ast.Constant))
    line = next(n.right.value for n in ast.walk(_fn("extend_text")) if isinstance(n, ast.BinOp)
                and isinstance(n.right, ast.Constant) and isinstance(n.right.value, str))
    ours = extend_words.extend_text(CLOCK, "w", end=None, expired=False, left_s=0, debt_days=0, keep=True)
    assert extend_words.EXTEND_FOREVER_TOAST == toast
    assert "\n" + ours.split("\n", 1)[1] == line
    assert terms.EDIT in toast and terms.EDIT in line and terms.EDIT_PERIOD in line


def test_the_stale_words_of_the_section_and_of_the_entry_are_one_object():
    assert chat.STALE is Toast.stale
    assert errors._WORDS["stale"] is Toast.stale


@pytest.mark.parametrize("kept", [[], ["Ноутбук"], ["Ноутбук", "Телефон"]])
def test_a_partial_delete_has_no_gap_and_no_empty_quotes(kept):
    text = delete_words.delete_partial("Ксюша", kept)
    assert "  " not in text and "«»" not in text


@pytest.mark.parametrize("reason", get_args(ManualProfile))
def test_every_manual_reason_of_the_contract_has_the_block_line(reason):
    assert card_words.manual_line(frozenset({reason}), common.MANUAL) != ""
    assert card_words.manual_line(frozenset({"paused"}), common.MANUAL) == ""
