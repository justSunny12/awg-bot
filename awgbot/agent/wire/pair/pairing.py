"""pairing.py — конверты сопряжения под ключом сопряжения (`wire/sas.pair_key`, `seal`/`unseal`): разбор строгий —
лишнее поле, не тот тип, не по форме — отказ.

Администратор — описателем идентичности `wire/ident`, не числом.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.wire.ident import Entry, IdWireError, check_descriptor
from awgbot.agent.wire.pair.words import AwgParam
from awgbot.proto.types import Max, WgKey, WgPriv

# not_dict — не словарь; extra_key — лишнее поле; missing — нет поля; key — ключ не по форме; obf — параметры протокола
# не те (ровно 11: jc, jmin, jmax, s1…s4, h1…h4); host — адрес не IP и не имя; line — линия базы не по форме;
# admin — описатель не по форме (код описателя — `detail`)
PairFormFault = Literal["not_dict", "extra_key", "missing", "key", "obf", "host", "line", "admin"]


class PairFormError(ValueError):
    def __init__(self, code: PairFormFault, detail: str = "") -> None:
        super().__init__(code, detail)
        self.code: PairFormFault = code
        self.detail = detail


@dataclass(frozen=True)
class PairAdminBox:
    """Принявший — пригласившему: его администратор и собственный адрес (пусто — не задан)."""
    admin: Annotated[tuple[Entry, ...], Max(16)]
    self_host: Annotated[str, Max(253)]


@dataclass(frozen=True)
class PairOkBox:
    """Пригласивший — принявшему: ключи линка пары, параметры протокола, его администратор, собственный адрес, линия
    базы пригласившего."""
    psk: WgPriv
    priv: WgPriv
    peer_pub: WgKey
    obf: Annotated[tuple[AwgParam, ...], Max(11)]
    admin: Annotated[tuple[Entry, ...], Max(16)]
    self_host: Annotated[str, Max(253)]
    line: Annotated[str, Max(16)]


def parse_pair_admin(raw: object) -> PairAdminBox:
    if not isinstance(raw, dict):
        raise PairFormError("not_dict")
    _keys(raw, {"admin", "self_host"})
    return PairAdminBox(admin=_descriptor(raw.get("admin")), self_host=_host(raw.get("self_host")))


def parse_pair_ok(raw: object) -> PairOkBox:
    if not isinstance(raw, dict):
        raise PairFormError("not_dict")
    _keys(raw, {"psk", "priv", "peer_pub", "obf", "admin", "self_host", "line"})
    keys: dict[str, str] = {}
    for name in ("psk", "priv", "peer_pub"):
        val = raw.get(name)
        if not isinstance(val, str) or _KEY.fullmatch(val) is None:
            raise PairFormError("key")
        keys[name] = val
    line = raw.get("line")
    if not isinstance(line, str) or _LINE.fullmatch(line) is None:
        raise PairFormError("line")
    return PairOkBox(psk=WgPriv(keys["psk"]), priv=WgPriv(keys["priv"]), peer_pub=WgKey(keys["peer_pub"]),
                     obf=_obf(raw.get("obf")), admin=_descriptor(raw.get("admin")), self_host=_host(raw.get("self_host")),
                     line=line)


def pack_pair_admin(box: PairAdminBox) -> dict[str, object]:
    return {"admin": [dict(e) for e in box.admin], "self_host": box.self_host}


def pack_pair_ok(box: PairOkBox) -> dict[str, object]:
    return {"psk": box.psk, "priv": box.priv, "peer_pub": box.peer_pub,
            "obf": [{"key": p.key, "value": p.value} for p in box.obf], "admin": [dict(e) for e in box.admin],
            "self_host": box.self_host, "line": box.line}


_KEY: Final = re.compile(r"[A-Za-z0-9+/]{43}=")          # ключ WireGuard: base64 от 32 байт
_OBF_KEYS: Final = ("jc", "jmin", "jmax", "s1", "s2", "s3", "s4", "h1", "h2", "h3", "h4")
_OBF_VALUE: Final = re.compile(r"[0-9]{1,10}(-[0-9]{1,10})?")
_HOST: Final = re.compile(r"[A-Za-z0-9.:_-]{0,253}")
_LINE: Final = re.compile(r"[A-Za-z0-9_-]{0,16}")


def _keys(raw: dict[object, object], need: set[str]) -> None:
    if set(raw) - need:
        raise PairFormError("extra_key")
    if need - set(raw):
        raise PairFormError("missing")


def _descriptor(raw: object) -> tuple[Entry, ...]:
    try:
        return tuple(check_descriptor(raw))
    except IdWireError as e:
        raise PairFormError("admin", e.why) from None


def _host(raw: object) -> str:
    if not isinstance(raw, str) or _HOST.fullmatch(raw) is None:
        raise PairFormError("host")
    return raw


def _obf(raw: object) -> tuple[AwgParam, ...]:
    if not isinstance(raw, list) or len(raw) != len(_OBF_KEYS):
        raise PairFormError("obf")
    out: list[AwgParam] = []
    for item in raw:
        if not isinstance(item, dict) or set(item) != {"key", "value"}:
            raise PairFormError("obf")
        k, v = item.get("key"), item.get("value")
        if not isinstance(k, str) or not isinstance(v, str) or _OBF_VALUE.fullmatch(v) is None:
            raise PairFormError("obf")
        out.append(AwgParam(key=k, value=v))
    if sorted(p.key.lower() for p in out) != sorted(_OBF_KEYS):
        raise PairFormError("obf")
    return tuple(out)


__all__ = ["PairAdminBox", "PairFormError", "PairFormFault", "PairOkBox", "pack_pair_admin", "pack_pair_ok",
           "parse_pair_admin", "parse_pair_ok"]
