"""Устройство с пределом трафика одной операцией; отказ предела убирает устройство; кода передачи нет.

Цена ошибки: при отказе предела (предел профиля понизили) остаётся устройство без предела — лишний пир и
занятое место; откат, не снявший пир, стирает запись — пир работает, а найти его не по чему; заведение
выпускает код передачи, и повтор того же нажатия не может отдать номер заведённого устройства.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import ApiError, HostRefusal

from ..traffic._make import GB


def test_the_device_has_its_limit_and_no_code_until_the_handover_issues_one(w):
    p = w.user(700)
    with w.as_(700):
        got = w.people.device_limited(p, "Friend", 2 * GB)
    d = got.id
    assert got.handover is False and w.devices.get(d).handover is False, "заведение выпустило код передачи"
    assert not w.identity.code_live("holder", d)
    assert w.traffic.of_device(d).limit == 2 * GB
    with w.as_(700):
        code = w.devices.handover(d).code
    with w.as_(800):
        w.identity.claim(code, "", "")
    assert w.devices.get(d).holder is not None, "код передачи ничего не открыл"


def test_without_a_limit_the_device_has_none(w):
    p = w.user(700)
    with w.as_(700):
        d = w.people.device_limited(p, "Friend").id
    assert w.traffic.of_device(d).limit == 0


def test_a_limit_above_the_profile_takes_the_device_away(w):
    p = w.user(700)
    with w.as_(1):
        w.traffic.limit_profile_put(p, GB, notify=False)
    with w.as_(700), pytest.raises(ApiError) as e:
        w.people.device_limited(p, "Friend", 2 * GB)
    assert (e.value.name, e.value.data.get("why")) == ("failed", "over_profile")
    assert w.devices.of_profile(p) == [], "устройство осталось после отказа предела"
    assert w.wires.peers["awg0"] == {}, "пир остался после отказа предела"
    assert w.events("devices").kinds() == [], "об откате составного действия что-то сказано"


def test_a_rollback_that_could_not_drop_the_peer_keeps_the_record(w):
    p = w.user(700)
    with w.as_(1):
        w.traffic.limit_profile_put(p, GB, notify=False)
    w.wires.port.reset("drop").raises("drop", HostRefused(HostRefusal(op="peers.drop", code="failed", why="exit",
                                                                       detail="DUMMY")))
    with w.as_(700), pytest.raises(ApiError) as e:
        w.people.device_limited(p, "Friend", 2 * GB)
    assert e.value.data.get("why") == "over_profile", "отказ отката подменил отказ шага"
    assert len(w.devices.of_profile(p)) == 1 and len(w.wires.peers["awg0"]) == 1, \
        "запись стёрта, хотя пир остался на хосте"


def test_a_refused_add_leaves_nothing(w):
    p = w.user(700)
    with w.as_(1):
        w.users.limit_put(p, 1, notify=False)
    w.dev(p)
    with w.as_(700), pytest.raises(ApiError) as e:
        w.people.device_limited(p, "Friend", GB)
    assert e.value.data.get("why") == "no_seat"
    assert len(w.devices.of_profile(p)) == 1
