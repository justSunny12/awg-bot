"""pairing.py — конверты сопряжения под ключом сопряжения (`wire/sas.pair_key`, `seal`/`unseal`): разбор строгий —
лишнее поле, не тот тип, не по форме — отказ.

Администратор — описателем идентичности `wire/ident`, не числом.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal

from awgbot.agent.wire.ident import Entry
from awgbot.agent.wire.pair.words import AwgParam
from awgbot.proto.types import Max, WgKey, WgPriv

# not_dict — не словарь; extra_key — лишнее поле; missing — нет поля; key — ключ не по форме; obf — параметры протокола
# не те (ровно 11: jc, jmin, jmax, s1…s4, h1…h4); host — адрес не IP и не имя; line — линия базы не по форме;
# admin — описатель не по форме (код описателя — `detail`)
PairFormFault = Literal["not_dict", "extra_key", "missing", "key", "obf", "host", "line", "admin"]


class PairFormError(ValueError):
    def __init__(self, code: PairFormFault, detail: str = "") -> None: ...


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


def parse_pair_admin(raw: object) -> PairAdminBox: ...


def parse_pair_ok(raw: object) -> PairOkBox: ...


def pack_pair_admin(box: PairAdminBox) -> dict[str, object]: ...


def pack_pair_ok(box: PairOkBox) -> dict[str, object]: ...


__all__ = ["PairAdminBox", "PairFormError", "PairFormFault", "PairOkBox", "pack_pair_admin", "pack_pair_ok",
           "parse_pair_admin", "parse_pair_ok"]
