"""Хранимые типы кодека — записи, которые лежат на диске и читаются `codec.decode(..., stored=True)`: принятая
спецификация файервола хоста (`fw.host`, поле `spec` образа службы хоста), факты такта шлюза и живость его линка
(`st_gw_host`).

Новое обязательное поле такого типа — только с умолчанием: образ, записанный прежним выпуском, его не несёт и
иначе не разберётся (лишнее поле хранимое терпит, нехватку — нет). Перечень ниже — обязательные поля сейчас;
поле, ставшее необязательным или снятое, из перечня убирается; новое без умолчания — красный тест.

Цена ошибки: после обновления (или отката между 5.x) образ не читается — «принятая не прочитана», таблица хоста
ставится заново без удержанных значений; факты такта шлюза пропадают до следующего такта.
"""
from __future__ import annotations

import dataclasses
import typing
from typing import Annotated, Any, get_args, get_origin

from awgbot.agent.gw.host.store import Alive, Seen
from awgbot.core.fw.model import HostSpec

STORED: tuple[type, ...] = (HostSpec, Seen, Alive)

REQUIRED: dict[str, set[str]] = {
    "awgbot.core.fw.model.HostSpec": {"ssh_port"},
    "awgbot.core.fw.model.HostNote": {"name", "nets"},
    "awgbot.core.fw.model.Quarantine": {"gw", "link", "vps"},
    "awgbot.agent.gw.host.store.Seen": {"link", "plumbing", "uplink"},
    "awgbot.agent.gw.host.store.Alive": set(),
    "awgbot.agent.gw.host.model.Link": {"addr", "age", "alive", "at", "handshake", "month", "month_rx", "month_tx",
                                        "peer", "rx", "tx", "up"},
    "awgbot.agent.gw.host.model.Uplink": {"age", "device", "endpoint", "endpoint_is_ip", "handshake", "iface",
                                          "route", "rule"},
    "awgbot.agent.gw.host.model.Plumbing": {"enabled", "installed", "lan_addr", "mark", "router", "unit"},
}


def _records(tp: Any, out: dict[str, set[str]]) -> None:
    origin = get_origin(tp)
    if origin is Annotated:
        _records(get_args(tp)[0], out)
        return
    if origin is not None:
        for arg in get_args(tp):
            if arg is not Ellipsis:
                _records(arg, out)
        return
    if isinstance(tp, type) and dataclasses.is_dataclass(tp):
        name = f"{tp.__module__}.{tp.__qualname__}"
        if name in out:
            return
        out[name] = {f.name for f in dataclasses.fields(tp)
                     if f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING}
        for hint in typing.get_type_hints(tp, include_extras=True).values():
            _records(hint, out)


def _now() -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for tp in STORED:
        _records(tp, out)
    return out


def test_no_stored_record_gained_a_required_field():
    now = _now()
    new = {name: sorted(fields - REQUIRED[name]) for name, fields in now.items() if name in REQUIRED}
    new = {name: fields for name, fields in new.items() if fields}
    assert not new, f"новые обязательные поля хранимых типов — дай им умолчание: {new}"


def test_every_stored_record_is_listed():
    now = _now()
    assert set(now) == set(REQUIRED), (f"хранимые записи без перечня: {sorted(set(now) - set(REQUIRED))}; "
                                       f"в перечне лишние: {sorted(set(REQUIRED) - set(now))}")


def test_the_list_holds_only_what_is_still_required():
    now = _now()
    stale = {name: sorted(REQUIRED[name] - now[name]) for name in REQUIRED if name in now and REQUIRED[name] - now[name]}
    assert not stale, f"в перечне поля, которые уже не обязательны или сняты, — убери: {stale}"
