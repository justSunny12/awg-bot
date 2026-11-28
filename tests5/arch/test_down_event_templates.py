"""Сторож: у каждой тройки каталога событий (событие · вариант · адресат) есть шаблон показа.

Тройка без шаблона доходит до человека запасной строкой «Событие evt_… — подробности в журнале службы»
вместо слов (вариант события без вариантов в находке — «-»).

Цена ошибки: новое событие каталога или новый адресат без шаблона молча уходит человеку именем события.
"""
from __future__ import annotations

from awgbot.render import events



def _line(triple: tuple[str, str, str]) -> str:
    kind, variant, role = triple
    return f"{kind} · {variant or '-'} · {role}"


def missing() -> set[str]:
    return {_line(t) for t in set(events.triples()) - set(events.registered())}


def test_every_triple_of_the_catalog_has_a_template():
    found = sorted(missing())
    assert not found, "тройки каталога без шаблона — нужен шаблон:\n" + "\n".join(found)


def test_the_guard_sees_the_triples_of_the_catalog():
    """Сторож не зелёный по пустоте: каталог даёт сотни троек, шаблоны названы у большинства."""
    triples, named = set(events.triples()), set(events.registered())
    assert len(triples) >= 200, f"троек каталога {len(triples)} — сторож смотрит не туда"
    assert len(named) >= 200 and named <= triples
