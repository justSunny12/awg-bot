"""model.py — типы договора модуля lan."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal

from awgbot.core.link.model import Script
from awgbot.proto.types import Max, Min

DOMAINS = 500                            # доменов в одном вызове — как в каноне своих списков у агента
DOMAIN = 253                             # знаков в домене
SYNC_TEXT = DOMAINS * (DOMAIN + 5)       # полный список строками «vpn <домен>» / «ru <домен>»
SVC_TEXT = 1 << 16                       # файл записей сервисов соседних сетей
OUT_FULL = 200_000                       # знаков вывода помощника целиком: список и итог правки на `DOMAINS` доменов
DomainCmd = Literal["add", "ru", "del"]  # в туннель, напрямую, убрать
Domain = Annotated[str, Min(1), Max(DOMAIN)]     # форму (знаки домена, не с дефиса) проверяет core


@dataclass(frozen=True)
class Output:
    """Вывод помощника целиком: у итога задания (`job.wait`) — только хвост, а
    список своих доменов и итог правки на сотни доменов читают построчно."""
    ok: bool
    out: Annotated[str, Max(OUT_FULL)]


__all__ = ["DOMAINS", "DOMAIN", "SYNC_TEXT", "SVC_TEXT", "OUT_FULL", "DomainCmd", "Domain", "Output", "Script"]
