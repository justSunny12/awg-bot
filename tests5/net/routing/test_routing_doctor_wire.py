"""Ответ диагностики тракта `routing.doctor` на проводе: круг кодека и плоский текст проверок.

Цена ошибки: ответ диагностики — запись, которую бот получает проводом; тип, который кодек не передаёт или
передаёт с потерей, ломает экран диагностики только в бою; перевод данных проверки со словарей на поля записи,
потерявший или переименовавший значение, меняет то, что видит администратор при отказе тракта.
"""
from __future__ import annotations

import json
from dataclasses import fields
from typing import Any, Callable

import pytest

from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import Doctor
from awgbot.proto.codec import MethodCodec

from ._make import ON, World
from .test_routing_doctor import _ready


def _all_ok(make) -> World:
    return _ready(make)


def _no_link(make) -> World:
    return make(settings=dict(ON), base_link=None)


def _selfcheck(make) -> World:
    w = _ready(make)
    w.nat.reset("covers").answer("covers", False)
    return w


def _path(make) -> World:
    w = _ready(make)
    w.route.alive = set()
    return w


def _sets(make) -> World:
    w = _ready(make)
    w.route.dst.discard("vpn_base")
    w.route.dst.add("vpn_u7")
    return w


def _second_acct(make) -> World:
    w = _ready(make)
    w.on_nap = lambda: w.route.refuse("fw.acct_get")
    return w


def _refused(make) -> World:
    w = _ready(make)
    w.route.refuse("route.policy_state", "unavailable", "connect")
    return w


SCENES: dict[str, Callable[[Any], World]] = {
    "all_ok": _all_ok, "no_link": _no_link, "selfcheck": _selfcheck, "path": _path, "sets": _sets,
    "second_acct": _second_acct, "refused": _refused,
}


def _doctor(make, scene: str) -> Doctor:
    w = SCENES[scene](make)
    with w.as_(1):
        return w.rt.doctor()


def _pairs(data: Any) -> dict[str, Any]:
    return {f.name: getattr(data, f.name) for f in fields(data) if getattr(data, f.name) is not None}


def plain(doctor: Doctor) -> str:
    """Строка на проверку: код, исход, причина (`-` — нет), числа и имена `k=v` по алфавиту."""
    lines = []
    for c in doctor.checks:
        nums = _pairs(c.nums)
        names = _pairs(c.names)
        parts = [c.code, c.outcome, c.why or "-"]
        parts += [f"{k}={nums[k]}" for k in sorted(nums)]
        parts += [f"{k}={names[k]}" for k in sorted(names)]
        lines.append(" ".join(parts))
    return "\n".join(lines)


# снято на словарях `nums`/`names` до перевода данных проверки на поля записей — тот же текст и после
_HEAD = ("link ok - link=awg-gw\nselfcheck ok -\nhandshake ok - age=0 peer=198.51.100.2\n")
_POLICY = ("table_route ok - table=100 link=awg-gw1\nrule ok - mark=1 table=100\nclamp ok - link=awg-gw1\n")
_TAIL = "hook ok -\nset ok - count=12 set=vpn_base\n"
PLAIN: dict[str, str] = {
    "all_ok": _HEAD + _POLICY + "probe ok - ms=20 target=77.88.8.8\n" + _TAIL
    + "acct ok - devices=2 down=3000 grown=1000 rules=4 up=1000 want=4",
    "no_link": "link warn asleep",
    "selfcheck": "link ok - link=awg-gw\nselfcheck fail selfcheck layer=no_nat net=192.0.2.0/24",
    "path": _HEAD + _POLICY + "probe fail path source=198.51.100.1 target=77.88.8.8\n" + _TAIL
    + "acct ok - devices=2 down=3000 grown=1000 rules=4 up=1000 want=4",
    "sets": _HEAD + _POLICY + "probe ok - ms=20 target=77.88.8.8\nhook ok -\nbase_set warn missing set=vpn_base\n"
    "set warn empty count=0 set=vpn_u7\nacct ok - devices=2 down=3000 grown=1000 rules=4 up=1000 want=4",
    "second_acct": _HEAD + _POLICY + "probe ok - ms=20 target=77.88.8.8\n" + _TAIL
    + "acct ok - devices=2 down=3000 rules=4 up=1000 want=4",
    "refused": _HEAD + "table_route unknown core code=unavailable op=route.policy_state",
}


@pytest.mark.parametrize("scene", list(SCENES))
def test_the_plain_text_of_the_checks_is_the_same(make, scene):
    assert plain(_doctor(make, scene)) == PLAIN[scene]


@pytest.mark.parametrize("scene", list(SCENES))
def test_the_answer_of_the_doctor_survives_the_wire(make, scene):
    codec = MethodCodec(routing_api.Api.doctor, owner=routing_api.__name__)
    value = _doctor(make, scene)
    back = codec.decode_result(json.loads(json.dumps(codec.encode_result(value))))
    assert back == value and type(back) is type(value)
