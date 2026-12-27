"""keep.py — копия настроек шлюза на сервере (слова `keep`, `keep_ok`, `keep_none`, `keep_back`): форма блока.

Шлюз шлёт свой блок — правила SSH-доступа (`fw`: адреса администратора сверх присланных, фильтр снаружи, список
адресов; то, что знает только шлюз и что про конкретный хост) — и счётчики месяца; сервер блок только хранит и
возвращает (той же машине и другому устройству в слоте — молча; переносить ли настройки на другое устройство,
решает человек при запуске замены; после восстановления сервера — отпечатком, шлюз присылает своё). Настройки
наблюдения и почта в блок не едут: их источник — сервер (документ конфигурации). Группы ключей для человека —
кодами `KeepGroup`; какой ключ в какой группе — `gw.keep`, слова групп — `render`.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Annotated, Final, Literal, Mapping

from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto.types import Max

V: Final = 1                                     # версия формы блока
FW_KEYS: Final = ("ADMIN_IPS_EXTRA", "SSH_FILTER", "SSH_ALLOW")
MAX_FW: Final = 256 * 254                       # самый длинный список владельца (`core.fw`): 256 записей по 253 знака
MONTH_RE: Final = r"\d{4}-\d{2}"

KeepGroup = Literal["ssh_tunnel", "ssh_filter", "ssh_allow"]
_FW: Final = re.compile(r"[A-Za-z0-9 .:/_-]*")
_MONTH: Final = re.compile(MONTH_RE)


@dataclass(frozen=True)
class Traffic:
    """Счётчики месяца шлюза (поле `traffic`)."""
    month: Annotated[str, Max(7)]                # «ГГГГ-ММ»
    rx: int
    tx: int


@dataclass(frozen=True)
class Items:
    """Блок настроек: `fw` — правила SSH-доступа (файервол входа)."""
    fw: Mapping[str, Annotated[str, Max(MAX_FW)]]


def clean(items: Json) -> Items:
    """Принятый блок → форма; ключ не по форме или лишний — отброшен."""
    src = items if isinstance(items, dict) else {}
    fw_in = src.get("fw")
    fw: dict[str, str] = {}
    for k in FW_KEYS:
        fv = fw_in.get(k) if isinstance(fw_in, dict) else None
        if isinstance(fv, str) and len(fv) <= MAX_FW and _FW.fullmatch(fv) is not None:
            fw[k] = " ".join(fv.split())
    return Items(fw=fw)


def print_(items: Items) -> str:
    """Отпечаток блока (поле `hash` слов копии): 16 hex."""
    c = clean(_plain(items))
    raw = json.dumps(_plain(c), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def traffic_clean(raw: Json) -> Traffic | None:
    if not isinstance(raw, dict):
        return None
    month = raw.get("month")
    if not isinstance(month, str) or _MONTH.fullmatch(month) is None:
        return None
    rx, tx = _int(raw.get("rx") or 0), _int(raw.get("tx") or 0)
    if rx is None or tx is None or rx < 0 or tx < 0:
        return None
    return Traffic(month=month, rx=rx, tx=tx)


def block(items: Items, *, at: str, traffic: Traffic | None = None) -> dict[str, Json]:
    """Тело слова `keep` (сторона шлюза): `v`, `hash`, `at`, `items`, `traffic`."""
    c = clean(_plain(items))
    out: dict[str, Json] = {"v": V, "hash": print_(c), "at": str(at)[:40], "items": _plain(c)}
    if traffic is not None:
        out["traffic"] = {"month": traffic.month, "rx": int(traffic.rx), "tx": int(traffic.tx)}
    return out


def _int(v: object) -> int | None:
    try:
        return int(v) if isinstance(v, (int, str)) else None
    except ValueError:
        return None


def _plain(items: Items) -> dict[str, Json]:
    return {"fw": dict(items.fw)}
