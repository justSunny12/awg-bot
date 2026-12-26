"""fit.py — часть пакета textfmt (см. __init__): что помещается в строку на телефоне — ряд кнопок и путь экрана.

Кнопки ряда делят ширину поровну, и подпись шире своей доли телефон срезает с «…». Пределы сняты линейкой с телефона
(около 16 знаков при двух кнопках, 9 при трёх, 6 при четырёх), дальше — по той же прямой; ширина знака — в долях
кегля шрифта телефона. Те же числа у показа карты экранов: ряд, нарисованный там, бот переносит так же.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from typing import Final

PATH_MAX: Final = 37                    # знаков пути в строке: 37 телефон держит, 40 уже переносит
NAME_MAX: Final = 16                    # имя длиннее в пути режется
NAME_MIN: Final = 8                     # короче имя не режется, даже если путь переносится
_GLYPHS: Final = ((0.2, " "), (0.23, ".,·:"), (0.41, "‹›"), (0.45, "гтГ1"), (0.51, "звкхчэяёеауьс"),
                  (0.57, "абдийлнопрцъЕТ0"), (0.63, "23456789БВКЗРУЯ+«»…"), (0.73, "мфыАДИЛНОПСХЦЧЭ"),
                  (0.82, "жшщюФ—%"), (0.95, "МЖШЮ∞"))
_WIDTH: Final = {c: w for w, chars in _GLYPHS for c in chars} | {"\ufe0f": 0.0}   # признак вида значка ширины не имеет
_FIT: Final = {2: 8.7, 3: 5.1, 4: 3.55}


def _glyph(c: str) -> float:
    known = _WIDTH.get(c)
    if known is not None:
        return known
    if "\U0001f1e6" <= c <= "\U0001f1ff":                 # буква флага: значок — из двух
        return 0.62
    if ord(c) > 0x2190:                                   # значки
        return 1.25
    return 0.7 if c.isupper() else 0.57


def label_width(label: str) -> float:
    """Ширина подписи кнопки в долях кегля."""
    return sum(map(_glyph, label))


def label_fit(n: int) -> float:
    """Сколько ширины достаётся подписи в ряду из `n` кнопок; одна кнопка помещается всегда — ей предела нет."""
    return _FIT.get(n, 20.4 / n - 1.45)


def fits(labels: Sequence[str]) -> bool:
    """Ряд встаёт целиком: ни одна подпись не срезана."""
    return len(labels) < 2 or all(label_width(x) <= label_fit(len(labels)) for x in labels)


def split_row(labels: Sequence[str]) -> list[int]:
    """По сколько кнопок ставить в ряды: рядов как можно меньше, ни одна подпись не срезана; можно по-разному —
    поровну."""
    @cache
    def rest(i: int) -> tuple[int, ...]:
        if i == len(labels):
            return ()
        ways = [(n, *rest(i + n)) for n in range(len(labels) - i, 0, -1) if fits(labels[i:i + n])]
        return min(ways, key=lambda way: (len(way), max(way)))
    return list(rest(0))


# ── путь ─────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Step:
    """Шаг пути: подпись простым текстом и данные нажатия (у последнего шага их нет). `subject` — предмет: имя
    профиля, устройства, шлюза."""
    label: str
    data: str = ""
    subject: bool = False


def shorten(name: str, most: int = NAME_MAX) -> str:
    return name if len(name) <= most else name[:most - 1] + "…"


def _line_width(line: Sequence[Step | None], tail: str) -> int:
    return sum(3 + (1 if s is None else len(s.label)) for s in line) - 3 + (3 + len(tail) if tail else 0)


def fold_tail(steps: Sequence[Step], count: str, page: str) -> str:
    """Хвост пути: счётчик и страница через « · »; вместе в строку не встают — одна страница: счётчик есть и там,
    откуда пришли, а без номера страницы листают вслепую. Не встаёт и она — одними числами: «2/7»."""
    def stands(tail: str) -> bool:
        return _line_width(_folded(steps, tail), tail) <= PATH_MAX      # имя ради счётчика не режется

    both = " · ".join(filter(None, (count, page)))
    if not page or stands(both):
        return both
    return page if stands(page) else "/".join(re.findall(r"\d+", page))


def _folded(steps: Sequence[Step], tail: str) -> list[Step | None]:
    """Шаги, которые встают в строку вместе с `tail`. Не встают — уходит корень раздела (он отмечен в панели), за ним
    прочие меню от начала; главная, ближайший предмет и последний шаг остаются всегда. Убранное подряд — один
    `None` («…»). Имена предметов — уже укороченные."""
    shown = [Step(shorten(s.label), s.data, True) if s.subject else s for s in steps]
    last = len(shown) - 1
    near = max((i for i in range(1, last) if shown[i].subject), default=0)
    gone: set[int] = set()

    def line() -> list[Step | None]:
        return [None if i in gone else s for i, s in enumerate(shown) if i not in gone or i - 1 not in gone]

    for i in range(1, last):
        if _line_width(line(), tail) <= PATH_MAX:
            break
        if i != near:
            gone.add(i)
    return line()


def fold_path(steps: Sequence[Step], tail: str = "") -> list[Step | None]:
    """`_folded`; всё равно не встаёт — имя последнего шага режется под остаток."""
    line = _folded(steps, tail)
    here, over = line[-1], _line_width(line, tail) - PATH_MAX
    if over > 0 and here is not None and here.subject:
        line[-1] = Step(shorten(here.label, max(NAME_MIN, len(here.label) - over)), here.data, True)
    return line


__all__ = ["NAME_MAX", "NAME_MIN", "PATH_MAX", "Step", "fits", "fold_path", "fold_tail", "label_fit", "label_width", "shorten", "split_row"]
