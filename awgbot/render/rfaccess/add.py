"""add.py — слова ввода своих сайтов: приглашение слоем и что не принято — в нём же.

Человек вставляет списком, и молча взять половину нельзя: принятое видно на экране под слоем, а слой говорит, что не
принято и почему — поимённо, хвост дверью в снимок всех отказов, — и что не поместилось. Когда заработает — постоянное
пояснение списка (`sites`).
"""
from __future__ import annotations

from typing import Final, Mapping, Sequence

from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import fail
from awgbot.render.textfmt.base import _e
from awgbot.render.units import plural_ru

PROMPT: Final = (rich.para("➕ <b>Свои сайты</b>"),
                 rich.para("Пришли адреса через пробел, запятую или с новой строки, можно ссылками. Добавляй те, что пишут "
                           "«вы не из России»"))
REFUSED: Final = "Не добавлено:"
NOTHING: Final = "Не нашёл в сообщении ни одного адреса"
SNAP_TITLE: Final = "⚠️ Не добавлено"
SHOWN: Final = 5                         # отказов поимённо
ADDED_CUT: Final = 60
REFUSED_CUT: Final = 40

# код отказа записи (`routing.model.DomainWhy`) → слова; образец адреса после «вида» — моноширинным
WHY: Final[Mapping[str, str]] = {
    "format": "нужен адрес вида <code>sberbank.ru</code>",
    "ip": "это IP-адрес, а нужен домен",
    "duplicate": "уже в списке",
    "reserved": "этот домен добавлять нельзя",
    "too_long": "слишком длинное имя",
    "empty": "пусто",
    "idna": "не удалось разобрать имя",
    "chars": "недопустимые символы в имени",
    "zone": "зона не может быть числом",
}


def _short(entry: str, limit: int) -> str:
    return entry if len(entry) <= limit else entry[:limit - 1] + "…"


def snap_rows(rows: Sequence[tuple[str, str]]) -> list[str]:
    """Строки снимка всех отказов: «`адрес` — причина»."""
    return [f"<code>{_e(_short(entry, ADDED_CUT))}</code> — {WHY[why]}" for entry, why in rows]


def refused(rows: Sequence[tuple[str, str]], over_limit: int, limit: int, more: str) -> tuple[str, tuple[str, ...]]:
    """(отказ строкой, блоки под ним) — почему ввод закрывать рано: не принятое — поимённо, до `SHOWN`, прочее — `more`
    (слово-дверь в снимок всех отказов, пусто — счётом); не поместилось в список. Всё принято — пусто."""
    crowd = (f"Не поместилось: {over_limit} — в списке максимум {limit} {plural_ru(limit, 'адрес', 'адреса', 'адресов')}"
             if over_limit else "")
    if not rows:
        return crowd, ()
    lines = [f"• <code>{_e(_short(entry, REFUSED_CUT))}</code> — {WHY[why]}" for entry, why in rows[:SHOWN]]
    if len(rows) > SHOWN:
        lines.append(f"• {more or rest(len(rows))}")
    return REFUSED, (rich.para(*lines), *([rich.para(fail(crowd))] if crowd else []))


def rest(n: int) -> str:
    """Подпись двери в снимок: «и ещё 35»."""
    return f"и ещё {n - SHOWN}"


__all__ = ["ADDED_CUT", "NOTHING", "PROMPT", "REFUSED", "REFUSED_CUT", "SHOWN", "SNAP_TITLE", "WHY", "refused", "rest", "snap_rows"]
