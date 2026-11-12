"""fields.py — значения полей события для слов: строка, число, имя сущности.

Необязательного поля в событии может не быть — слова получают то же, что
прежнее место выпуска давало при пустом значении: пустую строку и ноль."""
from __future__ import annotations

from collections.abc import Mapping

from awgbot.render.events import Shown


def text(s: Shown, name: str) -> str:
    value = s.get(name)
    return "" if value is None else str(value)


def number(s: Shown, name: str) -> int:
    value = s.get(name)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def ref_name(s: Shown, name: str) -> str:
    """Имя сущности поля-ссылки на момент события; поля нет — пусто."""
    value = s.get(name)
    return str(value.get("name") or "") if isinstance(value, Mapping) else ""


def texts(s: Shown, name: str) -> list[str]:
    value = s.get(name)
    return [str(v) for v in value] if isinstance(value, (list, tuple)) else []
