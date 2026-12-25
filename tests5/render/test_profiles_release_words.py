"""Слова раздела профилей, перенесённые из выпущенного бота, — те же, что у тега `v4.2.0`, там, где ситуация осталась
(счёт паузы сверх потолка своего вида; строка счёта при выключенном потолке и пустом счёте — намеренно иная: её нет);
подсказка продления бессрочной называет строку «Период» карточки той же подписью, что в таблице; слова устаревшей
кнопки раздела и входа — один объект; отказ удаления без имён — без пустого места в строке; у каждой ручной причины
договора — строка блокировки.

Цена ошибки: строка выпущенного бота пропадает без решения; подсказка называет строку не той подписью, что на
экране; две равные строки одной ситуации расходятся при первой правке одной из них; ручная причина без строки на
карточке — блокировка не видна.
"""
from __future__ import annotations

import ast
import subprocess
from functools import cache
from typing import Any, get_args

import pytest

from awgbot.agent.blocks.model import ManualProfile
from awgbot.bot import errors
from awgbot.bot.handlers.admin.profiles import common
from awgbot.render import chat
from awgbot.render.profiles import card as card_words
from awgbot.render.profiles import delete as delete_words
from awgbot.render.profiles import extend as extend_words
from awgbot.render.profiles import terms
from awgbot.render.textfmt.atoms import Toast
from tests5.kit.arch import ROOT

TAG = "v4.2.0"
PROFILES = "awgbot/bot/texts/admin/profiles.py"


@cache
def _tag_tree(path: str) -> ast.Module:
    done = subprocess.run(["git", "show", f"{TAG}:{path}"], cwd=ROOT, capture_output=True, text=True,
                          timeout=10, check=False)
    if done.returncode != 0:
        pytest.skip(f"нет тега {TAG}")
    return ast.parse(done.stdout)


def _fn(name: str) -> ast.FunctionDef:
    return next(n for n in _tag_tree(PROFILES).body if isinstance(n, ast.FunctionDef) and n.name == name)


def _fill(js: Any, values: dict[str, Any]) -> str:
    """Строка f-строки тега при значениях `values` её имён."""
    assert isinstance(js, ast.JoinedStr)
    return "".join(str(v.value) if isinstance(v, ast.Constant) else str(values[getattr(v.value, "id")])
                   for v in js.values)


@pytest.mark.parametrize("kind", ["month", "year"])
def test_an_empty_pause_count_without_a_cap_is_no_line_unlike_the_release(kind):
    """Намеренное отличие от выпущенного: там пустой счёт без потолка — строка «… 0 из 0», здесь строки нет."""
    last = _fn("_pause_of").body[-1]
    assert isinstance(last, ast.Return)
    assert _fill(last.value, {"bal": 0, "cap": 0}) and card_words.pause_value(0, 0, kind, lifting=False) == ""


@pytest.mark.parametrize("kind", ["year", "month"])
@pytest.mark.parametrize("bal", [0, 4, 24, 30])
def test_the_pause_count_against_the_cap_is_the_release_line(kind, bal):
    """«Дней паузы | значение» в таблице — та же строка, что выпущенный бот писал одной строкой «подпись: значение»;
    счёт сверх потолка называет вид теми же словами. Намеренное отличие: подписка «ежемесячная», а не «месячная»."""
    fn = _fn("_pause_of")
    lines = [n.value for n in ast.walk(fn) if isinstance(n, ast.Return) and isinstance(n.value, ast.JoinedStr)]
    over = next(js for js in lines if any(isinstance(n, ast.Name) and n.id == "kind_ru" for n in ast.walk(js)))
    within = next(js for js in lines if js is not over)
    named = next(n for n in ast.walk(fn) if isinstance(n, ast.IfExp))
    assert isinstance(named.body, ast.Constant) and isinstance(named.orelse, ast.Constant)
    assert named.orelse.value == "месячной"
    kind_ru = named.body.value if kind == "year" else "ежемесячной"
    release = _fill(over if bal > 24 else within, {"bal": bal, "cap": 24, "kind_ru": kind_ru})
    assert release == f"{card_words.PAUSE}: {card_words.pause_value(bal, 24, kind, lifting=False)}"


def test_the_hint_of_extending_an_endless_subscription_names_the_period_row_of_the_card():
    """Кнопки «Изменить» больше нет: срок бессрочной задают в строке «Период» таблицы карточки — её подпись и названа."""
    assert terms.PERIOD in extend_words.EXTEND_FOREVER_TOAST
    table = card_words.terms(card_words.Verbs(extend="", period="", lift="", seats="", traffic="", rf=""), sub="",
                             period="p", pause="", seats="", traffic="", rf="", migration="")
    assert terms.PERIOD in table and extend_words.EXTEND_FOREVER_TOAST in extend_words.forever("w")


def test_the_stale_words_of_the_section_and_of_the_entry_are_one_object():
    assert chat.STALE is Toast.stale
    assert errors._WORDS["stale"] is Toast.stale


@pytest.mark.parametrize("kept", [[], ["Ноутбук"], ["Ноутбук", "Телефон"]])
def test_a_kept_profile_has_no_gap_and_no_empty_quotes(kept):
    text = delete_words.kept("Ксюша", kept)
    assert "  " not in text and "«»" not in text


@pytest.mark.parametrize("reason", get_args(ManualProfile))
def test_every_manual_reason_of_the_contract_has_the_block_line(reason):
    assert reason in common.MANUAL
    assert card_words.BLOCKED in card_words.closed_line(frozenset({reason}))
    assert card_words.BLOCKED not in card_words.closed_line(frozenset({"paused"}))
