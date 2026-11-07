"""model.py — типы договора модуля dns: записи резолвера администратора."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from awgbot.proto.types import Addr4, Max, Port

SERVICES = 64                            # записей сервисов в файле резолвера администратора
NETS = 64                                # подсетей, по обратным зонам которых ищут домены обзора
DIGEST = 16                              # знаков отпечатка источника записей


@dataclass(frozen=True)
class SmbService:
    """Сервис SMB соседней сети: имя (как объявлено), метка хоста (строчная), адрес, порт."""
    name: Annotated[str, Max(63)]
    host: Annotated[str, Max(63)]
    addr: Addr4
    port: Port
