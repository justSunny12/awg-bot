"""refusals — слова отказов агента: код и причина → слова для человека.

Агент отказывает кодом (`denied{why}`, `failed{why}`, `unavailable{via}` …), а не
фразой: слова рисует бот, и все они — здесь. Слова операций — в файле области
(`<модуль>.py`): словарь `WORDS` — (операция «модуль.операция», причина `why`) →
строка или функция от данных отказа; `MARKUP` — ключи, чьи слова уже размечены HTML
(прочие — простой текст, разметку и экранирование добавляет показ). Общие коды и
заглушки «агент не отвечает» — `common.py`.

Порядок поиска: слова операции, затем общий код; не нашлось — `None`, и человек
слышит «внутренняя ошибка» (`bot/errors.py`). Область подключается строкой в
`_AREAS`; одна операция с одной причиной — у одной области.
"""
from __future__ import annotations

from dataclasses import dataclass
from types import ModuleType
from typing import Callable, Final, Mapping, Union

from awgbot.bot.texts.refusals import common
from awgbot.bot.texts.refusals import (  # области — по одной на строку
    backups,
    blocks,
    configs,
    devices,
    firewall,
    gw,
    identity,
    mail,
    migration,
    reserve,
    routing,
    settings,
    slots,
    sshaccess,
    subscription,
    traffic,
    updates,
    users,
)

Entry = Union[str, Callable[[Mapping[str, object]], str]]
Key = tuple[str, str]

# файлы областей: модуль с `WORDS` (и, если есть размеченные слова, `MARKUP`)
_AREAS: Final[tuple[ModuleType, ...]] = (
    backups,
    blocks,
    configs,
    devices,
    firewall,
    gw,
    identity,
    mail,
    migration,
    reserve,
    routing,
    settings,
    slots,
    sshaccess,
    subscription,
    traffic,
    updates,
    users,
)


def _merged() -> tuple[dict[Key, Entry], frozenset[Key]]:
    words: dict[Key, Entry] = {}
    markup: set[Key] = set()
    for area in _AREAS:
        table: Mapping[Key, Entry] = area.WORDS
        twice = sorted(set(words) & set(table))
        if twice:
            raise ValueError(f"слова отказа заданы дважды: {twice}")
        words.update(table)
        markup |= set(getattr(area, "MARKUP", frozenset()))
    return words, frozenset(markup)


WORDS, MARKUP = _merged()


@dataclass(frozen=True)
class Said:
    """Слова отказа: текст и разметка (`markup` — текст уже в HTML)."""
    text: str
    markup: bool = False


def said(name: str, data: Mapping[str, object], op: str) -> Said | None:
    """Слова отказа кодом `name` с данными `data` операции `op`; `None` — слов нет."""
    why = data.get("why")
    if isinstance(why, str):
        entry = WORDS.get((op, why))
        if entry is not None:
            text = entry(data) if callable(entry) else entry
            return Said(text, (op, why) in MARKUP)
    found = common.general(name, data)
    return Said(found) if found is not None else None


__all__ = ["Entry", "Key", "MARKUP", "Said", "WORDS", "common", "said"]
