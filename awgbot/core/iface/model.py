"""model.py — типы договора модуля iface."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from awgbot.proto.types import Max, Net4, WgKey


@dataclass(frozen=True)
class PeerState:
    """Пир интерфейса со слов ядра."""
    pub: WgKey
    endpoint: Annotated[str, Max(64)] | None      # откуда пришёл последний пакет: «адрес:порт»; не подключался — нет
    allowed: tuple[Net4, ...]                      # разрешённые адреса пира
    handshake: int | None                          # время последнего рукопожатия, секунды эпохи; не было — нет
    rx: int                                        # байт принято от пира
    tx: int                                        # байт отправлено пиру
    keepalive: int | None                          # период поддержания связи, с; выключен — нет
