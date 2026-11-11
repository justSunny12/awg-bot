"""Помощник тестов: уведомления — по именам событий, а не по фразам.

Тест проводки проверяет, что случилось и кому об этом сказано: имя события,
вариант, адресат, сколько раз. Текст для человека проверяется один раз — у
функции текста; цитата фразы в тесте проводки красит его при каждой правке слов.
"""
from __future__ import annotations

from typing import Iterable

from awgbot.proto import events as ev


def _notes(items: Iterable[object]) -> list[object]:
    """Уведомления из перечня: сами уведомления или действия вида («notify», [уведомления])."""
    out: list[object] = []
    for item in items or ():
        if isinstance(item, tuple) and len(item) == 2 and isinstance(item[1], (list, tuple)):
            out.extend(item[1])
        elif hasattr(item, "kind") and hasattr(item, "tg_id"):
            out.append(item)
    return out


def events(items: Iterable[object]) -> list[tuple[str, str, int]]:
    """(имя события, вариант, адресат) каждого уведомления — по порядку. Уведомление
    без имени — отказ: место выпуска ещё не названо, и тест по нему ничего не проверит."""
    out = []
    for note in _notes(items):
        kind, variant = str(getattr(note, "kind")), str(getattr(note, "variant", ""))
        assert kind, f"уведомление без имени события: {str(getattr(note, 'text', ''))[:80]!r}"
        problem = ev.problem(kind, variant)
        assert problem is None, f"уведомление {ev.name(kind, variant)!r} не из каталога событий ({problem})"
        out.append((kind, variant, int(getattr(note, "tg_id"))))
    return out


def names(items: Iterable[object]) -> list[str]:
    """Записи событий по порядку: `kind` или `kind.variant`."""
    return [ev.name(kind, variant) for kind, variant, _to in events(items)]


def of(items: Iterable[object], kind: str, variant: str | None = None) -> list[object]:
    """Уведомления события `kind` (и варианта, если назван) — сами объекты, для проверки
    адресата, звука и полей."""
    return [n for n in _notes(items) if getattr(n, "kind") == kind
            and (variant is None or getattr(n, "variant", "") == variant)]


def to(items: Iterable[object], kind: str, variant: str | None = None) -> list[int]:
    """Кому ушло событие `kind` — адресаты по порядку."""
    return [int(getattr(n, "tg_id")) for n in of(items, kind, variant)]
