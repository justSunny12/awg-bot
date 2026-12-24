"""rich.py — часть пакета textfmt (см. __init__): блоки богатого сообщения Telegram строкой HTML.

Экран — блоки подряд: путь или заголовок, абзацы, таблица фактов, раскрываемые блоки, ряды кнопок, подвал. Блоки и
куски строк принимают готовый HTML (имена экранирует вызывающий, `_e`); подпись кнопки — простой текст, её
экранирует атом.

Как Telegram разбирает такой HTML (проверено отправкой):
- перевод строки внутри абзаца — только `<br>`: голый «\\n» становится пробелом, поэтому строки абзаца — отдельными
  аргументами, а «\\n» в них — ошибка;
- данные кнопки берутся из атрибута как есть, `&amp;` в них не раскрывается: знаков разметки в данных быть не может;
- кнопка в заголовке раскрываемого блока на телефоне — простой текст: заголовок без кнопок;
- нажатие на `<code>` в богатом сообщении на телефоне текст не копирует, в отличие от обычного: то, что копируют, —
  кнопкой `copy`, а длиннее её предела — обычным сообщением.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Final, Literal

from .base import _e

Style = Literal["", "primary", "danger"]

GO: Final = "go:"                               # данные перехода: тот же параметр, что у `/start <параметр>`
DATA_MAX: Final = 64                            # предел данных кнопки у Telegram, байт
COPY_MAX: Final = 256                           # предел текста кнопки «скопировать»: ссылка `vpn://` в неё не входит
NEST: Final = "\u2800\u2800"                    # отступ вложенной строки: обычные пробелы в начале ячейки телефон срезает
HR: Final = "<hr>"
_MARKUP: Final = re.compile(r"[&<>\"\s]")


def _line(text: str) -> str:
    if "\n" in text:
        raise ValueError("rich: newline inside a line, pass lines separately")
    return text


def _button(label: str, data: str, style: str) -> str:
    if not 0 < len(data.encode()) <= DATA_MAX or _MARKUP.search(data):
        raise ValueError(f"rich: button data {data!r}")
    kind = f' style="{style}"' if style else ""
    return f'<tg-button type="callback_data"{kind} data="{data}">{_e(_line(label))}</tg-button>'


# ── куски строки ─────────────────────────────────────────────────────────────
def word(label: str, data: str) -> str:
    """Слово-ссылка в тексте: нажатие с данными `data`."""
    return _button(label, data, "link")


def go(payload: str, label: str) -> str:
    """Дверь: слово-ссылка на экран по параметру (`render/links`)."""
    return word(label, GO + payload)


def mark(text: str) -> str:
    """Подсвеченное новое значение — итог без всплывашки."""
    return f"<mark>{_line(text)}</mark>"


# ── кнопки ряда ──────────────────────────────────────────────────────────────
def button(label: str, data: str, style: Style = "") -> str:
    return _button(label, data, style)


def copy(label: str, value: str) -> str:
    """Кнопка «скопировать»: в буфер обмена, без обращения к боту. Длиннее предела Telegram отвергает всё сообщение."""
    if not 0 < len(value) <= COPY_MAX:
        raise ValueError(f"rich: copy text of {len(value)} characters")
    return f'<tg-button type="copy_text" text="{_e(_line(value))}">{_e(_line(label))}</tg-button>'


# ── блоки ────────────────────────────────────────────────────────────────────
def head(text: str) -> str:
    return f"<h3>{_line(text)}</h3>"


def para(*lines: str) -> str:
    """Абзац; каждая строка — своим аргументом."""
    return f"<p>{'<br>'.join(map(_line, lines))}</p>"


def facts(rows: Iterable[tuple[str, str]]) -> str:
    """Таблица «факт | значение»; вложенная строка — с `NEST` в начале факта. Строк нет — таблицы нет."""
    body = "".join(f'<tr><td>{_line(k)}</td><td align="right">{_line(v)}</td></tr>' for k, v in rows)
    return f"<table compact striped>{body}</table>" if body else ""


def row(*buttons: str) -> str:
    """Ряд кнопок внутри сообщения; кнопок нет — ряда нет."""
    return f"<tg-button-row>{''.join(buttons)}</tg-button-row>" if buttons else ""


def fold(summary: str, *blocks: str, opened: bool = False) -> str:
    """Раскрываемый блок. О раскрытии бот не узнаёт, а любая правка сообщения шлёт блок заново: `opened` — у того, в
    котором нажали, прочие закроются."""
    if "<tg-button" in summary:
        raise ValueError("rich: button in a fold summary")
    return f"<details{' open' if opened else ''}><summary>{_line(summary)}</summary>{''.join(blocks)}</details>"


def quote(*lines: str, more: bool = False) -> str:
    """Цитата; `more` — раскрываемая, для пояснений словами."""
    return f"<blockquote{' expandable' if more else ''}>{'<br>'.join(map(_line, lines))}</blockquote>"


def foot(text: str) -> str:
    return f"<footer>{_line(text)}</footer>"


__all__ = ["COPY_MAX", "DATA_MAX", "GO", "HR", "NEST", "Style", "button", "copy", "facts", "fold", "foot", "go", "head",
           "mark", "para", "quote", "row", "word"]
