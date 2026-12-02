"""Коммиты базы в журнале стенда слотов — рядом с вызовами портов и службы хоста, по порядку.

Таблицу файервола после действий слотов сверяет такт `firewall.sync`: его будит коммит «данные» владельца `slots`.
Порядок «шаг службы хоста → такой коммит» и есть условие, на котором держится отказ от прямого вызова
`Filter.refresh`; журнал стенда с коммитами делает его видимым.
"""
from __future__ import annotations

from typing import Any

from awgbot.agent.kernel.db import DATA, Commit


def watch(w: Any, join: int | None = None) -> None:
    """Каждый коммит — в журнал стенда: `("commit", вид, {"owners", "join"})`; `join` — состояние заявки слота
    `join` сразу после коммита (`None` — заявки нет или слот не назван)."""
    def seen(c: Commit) -> None:
        state = None
        if join is not None and "slots" in c.owners:
            j = w.slots.join(join)
            state = None if j is None else j.state
        w.trail.add("commit", c.kind, {"owners": tuple(c.owners), "join": state})
    w.kernel.on_commit(seen)


def last_link(w: Any, upto: int | None = None) -> int:
    """Номер последнего шага линка службы хоста в журнале (до `upto`); не было — `AssertionError`."""
    calls = w.trail.calls if upto is None else w.trail.calls[:upto]
    found = [i for i, (who, name, _) in enumerate(calls) if who == "core" and name.startswith("link.")]
    assert found, f"шагов линка нет; журнал: {w.trail.names()}"
    return found[-1]


def data_after(w: Any, at: int = -1) -> list[int]:
    """Номера коммитов «данные» владельца `slots` после места `at` журнала."""
    return [i for i, (who, kind, a) in enumerate(w.trail.calls)
            if i > at and who == "commit" and kind == DATA and "slots" in a["owners"]]


def refreshes(w: Any) -> int:
    return int(w.trail.names("port").count("filter.refresh"))
