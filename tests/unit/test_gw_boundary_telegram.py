"""Сторож-потолок: строк со словом «telegram» в модулях слотов, маршрутизации и
шлюза агента не становится больше.

Слоты, маршрутизация и шлюз — логика, которой всё равно, есть ли у шлюза бот:
шлюз без бота — вариант установки, а не урезанный режим. Тела, перенесённые из
прежнего слоя как есть, ещё знают о Telegram (имя бота шлюза, токен, кому слать
уведомление); новое такое место — шаг назад. Потолок по каждому каталогу идёт
только вниз; считается каждая строка файла `*.py`, где слово встречается в любом
регистре (код, комментарий, описание — всё равно знание).

Цена ошибки: модуль, снова завязанный на Telegram, ломает шлюз без бота
(агент ждёт токен, которого нет) и тянет адаптер туда, где должен быть
описатель идентичности.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from tests.archkit import PKG

pytestmark = pytest.mark.unit

AGENT = PKG / "agent"
# каталог модуля агента → потолок строк со словом; только вниз
# gw: новая форма канала назвала на шлюзе раздел бота и привязки администратора — строки о них (в основном
# пояснения) подняли счёт с 24; сторона резерва на шлюзе переехала телом как есть (`gw/reserve`: уведомления
# шлюза и голос о сервере называют канал) — ещё пять строк; дальше — только вниз
CEILINGS = {"slots": 13, "routing": 2, "gw": 40}


def lines_with_word(root: Path) -> dict[str, int]:
    """Файл → число строк со словом «telegram» без учёта регистра."""
    out: dict[str, int] = {}
    for path in sorted(root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        n = sum("telegram" in line.lower() for line in path.read_text(encoding="utf-8").splitlines())
        if n:
            out[path.relative_to(root.parent).as_posix()] = n
    return out


@pytest.mark.parametrize("module", sorted(CEILINGS))
def test_telegram_lines_in_the_module_do_not_grow(module):
    root = AGENT / module
    assert root.is_dir() and any(root.rglob("*.py")), f"каталога модуля нет: {root}"
    found = lines_with_word(root)
    total = sum(found.values())
    assert total <= CEILINGS[module], (
        f"строк со словом telegram в agent/{module}: {total} при потолке {CEILINGS[module]} — только вниз; "
        f"Telegram — адаптер бота, модулю нужен описатель идентичности или событие: {found}")


def test_the_count_sees_any_case_once_per_line_and_only_python(tmp_path):
    root = tmp_path / "mod"
    (root / "sub").mkdir(parents=True)
    (root / "a.py").write_text("# Telegram и telegram в одной строке\nx = 1\nTELEGRAM_TOKEN = ''\n", encoding="utf-8")
    (root / "sub" / "b.py").write_text("from aiogram.exceptions import TelegramUnauthorizedError\n", encoding="utf-8")
    (root / "notes.txt").write_text("telegram\n", encoding="utf-8")
    assert lines_with_word(root) == {"mod/a.py": 2, "mod/sub/b.py": 1}
