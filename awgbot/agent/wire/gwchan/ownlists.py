"""ownlists.py — свои списки шлюзов на проводе: форма домена, правки шлюза (`own_ev`), канон сервера
(`own_set`), отпечаток канона.

Канон один на все шлюзы; правила слияния правок (повтор того же `run`, «напрямую» сильнее при первом
слиянии, потолок канона, запрет хоста сервера) — сервер (`slots/snapshot/own.py`); сверка с локальным списком и помощник
на шлюзе — `gw.own`. Здесь — то, что оба конца обязаны понимать одинаково. Слова отказа домену —
`render/gateway` по коду `RejectWhy`.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Annotated, Final, Iterable, Literal, Mapping, cast

from awgbot.proto.types import Max

KINDS: Final = ("vpn", "ru")                     # «в туннель» / «напрямую»
DEL: Final = "del"                               # правка «убрать»
DOMAIN_RE: Final = r"([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+([a-z]{2,63}|xn--[a-z0-9-]{1,59})"
MAX_DOMAINS: Final = 500                         # доменов в каноне
MAX_EVENTS: Final = 200                          # правок в одном слове
MAX_DOMAIN_LEN: Final = 253
REJ_KEEP: Final = 20                             # отвергнутых в ответе слоту
_DOMAIN: Final = re.compile(DOMAIN_RE)

Domain = Annotated[str, Max(MAX_DOMAIN_LEN)]
OwnKind = Literal["vpn", "ru"]
# почему сервер не взял домен в канон: не домен / адрес самого сервера (в туннель его не направить) / потолок
# канона; unknown — код, которого этот конец не знает (более новый выпуск той же линии)
RejectWhy = Literal["not_domain", "server_host", "limit", "unknown"]


def valid_domain(d: object) -> bool:
    return (isinstance(d, str) and 4 <= len(d) <= MAX_DOMAIN_LEN and "\n" not in d
            and _DOMAIN.fullmatch(d) is not None)


def norm_domain(d: object) -> str:
    """Нижний регистр, без точки на конце и пробелов; не домен — пусто."""
    s = str(d).strip().lower() if isinstance(d, str) else ""
    while s.endswith("."):
        s = s[:-1]
    return s if valid_domain(s) else ""


def clean(items: object) -> dict[str, OwnKind]:
    """Принятый канон `[[домен, vpn|ru]]` → только годные пары, не больше `MAX_DOMAINS`."""
    pairs: Iterable[tuple[object, object]]
    if isinstance(items, dict):
        pairs = items.items()
    elif isinstance(items, (list, tuple)):
        pairs = [(r[0], r[1]) for r in items if isinstance(r, (list, tuple)) and len(r) >= 2]
    else:
        pairs = []
    out: dict[str, OwnKind] = {}
    for d, k in pairs:
        domain, kind = norm_domain(d), str(k or "").strip().lower()
        if not domain or kind not in KINDS:
            continue
        if out.get(domain) == "ru":
            continue                                  # домен в обоих видах — «напрямую», как решает nft
        out[domain] = cast(OwnKind, kind)
    if len(out) > MAX_DOMAINS:
        out = dict(sorted(out.items())[:MAX_DOMAINS])
    return out


def digest(gen: str, ver: int, items: Mapping[str, OwnKind], upto: tuple[str, int]) -> str:
    """Отпечаток канона (поле `hash` слова `own_set`, `hello.own_hash`): sha256 hex."""
    canon = json.dumps({"gen": str(gen or ""), "ver": int(ver or 0),
                        "items": sorted((d, k) for d, k in clean(dict(items)).items()),
                        "upto": [str(upto[0] or ""), int(upto[1] or 0)]},
                       sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode()).hexdigest()


def canon_items(canon: Mapping[str, object]) -> dict[str, OwnKind]:
    """Домены канона из хранимой записи сервера."""
    raw = canon.get("items") if isinstance(canon, Mapping) else None
    if not isinstance(raw, dict):
        return {}
    return clean({d: (v[0] if isinstance(v, (list, tuple)) and v else v) for d, v in raw.items()})


def counts(items: Mapping[str, OwnKind]) -> tuple[int, int]:
    """(«в туннель», «напрямую»)."""
    vals = list(items.values())
    return vals.count("vpn"), vals.count("ru")
