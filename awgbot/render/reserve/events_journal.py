"""events_journal.py — часть пакета reserve (см. __init__): шаблоны событий
журнала данных пары (`evt_reserveJournal_*`).

Слова — прежних функций текста (`tail`): шаблон достаёт значения из полей
события и зовёт их, пояс показа — из `Shown.tz`. Разные слова разным
вариантам — разные шаблоны. Здесь же слова, которых у прежних функций не было
(их подставляло место выпуска): причина отставания по коду и строка о
непереданном хвосте гостя в сводке С9.

Строки сводки по спорному (`rows`) приходят готовыми к разметке — профиль
ссылкой-меткой, значения уже экранированы (их собирает `tail_line`);
«… и ещё N» — ссылкой-меткой на снимок всего списка, если место выпуска его
записало (ключ и N — полями `snap`, `more`; адрес ставит интерфейс), иначе текстом.
"""
from __future__ import annotations

from datetime import tzinfo
from typing import Callable, Iterable, cast

from awgbot.common import listlink
from awgbot.proto import events as ev
from awgbot.render.events import Shown, ref, template
from awgbot.render.moment import iso_clock

from .tail import (c9_dropped, follow_ok, follow_stalled, jrn_lost, keep_write_failed, open_gap, own_changes_lost,
                   tail_moved, tail_replaced, tail_self_failed)

TAIL_VARIANTS = ("crash", "c9", "self", "rearm", "open")
FOLLOW_HALT = "его журнал расходится с уже подтверждённым — изменения не применяются до возврата"


def follow_why(reason: str, at: str = "", *, tz: tzinfo) -> str:
    """Почему данные не догоняют гостевой экземпляр: `halt` — сторож остановил следование
    (само не пройдёт); иначе — отстают, по какой момент данные есть (если известен)."""
    if reason == "halt":
        return FOLLOW_HALT
    shown = iso_clock(at or "", tz)
    return f"данные по {shown}" if shown else "отстают"


def with_unmoved(summary: str, reserve: str, unmoved: int) -> str:
    """Сводка С9 и строка о правках, которые гость, остановленный основой, не перенёс из
    открытия: строкой под сводкой; сводки нет — одна строка."""
    if not unmoved:
        return summary
    line = jrn_lost(reserve, 1, int(unmoved))
    return f"{summary}\n\n{line}" if summary else line


def _s(s: Shown, name: str) -> str:
    value = s.get(name)
    return "" if value is None else str(value)


def _i(s: Shown, name: str) -> int:
    return int(cast(int, s.get(name) or 0))


def _rows(s: Shown) -> list[str]:
    return [str(x) for x in cast(Iterable[object], s.fields["rows"])]


# ── следование, хранилище журнала, открытие ─────────────────────────────────

@template(ev.evt_reserveJournal_follow_stalled)
def _follow_stalled(s: Shown) -> str:
    return follow_stalled(_s(s, "peer"), follow_why(_s(s, "reason"), _s(s, "at"), tz=s.tz))


@template(ev.evt_reserveJournal_follow_ok)
def _follow_ok(s: Shown) -> str:
    return follow_ok(_s(s, "peer"))


def _keep_failed(no_space: bool) -> Callable[[Shown], str]:
    def text(s: Shown) -> str:
        return keep_write_failed(_s(s, "peer"), _s(s, "reason"), no_space=no_space)
    return text


template(ev.evt_reserveJournal_keep_write_failed, variants=["no_space"])(_keep_failed(True))
template(ev.evt_reserveJournal_keep_write_failed, variants=["io"])(_keep_failed(False))


@template(ev.evt_reserveJournal_open_gap)
def _open_gap(s: Shown) -> str:
    return open_gap(_s(s, "peer"), _i(s, "gap"), _i(s, "lost"))


# ── перенос хвоста ──────────────────────────────────────────────────────────

def _moved(variant: str) -> Callable[[Shown], str]:
    def text(s: Shown) -> str:
        return tail_moved(variant, _s(s, "peer"), _i(s, "moved"))
    return text


def _more(s: Shown) -> str:
    """Строка «… и ещё N» ссылкой на снимок всего списка; снимка нет — пусто (хвост текстом)."""
    ident, n = listlink.snap_ref(_s(s, "snap")), _i(s, "more")
    return f"… {ref('snap', ident, f'и ещё {n}')}" if ident and n > 0 else ""


def _replaced(variant: str) -> Callable[[Shown], str]:
    def text(s: Shown) -> str:
        return tail_replaced(variant, _s(s, "peer"), _i(s, "moved"), _rows(s), _i(s, "total"), _more(s),
                             replaced=_i(s, "replaced"))
    return text


for _variant in TAIL_VARIANTS:
    if _variant != "c9":
        template(ev.evt_reserveJournal_tail_moved, variants=[_variant])(_moved(_variant))
        template(ev.evt_reserveJournal_tail_replaced, variants=[_variant])(_replaced(_variant))


@template(ev.evt_reserveJournal_tail_moved, variants=["c9"])
def _moved_c9(s: Shown) -> str:
    return with_unmoved(_moved("c9")(s), _s(s, "peer"), _i(s, "unmoved"))


@template(ev.evt_reserveJournal_tail_replaced, variants=["c9"])
def _replaced_c9(s: Shown) -> str:
    # без записей по спорному сводки нет: событие несёт только непереданный хвост гостя
    summary = _replaced("c9")(s) if _i(s, "total") or _rows(s) else ""
    return with_unmoved(summary, _s(s, "peer"), _i(s, "unmoved"))


@template(ev.evt_reserveJournal_tail_self_failed)
def _tail_self_failed(s: Shown) -> str:
    return tail_self_failed(_s(s, "peer"), _s(s, "reason"))


@template(ev.evt_reserveJournal_own_changes_lost)
def _own_changes_lost(s: Shown) -> str:
    return own_changes_lost(_s(s, "peer"), _i(s, "lost"))


@template(ev.evt_reserveJournal_wait_dropped)
def _wait_dropped(s: Shown) -> str:
    return c9_dropped(_s(s, "peer"))
