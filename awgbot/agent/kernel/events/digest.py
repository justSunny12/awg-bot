"""digest.py — сводка после простоя: несрочные ждущие события одному адресату сводятся в одно.

Сводятся строки адресата, когда их больше `DIGEST_OVER` и старшая ждёт дольше, чем интерфейс молчит между
тактами (`DIGEST_IDLE`; просто много событий разом — не простой: они идут по одному), — или старшей больше
часа (`DIGEST_AFTER`). Срочные и строки с изъяном в сводку не входят. Сводка несёт группы (по записи
каталога; правило группы — у очереди), номера строк, сколько из них ушло письмом и старшую срочность.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable, Final, Mapping, Sequence

from . import Row
from .items import CRITICAL, To, Urgency

DIGEST_OVER: Final = 10
DIGEST_IDLE: Final = timedelta(minutes=2)
DIGEST_AFTER: Final = timedelta(hours=1)

Digest = tuple[To, Mapping[str, int], tuple[int, ...], int, Urgency]
# порядок срочностей: сводка несёт старшую из свёрнутых строк — по ней подписчик решает о звуке тем же
# правилом, что у строки, и срочная строка, свёрнутая в сводку, не глохнет
_RANK: Final[Mapping[str, int]] = {"silent": 0, "normal": 1, "critical": 2}


def fold(waiting: Sequence[Row], now: datetime, *, parse: Callable[[str], datetime],
         group: Callable[[Row], str]) -> tuple[list[Row], list[Digest]]:
    """Ждущие строки по порядку → строки вне сводок и сводки. `parse` — момент строки хранения во время часов
    ядра; `group(row)` — группа сводки строки."""
    calm: dict[To, list[Row]] = {}
    for row in waiting:
        if row.urgency != CRITICAL and not row.flaw:
            calm.setdefault(row.to, []).append(row)
    folded: set[int] = set()
    digests: list[Digest] = []
    for to, rows in calm.items():
        waited = now - parse(rows[0].at)
        if (len(rows) > DIGEST_OVER and waited >= DIGEST_IDLE) or (len(rows) > 1 and waited > DIGEST_AFTER):
            groups: dict[str, int] = {}
            for row in rows:
                name = group(row)
                groups[name] = groups.get(name, 0) + 1
                folded.add(row.seq)
            top = max((r.urgency for r in rows), key=lambda u: _RANK.get(u, 1))
            digests.append((to, groups, tuple(r.seq for r in rows), sum(1 for r in rows if r.mailed), top))
    return [r for r in waiting if r.seq not in folded], digests


__all__ = ["DIGEST_AFTER", "DIGEST_IDLE", "DIGEST_OVER", "Digest", "fold"]
