"""voter — правило голосующего переехало в `awgbot/common/quorum/voter.py`; здесь —
те же объекты под прежним именем.

`pause_seconds` в common берёт часы параметром; прежний вызов с одним телом
(`pause_seconds(body)`) остаётся здесь обёрткой с прежними часами `timeutil`
(импорт часов — по требованию, как прежде)."""
from __future__ import annotations

from typing import Any

from awgbot.common.quorum import voter as _voter
from awgbot.common.quorum.voter import Clock, Voter

__all__ = ["Clock", "Voter", "pause_seconds"]


def pause_seconds(body: dict[str, Any]) -> float:
    """Срок `qpause` в секундах — `common.quorum.voter.pause_seconds` с часами `timeutil`."""
    from awgbot.util import timeutil
    return _voter.pause_seconds(body, timeutil)
