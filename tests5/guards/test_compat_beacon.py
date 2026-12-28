"""Маяк совместимости `awgbot/core/compat.py` — только константы.

Маяк читают построчно (`sed`, выражение `^ИМЯ *= *…`) скрипты поставки и скрипты уже
установленных версий, не импортируя файл. Всё, что сверх строк-констант, там только
разойдётся с кодом: значение, собранное выражением или импортом, скрипт не прочтёт, и
обновление пройдёт мимо линии или шага схемы.

Значения сверяются в других местах: `COMPAT_FLOOR` маяка с линией выпуска — инструментом
выпуска (`tests5/scripts/release/test_release_meta.py`), `SCHEMA_STEP` с номером схемы
кода — чтением настоящего маяка скриптом обновления
(`tests5/scripts/update/test_update_schema_step.py`).
"""
from __future__ import annotations

import ast
import re

import pytest

from tests5.kit.arch import ROOT, parsed

pytestmark = pytest.mark.unit

BEACON = ROOT / "awgbot" / "core" / "compat.py"
NAMES = ("COMPAT_FLOOR", "UPDATE_FROM", "SCHEMA_STEP", "UI_KIND")


def problems(src: str) -> list[str]:
    """Что в тексте маяка сверх описания и строк-констант `NAMES` по одной на строке."""
    tree = parsed(src)
    body = list(tree.body)
    out = []
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
        body = body[1:]
    names = []
    for node in body:
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)):
            out.append(f"строка {node.lineno}: не константа ({type(node).__name__})")
            continue
        names.append(node.targets[0].id)
        if not (isinstance(node.value, ast.Constant) and isinstance(node.value.value, (str, int))
                and not isinstance(node.value.value, bool)):
            out.append(f"строка {node.lineno}: {node.targets[0].id} — не литерал, скрипт его не прочтёт")
        elif node.lineno != node.end_lineno:
            out.append(f"строка {node.lineno}: {node.targets[0].id} — на нескольких строках")
    if names != list(NAMES):
        out.append(f"константы {names} вместо {list(NAMES)}")
    return out


def test_the_beacon_holds_only_constants():
    assert problems(BEACON.read_text(encoding="utf-8")) == []


def test_a_planted_import_or_expression_is_caught():
    """Сторож сторожа: импорт, выражение и лишнее имя — находки."""
    assert problems('"""маяк"""\nimport os\nCOMPAT_FLOOR = "5.0.0"\nUPDATE_FROM = "4.2.0"\nSCHEMA_STEP = 1\n')
    assert problems('COMPAT_FLOOR = LINE\nUPDATE_FROM = "4.2.0"\nSCHEMA_STEP = 1\n')
    assert problems('COMPAT_FLOOR = "5.0.0"\nUPDATE_FROM = "4.2.0"\nSCHEMA_STEP = 1 + 1\n')
    assert problems('COMPAT_FLOOR = "5.0.0"\nUPDATE_FROM = "4.2.0"\nSCHEMA_STEP = 1\nX = 2\n')


def test_a_clean_beacon_passes():
    assert problems('"""маяк"""\nCOMPAT_FLOOR = "5.0.0"\nUPDATE_FROM = "4.2.0"\nSCHEMA_STEP = 1\n'
                    'UI_KIND = "awg-bot-ui/2"\n') == []


# ── вид хранилища бота ───────────────────────────────────────────────────────

_UI_SED = re.compile(r'^UI_KIND *= *"([A-Za-z0-9._/-]*)" *$')     # выражение sed ui_kind (install/lib/updver.sh)


def test_the_store_kind_line_parses_as_the_update_reads_it_and_equals_the_kind_of_the_bot_store():
    """Обновление решает по строке маяка, нужен ли снимок данных и убрать ли хранилище бота с места:
    разойдись она с видом, который пишет и открывает бот, — новый бот не откроет хранилище, которое
    обновление оставило, или обновление снимет хранилище, которое бот открыл бы."""
    from awgbot.bot.store import schema
    text = BEACON.read_text(encoding="utf-8")
    got = [m.group(1) for ln in text.splitlines() if (m := _UI_SED.match(ln))]
    assert got == [schema.KIND], (got, schema.KIND)


# ── строка-замок для установщика выпуска 4.2.0 ───────────────────────────────

_LOCK_SED = re.compile(r'^UPDATE_FROM *= *"([0-9][0-9.]*)".*')     # выражение sed установщика 4.2.0


def test_the_lock_line_parses_as_the_old_installer_reads_it_and_equals_the_floor():
    """Установщик 4.2.0 читает строку из compat.py новой поставки своим sed и по ней
    отказывает установке ниже до остановки службы: строка обязана разбираться тем же
    выражением и равняться линии совместимости."""
    text = (ROOT / "awgbot" / "core" / "compat.py").read_text(encoding="utf-8")
    got = [m.group(1) for ln in text.splitlines() if (m := _LOCK_SED.match(ln))]
    floor = [m.group(1) for ln in text.splitlines() if (m := re.match(r'^COMPAT_FLOOR *= *"([0-9][0-9.]*)"', ln))]
    assert got == floor and len(got) == 1, (got, floor)


# докстрока договора линии называет строку маяка; читать её никто, кроме маяка, не вправе
_LOCK_MENTIONS = {"awgbot/core/compat.py", "awgbot/proto/release.py"}


def test_nobody_but_the_beacon_names_the_lock_line():
    """Скрипты и код 5.x строку не читают: её имя вне маяка — чтение, которое ожило бы
    на пороге, известном только установщику 4.2.0."""
    files = [ROOT / "awg-bot.sh", *(ROOT / "install").rglob("*"), *(ROOT / "tools").rglob("*"),
             *(ROOT / "awgbot").rglob("*")]
    seen = sorted(str(p.relative_to(ROOT)) for p in files
                  if p.is_file() and p.suffix in ("", ".sh", ".py", ".toml")
                  and "UPDATE_FROM" in p.read_text(encoding="utf-8", errors="replace"))
    assert set(seen) - _LOCK_MENTIONS == set(), seen
    assert "awgbot/core/compat.py" in seen
