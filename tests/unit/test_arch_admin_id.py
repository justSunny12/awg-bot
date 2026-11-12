"""Сторож: обращений к `config.ADMIN_ID` в продукте не становится больше.

Администратор — участник с ролью и привязками, а не одно число из окружения:
второй аккаунт администратора и смена аккаунта невозможны, пока «это
администратор» решается равенством `config.ADMIN_ID`. Переходное число остаётся
только там, где прежний код ещё не переведён на вопрос «кто это» у прав доступа;
новое место с ним — шаг назад.

Потолок только опускается: перевёл места — опусти число здесь же. Обратная
сторона не закрыта намеренно: параллельные порции снимают обращения независимо,
и сторож, требующий точного числа, ронял бы каждую из них до слияния.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
# Обращений `config.ADMIN_ID` в awgbot/ — только вниз. Одно место добавилось законно:
# шаг перехода схемы (`SchemaMixin.migrate_schema`) делает администратора установки
# участником с ролью — до шага другого источника, кроме окружения, у установки нет.
CEILING = 157                                           # обращений `config.ADMIN_ID` в awgbot/ — только вниз
USE = re.compile(r"\bconfig\.ADMIN_ID\b")


def _uses() -> dict[str, int]:
    out = {}
    for path in sorted((ROOT / "awgbot").rglob("*.py")):
        n = len(USE.findall(path.read_text(encoding="utf-8")))
        if n:
            out[str(path.relative_to(ROOT))] = n
    return out


def test_the_number_of_admin_id_uses_does_not_grow():
    uses = _uses()
    total = sum(uses.values())
    top = ", ".join(f"{p} ({n})" for p, n in sorted(uses.items(), key=lambda kv: -kv[1])[:5])
    assert total <= CEILING, (f"обращений к config.ADMIN_ID стало {total} при потолке {CEILING} — «это администратор» "
                              f"спрашивается у прав доступа, а не сравнением с числом; больше всего: {top}")


# Тела резерва переезжают в агент текстом как есть: число администратора они пока спрашивают, как
# спрашивали. Потолок по каталогу — только вниз; уйдёт, когда пара назовёт администратора описателем.
TRANSFERRED = {"awgbot/agent/reserve/": 35, "awgbot/agent/channels/telegram/": 0,
               "awgbot/agent/gw/reserve/": 2, "awgbot/agent/backups/merge/": 3}


def test_the_new_parts_do_not_read_the_admin_id_at_all():
    """Ядро агента, его модули и договоры, провод и core администратора числом не знают."""
    new = [p for p in _uses() if p.startswith(("awgbot/agent/", "awgbot/proto/", "awgbot/core/", "awgbot/render/"))
           and not p.startswith(tuple(TRANSFERRED))]
    assert new == [], new


@pytest.mark.parametrize("folder", sorted(TRANSFERRED))
def test_the_transferred_bodies_read_the_admin_id_no_more_than_before(folder):
    total = sum(n for p, n in _uses().items() if p.startswith(folder))
    assert total <= TRANSFERRED[folder], (
        f"в {folder} обращений к config.ADMIN_ID стало {total} при потолке {TRANSFERRED[folder]} — только вниз: "
        "перенос текст тел не меняет, новое спрашивает идентичность")
