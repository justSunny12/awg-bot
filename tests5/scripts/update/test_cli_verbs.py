"""Команды человека у awg-bot.sh — закрытый перечень.

Терминал — установка, снятие, обновление с возвратом версии и единицы аварийных
команд на случай, когда бот недоступен; управление — в боте. Новая команда в
разборе глагола — новый интерфейс, о котором бот не знает: появиться она может
только вместе с правкой перечня здесь. Служебные глаголы (`__…`) зовут юниты и
сам скрипт — их перечень не судит.
"""
from __future__ import annotations

import re

import pytest

from tests5.kit.shell import SCRIPT
from tests5.scripts.update.test_cli_script import _extract_func

HUMAN = frozenset({"reconfigure", "uninstall", "update", "rollback", "status", "admin", "firewall", "repair",
                   "first-device", "gw-kit", "restore"})
HELP = frozenset({"-h", "--help", "help", '""'})     # справка, а не команда


@pytest.fixture(scope="module")
def text() -> str:
    return SCRIPT.read_text(encoding="utf-8")


def _labels(text: str) -> set[str]:
    """Метки верхнего разбора глагола: `case "$VERB" in` … `esac` в первой колонке."""
    m = re.search(r'^case "\$VERB" in\n(.*?)^esac$', text, re.S | re.M)
    assert m, "разбор глагола не найден — тест устарел"
    out: set[str] = set()
    for label in re.findall(r"^ {4}([^\s#][^)]*)\)", m.group(1), re.M):
        out |= {part.strip() for part in label.split("|")}
    assert out, "метки разбора не разобраны — тест устарел"
    return out


def test_the_verb_dispatch_names_exactly_the_human_commands(text):
    labels = _labels(text)
    human = {v for v in labels if not v.startswith("__") and v not in HELP and v != "*"}
    assert human == HUMAN, f"сверх перечня — {sorted(human - HUMAN)}; пропали — {sorted(HUMAN - human)}"
    assert "*" in labels, "неизвестная команда должна уходить в отказ"


def test_the_usage_names_every_command_and_nothing_else(text):
    usage = _extract_func(text, "usage")
    named = set(re.findall(r"^\s+awg-bot ([a-z][a-z-]*)", usage, re.M))
    assert named == HUMAN, f"сверх перечня — {sorted(named - HUMAN)}; не названы — {sorted(HUMAN - named)}"


def test_admin_has_only_the_code_subcommand(text):
    usage = _extract_func(text, "usage")
    assert re.findall(r"^\s+awg-bot admin (\S+)", usage, re.M) == ["code"]
