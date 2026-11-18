"""keep.py — копия настроек шлюза на сервере (слова `keep`, `keep_ok`, `keep_none`, `keep_back`): форма блока.

Шлюз шлёт свой блок настроек (объявления своих настроек с `keep=True`, правила файервола входа, ящик почты)
и счётчики месяца; сервер блок только хранит и возвращает (та же машина — молча, другое устройство и после
восстановления сервера — вопросом на шлюзе). Закрытого перечня ключей `conf` в проводе нет: перечень — у
владельцев настроек шлюза; здесь — форма (ключ `[a-z0-9_.]{1,64}`, значение bool / int / строка ≤ 256, не
больше 64 ключей). Группы ключей для человека — кодами `KeepGroup`; какой ключ в какой группе — `gw.keep`,
слова групп — `render/gateway`.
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
MAIL_KEYS: Final = ("login", "password", "imap_host", "imap_port", "smtp_host", "smtp_port", "keep")
CONF_KEYS_MAX: Final = 64
KEY_RE: Final = r"[a-z0-9_.]{1,64}"
MAX_STR: Final = 256
MAX_FW: Final = 2048
MONTH_RE: Final = r"\d{4}-\d{2}"

KeepGroup = Literal["notices", "quiet", "loads", "monitor", "ssh_tunnel", "ssh_filter", "ssh_allow", "mail"]
Value = bool | int | Annotated[str, Max(MAX_STR)]
_KEY: Final = re.compile(KEY_RE)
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
    """Блок настроек: `conf` — ключи настроек, `fw` — правила файервола входа, `mail` — ящик (`None` — не
    настроен)."""
    conf: Mapping[str, Value]
    fw: Mapping[str, Annotated[str, Max(MAX_FW)]]
    mail: Mapping[str, Value] | None


def clean(items: Json) -> Items:
    """Принятый блок → форма; ключ не по форме или лишний — отброшен."""
    src = items if isinstance(items, dict) else {}
    conf_in = src.get("conf")
    conf: dict[str, Value] = {}
    if isinstance(conf_in, dict):
        for k in sorted(conf_in):
            if len(conf) >= CONF_KEYS_MAX:
                break
            cv = _value(conf_in[k])
            if _KEY.fullmatch(k) is not None and cv is not None:
                conf[k] = cv
    fw_in = src.get("fw")
    fw: dict[str, str] = {}
    for k in FW_KEYS:
        fv = fw_in.get(k) if isinstance(fw_in, dict) else None
        if isinstance(fv, str) and len(fv) <= MAX_FW and _FW.fullmatch(fv) is not None:
            fw[k] = " ".join(fv.split())
    mail: dict[str, Value] | None = None
    m = src.get("mail")
    if isinstance(m, dict):
        mail = {}
        for k in MAIL_KEYS:
            v = m.get(k)
            if k.endswith("_port"):
                if isinstance(v, int) and not isinstance(v, bool) and 0 < v < 65536:
                    mail[k] = v
            elif isinstance(v, str) and len(v) <= MAX_STR:
                mail[k] = v
        if not (mail.get("login") and mail.get("password") and mail.get("imap_host") and mail.get("smtp_host")):
            mail = None
    return Items(conf=conf, fw=fw, mail=mail)


def print_(items: Items) -> str:
    """Отпечаток блока (поля `hash`, `hello.keep_hash`): 16 hex."""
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


def _value(v: object) -> Value | None:
    """Значение настройки: bool, int или короткая строка; иное — `None`."""
    if isinstance(v, bool):
        return v
    if isinstance(v, int):
        return v if -10**9 < v < 10**9 else None
    if isinstance(v, str) and len(v) <= MAX_STR:
        return v
    return None


def _int(v: object) -> int | None:
    try:
        return int(v) if isinstance(v, (int, str)) else None
    except ValueError:
        return None


def _plain(items: Items) -> dict[str, Json]:
    return {"conf": dict(items.conf), "fw": dict(items.fw), "mail": dict(items.mail) if items.mail is not None else None}
