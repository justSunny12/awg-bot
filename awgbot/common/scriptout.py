"""scriptout.py — как читается вывод скрипта поставки: одно место на все части.

Скрипты (`install/*.sh`) говорят с тем, кто их запустил, строками трёх видов:
«ОШИБКА: …» — причина отказа (может стоять с отступом), «ВНИМАНИЕ: …» —
предупреждение при удавшемся прогоне, «имя: слово» — итог режима (`link:
restarted`, `uplink: refused`). Слово итога служба хоста отдаёт полем
(`Script.how`) — по нему и решают. Здесь — только выбор строки, которую
показать человеку или положить в журнал: начала строк названы один раз,
фасады и модули их у себя не повторяют, и правка слова в скрипте ломает
тест этого файла, а не молча меняет, что видит человек.

Только стандартная библиотека.
"""
from __future__ import annotations

from typing import Final

ERROR: Final = "ОШИБКА"           # начало строки-причины отказа
WARNING: Final = "ВНИМАНИЕ"       # начало строки-предупреждения


def error_line(out: str) -> str:
    """Последняя строка «ОШИБКА…» вывода (без отступа); нет её — пусто."""
    for ln in reversed((out or "").splitlines()):
        if ln.strip().startswith(ERROR):
            return ln.strip()
    return ""


def said(out: str, outcome: str) -> str:
    """Что скрипт сказал об отказе: последняя строка «ОШИБКА…», иначе последняя
    непустая строка, кроме строк итога «<outcome>: …»; сказать нечего — пусто."""
    found = error_line(out)
    if found:
        return found
    rest = [ln.strip() for ln in (out or "").splitlines() if ln.strip() and not ln.strip().startswith(f"{outcome}: ")]
    return rest[-1] if rest else ""


def is_warning(line: str) -> bool:
    """Строка — предупреждение скрипта (с начала строки, как их пишет скрипт)."""
    return line.startswith(WARNING)
