"""st.py — слово `st` из частей подпакетов и отпечаток сказанного.

`st` собирается одной функцией на каждый такт и сверяется отпечатком со сказанным в этой сессии: второй стороне нужна
каждая смена, а не только начало сессии. Отпечаток — без памяти и устройств на связи; у журнала — только линии,
эпохи, держатель, ожидание правок бота резерва, отброшенное после открытия по коду и граница: номера применённого
растут с каждой правкой, и `st` на каждую пачку был бы лишним. Состав кворума — в отпечатке: его смена нужна второй
стороне.

Части `about`, `moves`, `pkg` обязательны — без них `st` не собирается (такт повторит); необязательные части (журнал,
кворум, РФ-доступ, ключи, зона), чей источник отказал, опускаются со строкой журнала: слово без поля — «не сказано»,
а не «нет».
"""
from __future__ import annotations

import dataclasses
import json
from typing import Callable, TypeVar

from awgbot.agent.reserve.session._ctx import log
from awgbot.agent.reserve.session.api import StParts
from awgbot.agent.wire.pair.st import St
from awgbot.proto.release import VERSION
from awgbot.proto.types import Addr4

T = TypeVar("T")


def build(parts: StParts, you: Addr4 | None) -> St:
    """`st` о себе: обязательные части — исключение наружу; необязательные — `None` при отказе источника."""
    about, moves, pkg = parts.about(), parts.moves(), parts.pkg()
    zone = _part(parts.zone, "zone")
    memory = zone is not None and zone.why == "memory"
    return St(ready=about.ready, name=about.name, version=VERSION, gen=about.gen, ports=tuple(about.ports),
              host=about.host, you=str(you or ""), admin=tuple(about.admin), admin_opened=about.admin_opened,
              gw=about.gw, tg_path=about.tg_path, out=moves.out, inn=moves.inn, ep=moves.ep, pkg=pkg,
              healthy=moves.healthy, can_return=moves.can_return, online=about.online, mem_free=about.mem_free,
              in_kind=moves.in_kind, in_by=moves.in_by, in_tg=moves.in_tg, in_keep=moves.in_keep,
              zone=zone.why if zone is not None else None,
              zone_need=int(zone.need_mb) if zone is not None and memory else None,
              zone_free=int(zone.free_mb) if zone is not None and memory else None,
              jrn=_part(parts.jrn, "jrn"), quo=_part(parts.quo, "quo"), rfp=_part(parts.rfp, "rfp"),
              exposed=_part(parts.exposed, "exposed"), tg_pult=moves.tg_pult)


def fingerprint(st: St) -> str:
    """Отпечаток смены `st` (что из полей «смена» — шапка файла)."""
    body = dataclasses.asdict(st)
    for noisy in ("mem_free", "online", "jrn"):
        body.pop(noisy, None)
    if st.jrn is not None:
        mine, keep = st.jrn.mine, st.jrn.keep
        body["jrn"] = {"on": st.jrn.on,
                       "mine": {"line": mine.line, "e": mine.e, "holder": mine.holder,
                                "c9": _plain(mine.c9), "dropped": _plain(mine.dropped)},
                       "keep": None if keep is None else {"line": keep.line, "e": keep.e, "snap_i": keep.snap_i,
                                                          "guest_e": keep.guest_e, "guest_cut": keep.guest_cut}}
    return json.dumps(body, sort_keys=True, ensure_ascii=False, default=str)


def _plain(value: object) -> object:
    return dataclasses.asdict(value) if dataclasses.is_dataclass(value) and not isinstance(value, type) else value


def _part(fn: Callable[[], T | None], name: str) -> T | None:
    try:
        return fn()
    except Exception as e:                                # noqa: BLE001 — часть не собралась: поле опускается
        log.info("канал пары: часть «%s» слова st не собралась: %s", name, e)
        return None


__all__ = ["build", "fingerprint"]
