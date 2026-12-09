"""vocab.py — слова документа конфигурации шлюза, нужные договорам агента без провода канала: ключи раздела `env`
и отпечаток раздела.

Отдельно от `doc.py`: договор, импортирующий `doc`, тянет в процесс читателя провод канала и криптографию, а договор
`gw.host` импортирует и бот (панель шлюза). Здесь — только `typing` и `proto.types`.
"""
from __future__ import annotations

from typing import Annotated, Literal

from awgbot.proto.types import Max

EnvKey = Literal["CLIENT_SUBNET", "ADMIN_IPS", "LAN_MODE", "LAN_SUBNETS", "RESOLVER", "PEER_LAN_NETS",
                 "LINK_CHANNEL_PORT"]
Print = Annotated[str, Max(16)]                  # отпечаток раздела: 16 hex; пусто — заглушка (раздела нет, ящик не задан)

__all__ = ["EnvKey", "Print"]
