"""ownlists.py — свои списки шлюзов на проводе: форма домена, правки шлюза (`own_ev`), канон сервера
(`own_set`), отпечаток канона.

Канон один на все шлюзы; правила слияния правок (повтор того же `run`, «напрямую» сильнее при первом
слиянии, потолок канона, запрет хоста сервера) — сервер (`slots/own`); сверка с локальным списком и помощник
на шлюзе — `gw.own`. Здесь — то, что оба конца обязаны понимать одинаково. Слова отказа домену —
`render/gateway` по коду `RejectWhy`.
"""
from __future__ import annotations

from typing import Annotated, Final, Literal, Mapping

from awgbot.proto.types import Max

KINDS: Final = ("vpn", "ru")                     # «в туннель» / «напрямую»
DEL: Final = "del"                               # правка «убрать»
DOMAIN_RE: Final = r"([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+([a-z]{2,63}|xn--[a-z0-9-]{1,59})"
MAX_DOMAINS: Final = 500                         # доменов в каноне
MAX_EVENTS: Final = 200                          # правок в одном слове
MAX_DOMAIN_LEN: Final = 253
REJ_KEEP: Final = 20                             # отвергнутых в ответе слоту

Domain = Annotated[str, Max(MAX_DOMAIN_LEN)]
OwnKind = Literal["vpn", "ru"]
# почему сервер не взял домен в канон: не домен / адрес самого сервера (в туннель его не направить) / потолок
# канона; unknown — код, которого этот конец не знает (более новый выпуск той же линии)
RejectWhy = Literal["not_domain", "server_host", "limit", "unknown"]


def valid_domain(d: object) -> bool:
    ...


def norm_domain(d: object) -> str:
    """Нижний регистр, без точки на конце и пробелов; не домен — пусто."""
    ...


def clean(items: object) -> dict[str, OwnKind]:
    """Принятый канон `[[домен, vpn|ru]]` → только годные пары, не больше `MAX_DOMAINS`."""
    ...


def digest(gen: str, ver: int, items: Mapping[str, OwnKind], upto: tuple[str, int]) -> str:
    """Отпечаток канона (поле `hash` слова `own_set`, `hello.own_hash`): sha256 hex."""
    ...


def canon_items(canon: Mapping[str, object]) -> dict[str, OwnKind]:
    """Домены канона из хранимой записи сервера."""
    ...


def counts(items: Mapping[str, OwnKind]) -> tuple[int, int]:
    """(«в туннель», «напрямую»)."""
    ...
