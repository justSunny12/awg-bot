"""services.py — службы соседних сетей на проводе (слова `svc`, `peer_svc`): записи DNS-SD, не строки файла
резолвера.

Запись: `{"t": тип, "n": имя инстанса, "h": метка хоста в домене обзора, "p": порт, "a": IPv4}`; только ASCII в
именах. Шлюз-источник находит службы своей сети (`gw.svc`), сервер раздаёт их шлюзам-соседям по связи подсетей
и в резолвер администратора («SMB в туннеле», `slots/snapshot/smb.py`), шлюз-получатель кладёт записи своей службой
хоста. Строк файла dnsmasq провод не возит: форму записи сверяет функция договора службы хоста
`core.dns.model.shaped`, тип и предел получателя — константы того же договора.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import re
from dataclasses import dataclass
from typing import Annotated, Final, Iterable

from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.core.dns.model import MAX_PEER, SERVICE_TYPES, shaped
from awgbot.proto.types import Max, Min

MAX_OWN: Final = 32                              # записей у одного слота
_NAME_STRIP: Final = re.compile(r"[^A-Za-z0-9 _-]+")
_HOST_STRIP: Final = re.compile(r"[^A-Za-z0-9-]+")
_HOST: Final = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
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
    s = _NAME_STRIP.sub("", str(raw))
    return " ".join(s.split())[:63].strip()


def clean_host(raw: str) -> str:
    """Метка хоста в домене обзора: «NASPi5.local» → «naspi5»; первая метка имени, знаки вне `[a-z0-9-]`
    выброшены («bad host!» → «badhost»), дефисы по краям срезаны; ничего годного не осталось — пусто."""
    s = str(raw).strip().lower()
    if s.endswith("."):
        s = s[:-1]
    if s.endswith(".local"):
        s = s[:-6]
    s = _HOST_STRIP.sub("", s.split(".")[0])[:63].strip("-")
    return s if s and _HOST.fullmatch(s) is not None else ""


def clean(items: Json, allowed_nets: Iterable[str], limit: int = MAX_PEER) -> list[Service]:
    """Недоверенные записи → только целиком совпавшие с набором: закрытые поля, форма (`core.dns.model.shaped`),
    адрес из `allowed_nets`, тип из `SERVICE_TYPES`, без повторов (адрес, порт), не больше `limit`. Не прошла —
    выброшена, не «чинится»."""
    nets = list(allowed_nets)
    out: list[Service] = []
    seen: set[tuple[str, int]] = set()
    for raw in list(items)[: limit * 4] if isinstance(items, list) else []:
        if not isinstance(raw, dict):
            continue
        t, n, h, a = (raw.get(k) for k in ("t", "n", "h", "a"))
        if t not in SERVICE_TYPES or not isinstance(n, str) or not isinstance(h, str) or not isinstance(a, str):
            continue
        pv = raw.get("p")
        try:
            p = int(pv) if isinstance(pv, (int, str)) else -1
        except ValueError:
            continue
        if not isinstance(t, str) or not shaped(n, h, a, p) or not ip_in_nets(a, nets) or (a, p) in seen:
            continue
        seen.add((a, p))
        out.append(Service(t=t, n=n, h=h, p=p, a=a))
        if len(out) >= limit:
            break
    return sorted(out, key=lambda r: (r.a, r.p))


def feed_hash(items: Iterable[Service]) -> str:
    """Отпечаток списка: sha256 канонического JSON; пустой список — пусто (пустое к пустому не едет)."""
    rows = pack(items)
    if not rows:
        return ""
    return hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def ip_in_nets(addr: str, nets: Iterable[str]) -> bool:
    try:
        ip = ipaddress.IPv4Address(str(addr).strip())
    except ValueError:
        return False
    for n in nets:
        try:
            if ip in ipaddress.IPv4Network(str(n).strip(), strict=False):
                return True
        except ValueError:
            continue
    return False


def pack(items: Iterable[Service]) -> list[Json]:
    """Записи — полем `items` слов `svc`, `peer_svc`."""
    rows = sorted(items, key=lambda r: (r.a, r.p))
    return [{"t": r.t, "n": r.n, "h": r.h, "p": r.p, "a": r.a} for r in rows]
