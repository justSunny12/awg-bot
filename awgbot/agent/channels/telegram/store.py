"""store.py — хранилище модуля channels.telegram: ключи состояния модуля, значения — JSON.

`bot_identity` — кто бот сервера и включён ли адаптер; `bot_link` — последнее слово бота о Telegram
(`ok` | `refused` | `unreachable`; нет — не узнать);
`bot_put` — смена токена, чей итог ещё не назван службе хоста (номер бота нового токена);
`tg_ui` — ждущие части интерфейса (отпечаток; сама часть — файлом каталога `ui-wait/`). Ключ не разобран — как ключа нет: значение — производное, его
перепишет следующая запись.
"""
from __future__ import annotations

import json
import logging
from typing import Final

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State, table_of

log = logging.getLogger("awgbot.agent.telegram")

OWNER: Final = "agent.channels.telegram"
MODULE: Final = "channels.telegram"
BOT: Final = "bot_identity"
LINK: Final = "bot_link"
PUT: Final = "bot_put"
UI: Final = "tg_ui"


class Store:
    def __init__(self, kernel: Kernel, *, strict: bool = False) -> None:
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict)

    def get(self, key: str) -> dict[str, object]:
        raw = self._state.get(key)
        if not raw:
            return {}
        try:
            got = json.loads(raw)
        except ValueError:
            log.warning("состояние канала %s не разобрано — как пустое", key)
            return {}
        return got if isinstance(got, dict) else {}

    def put(self, key: str, value: dict[str, object]) -> bool:
        """Записать; то же значение не пишется (`False`)."""
        return self._state.put(key, json.dumps(value, ensure_ascii=False, sort_keys=True), skip_same=True)


__all__ = ["BOT", "LINK", "MODULE", "OWNER", "PUT", "Store", "UI"]
