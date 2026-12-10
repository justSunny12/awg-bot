"""events.py — что выпускает модуль peers: правку конфига руками, возврат стёртых пиров и строки, которых приём
модели из файла не взял (раз на приём — своя отметка `iface_left_told`), чужой пир,
скачок и простой службы AWG. «Один раз на простой» — своя отметка `peers.down_told` (ключ
`service_alert_sent`). Действий «после доставки» нет."""
from __future__ import annotations

from typing import Final

from awgbot.proto.events import (evt_interface_config_edited, evt_interface_foreign_peer_found,
                                 evt_interface_service_down, evt_interface_service_stayed_down,
                                 evt_interface_service_up)

EMITS: Final = (evt_interface_config_edited, evt_interface_foreign_peer_found, evt_interface_service_down,
                evt_interface_service_stayed_down, evt_interface_service_up)
ACKS: Final[frozenset[str]] = frozenset()
ONCE: Final = frozenset({"peers.down_told"})

__all__ = ["ACKS", "EMITS", "ONCE"]
