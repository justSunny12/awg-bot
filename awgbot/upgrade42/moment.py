"""moment.py — момент строкой, как его хранит 5.0.0: ISO 8601 до секунд в поясе UTC+3."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Final

STORE_TZ: Final = timezone(timedelta(hours=3))


def moment(at: datetime) -> str:
    """Время без пояса — уже в поясе хранения: так его писала и 4.2.0."""
    return (at.astimezone(STORE_TZ) if at.tzinfo else at.replace(tzinfo=STORE_TZ)).isoformat(timespec="seconds")
