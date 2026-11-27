"""Сторож-потолок: тройки каталога событий (событие · вариант · адресат) без шаблона показа не прибывают.

Тройка без шаблона доходит до человека запасной строкой «Событие evt_… — подробности в журнале службы»
вместо слов. Перечень таких троек — `down_event_templates.txt` рядом (вариант события без вариантов — «-»);
он только убывает, потолок — `CEILING`.

Цена ошибки: новое событие каталога или новый адресат без шаблона молча уходит человеку именем события.
"""
from __future__ import annotations

from pathlib import Path

from awgbot.render import events

LIST = Path(__file__).resolve().parent / "down_event_templates.txt"
CEILING = 0                                             # троек без шаблона — только вниз


def _line(triple: tuple[str, str, str]) -> str:
    kind, variant, role = triple
    return f"{kind} · {variant or '-'} · {role}"


def listed(path: Path = LIST) -> set[str]:
    rows = path.read_text(encoding="utf-8").splitlines()
    return {r.strip() for r in rows if r.strip() and not r.startswith("#")}


def missing() -> set[str]:
    return {_line(t) for t in set(events.triples()) - set(events.registered())}


def test_triples_without_a_template_do_not_grow():
    got, known = missing(), listed()
    new, stale = sorted(got - known), sorted(known - got)
    assert not new, "тройки без шаблона вне перечня — нужен шаблон, а не строка в перечне:\n" + "\n".join(new)
    assert not stale, "у тройки появился шаблон — сними её из down_event_templates.txt:\n" + "\n".join(stale)
    assert len(known) <= CEILING, f"троек в перечне {len(known)} при потолке {CEILING} — только вниз"


def test_the_guard_sees_the_triples_of_the_catalog():
    """Сторож не зелёный по пустоте: каталог даёт сотни троек, шаблоны названы у большинства."""
    triples, named = set(events.triples()), set(events.registered())
    assert len(triples) >= 200, f"троек каталога {len(triples)} — сторож смотрит не туда"
    assert len(named) >= 200 and named <= triples


def test_the_list_reads_lines_and_skips_comments(tmp_path):
    path = tmp_path / "list.txt"
    path.write_text("# шапка\n\nevt_a · - · admin\nevt_b · x · user\n", encoding="utf-8")
    assert listed(path) == {"evt_a · - · admin", "evt_b · x · user"}
    assert _line(("evt_a", "", "admin")) == "evt_a · - · admin"
