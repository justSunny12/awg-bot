"""digest.py — сводка после простоя: несрочные ждущие события одному адресату от одного источника сводятся в одно.

Сводятся строки пары «адресат, источник» (источник — слот шлюза, чьё событие принято, либо эта установка):
события шлюзов и сервера в одну сводку не сводятся, порог — на пару. Сводятся, когда строк больше `DIGEST_OVER`
и старшая ждёт дольше, чем интерфейс молчит между тактами (`DIGEST_IDLE`; просто много событий разом — не
простой: они идут по одному), — или старшей больше часа (`DIGEST_AFTER`). Старшая — с самым ранним моментом
события, не первая по номеру: у принятой строки шлюза момент события раньше момента приёма. Срочные и строки с
изъяном в сводку не входят. Сводка (`Fold`) несёт группы (по записи каталога; правило группы — у очереди), номера
строк, сколько из них ушло письмом и старшую срочность.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable, Final, Mapping, Sequence

from . import Fold, Row
from .items import CRITICAL, To

DIGEST_OVER: Final = 10
DIGEST_IDLE: Final = timedelta(minutes=2)
DIGEST_AFTER: Final = timedelta(hours=1)

# порядок срочностей: сводка несёт старшую из свёрнутых строк — по ней подписчик решает о звуке тем же
# правилом, что у строки, и срочная строка, свёрнутая в сводку, не глохнет
_RANK: Final[Mapping[str, int]] = {"silent": 0, "normal": 1, "critical": 2}


def fold(waiting: Sequence[Row], now: datetime, *, parse: Callable[[str], datetime],
         group: Callable[[Row], str]) -> tuple[list[Row], list[Fold]]:
    """Ждущие строки по порядку → строки вне сводок и сводки. `parse` — момент строки хранения во время часов
    ядра; `group(row)` — группа сводки строки."""
    calm: dict[tuple[To, int], list[Row]] = {}
    for row in waiting:
        if row.urgency != CRITICAL and not row.flaw:
            calm.setdefault((row.to, row.src), []).append(row)
    folded: set[int] = set()
    digests: list[Fold] = []
    for (to, src), rows in calm.items():
        # моменты одного пояса хранения сравниваются строкой
        waited = now - parse(min(r.at for r in rows))
        if (len(rows) > DIGEST_OVER and waited >= DIGEST_IDLE) or (len(rows) > 1 and waited > DIGEST_AFTER):
            groups: dict[str, int] = {}
            for row in rows:
                name = group(row)
                groups[name] = groups.get(name, 0) + 1
                folded.add(row.seq)
            top = max((r.urgency for r in rows), key=lambda u: _RANK.get(u, 1))
            digests.append(Fold(to=to, src=src, groups=groups, seqs=tuple(r.seq for r in rows),
                                mailed=sum(1 for r in rows if r.mailed), top=top))
    return [r for r in waiting if r.seq not in folded], digests


__all__ = ["DIGEST_AFTER", "DIGEST_IDLE", "DIGEST_OVER", "fold"]
