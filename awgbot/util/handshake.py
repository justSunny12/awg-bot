"""handshake.py — «на связи» для записей прежнего слоя: устройство прямо из базы поля
чтения агента (`online` модуля трафика) не несёт, и прежние экраны и сводки до своего
переезда к агенту считают его здесь — тем же порогом из той же настройки. Уйдёт вместе с `util/`."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from awgbot.common import settings
from awgbot.util import timeutil


def is_online(unix_ts: Optional[int], ref: Optional[datetime] = None,
              *, threshold: Optional[int] = None) -> bool:
    """Онлайн, если последний handshake свежее порога ONLINE_HANDSHAKE_SECONDS.

    threshold — порог в секундах, ТОЛЬКО именованным аргументом. Так его
    передаёт код, который считает онлайн для пачки устройств и не хочет читать
    настройку на каждое. Позиционно там оказывался ref, и вместо даты в него
    прилетало число: карточка профиля падала на ровном месте.
    """
    if not unix_ts:
        return False
    ref = ref or timeutil.now()
    age = ref.timestamp() - unix_ts
    limit: int = (threshold if threshold is not None
                  else settings.get_int("app.online_handshake_seconds", 300))
    return 0 <= age <= limit
