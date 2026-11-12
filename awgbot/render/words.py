"""words.py — мелкие помощники слов, общие у шаблонов событий: экранирование
двумя прежними способами, дни словами, ссылка на сущность из поля-ссылки,
момент из поля.

Два экранирования — не небрежность: прежние тексты профилей и устройств
экранировали имя без кавычек (`esc`), тексты бота — с кавычками (`esc_q`).
Слова переезжают байт в байт, поэтому каждая функция слов берёт тот, которым
пользовалась прежде.
"""
from __future__ import annotations

import html
from datetime import datetime
from typing import Mapping, cast

from awgbot.render import moment
from awgbot.render.events import Shown, ref
from awgbot.render.units import plural_ru


def esc(s: object) -> str:
    """Имя в разметке: `&`, `<`, `>` — сущностями, кавычки как есть."""
    return html.escape(str(s), quote=False)


def esc_q(s: object) -> str:
    """Имя в разметке вместе с кавычками (так экранируют тексты бота)."""
    return html.escape(str(s))


def days(n: int) -> str:
    """«1 день», «3 дня», «14 дней»."""
    return f"{n} {plural_ru(n, 'день', 'дня', 'дней')}"


def name_of(value: object) -> str:
    """Имя из поля-ссылки `{id, name}` на момент события."""
    return str(value["name"]) if isinstance(value, Mapping) else ""


def link(kind: str, value: object, text: str) -> str:
    """Метка ссылки на сущность из поля-ссылки; `text` — уже размеченный текст."""
    ident = value["id"] if isinstance(value, Mapping) else 0
    return ref(kind, int(ident), text)


def num(s: Shown, name: str, default: int = 0) -> int:
    """Число из поля; необязательного поля нет — `default`."""
    value = s.get(name)
    return default if value is None else int(cast(int, value))


def items(s: Shown, name: str) -> list[object]:
    """Перечень из поля; необязательного поля нет — пусто."""
    value = s.get(name)
    return list(value) if isinstance(value, (list, tuple)) else []


def text(s: Shown, name: str, default: str = "") -> str:
    """Строка из поля; необязательного поля нет — `default`."""
    value = s.get(name)
    return default if value is None else str(value)


def when(s: Shown, name: str) -> datetime:
    """Момент из поля — в поясе показа."""
    return moment.parse_iso(str(s.fields[name]), s.tz)


def when_or_none(s: Shown, name: str) -> datetime | None:
    """Необязательный момент: нет поля — `None`."""
    value = s.get(name)
    return None if value is None else moment.parse_iso(str(value), s.tz)


def at_of(s: Shown) -> datetime:
    """Момент события (опора показа дат: текущий год и месяц — его)."""
    return when(s, "at")
