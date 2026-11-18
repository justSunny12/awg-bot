"""services.py — службы соседних сетей на проводе (слова `svc`, `peer_svc`): записи DNS-SD, не строки файла
резолвера.

Запись: `{"t": тип, "n": имя инстанса, "h": метка хоста в домене обзора, "p": порт, "a": IPv4}`; только ASCII в
именах. Шлюз-источник находит службы своей сети (`gw.svc`), сервер раздаёт их шлюзам-соседям по связи подсетей
и в резолвер администратора («SMB в туннеле», `slots/smb`), шлюз-получатель кладёт записи своей службой
хоста. Строк файла dnsmasq провод не возит: форму записи сверяет функция договора службы хоста
`core.dns.model.shaped`, тип и предел получателя — константы того же договора.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Iterable

from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.core.dns.model import MAX_PEER, SERVICE_TYPES
from awgbot.proto.types import Max, Min

MAX_OWN: Final = 32                              # записей у одного слота
__all__ = ["MAX_OWN", "MAX_PEER", "SERVICE_TYPES", "Service", "clean", "clean_host", "clean_name", "feed_hash",
           "ip_in_nets"]


@dataclass(frozen=True)
class Service:
    t: Annotated[str, Max(32)]                   # из SERVICE_TYPES
    n: Annotated[str, Max(63)]
    h: Annotated[str, Max(63)]
    p: Annotated[int, Min(1), Max(65535)]
    a: str                                       # IPv4


def clean_name(raw: str) -> str:
    """Имя инстанса: только ASCII-набор, пробелы схлопнуты, без краевых, до 63."""
    ...


def clean_host(raw: str) -> str:
    """Метка хоста в домене обзора: «NASPi5.local» → «naspi5»; не годится — пусто."""
    ...


def clean(items: Json, allowed_nets: Iterable[str], limit: int = MAX_PEER) -> list[Service]:
    """Недоверенные записи → только целиком совпавшие с набором: закрытые поля, форма (`core.dns.model.shaped`),
    адрес из `allowed_nets`, тип из `SERVICE_TYPES`, без повторов (адрес, порт), не больше `limit`. Не прошла —
    выброшена, не «чинится»."""
    ...


def feed_hash(items: Iterable[Service]) -> str:
    """Отпечаток списка: sha256 канонического JSON; пустой список — пусто (пустое к пустому не едет)."""
    ...


def ip_in_nets(addr: str, nets: Iterable[str]) -> bool:
    ...


def pack(items: Iterable[Service]) -> list[Json]:
    """Записи — полем `items` слов `svc`, `peer_svc`."""
    ...
