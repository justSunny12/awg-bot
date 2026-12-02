"""Устройство с пределом трафика одной операцией; предел выше профильного отказывает до заведения; отказ
записи предела убирает устройство; кода передачи нет.

Цена ошибки: предел выше профильного заводит пир, чтобы тут же снять (лишние вызовы службы хоста); при отказе
записи предела (предел профиля понизили после сверки) остаётся устройство без предела — лишний пир и
занятое место; откат, не снявший пир, стирает запись — пир работает, а найти его не по чему; заведение
выпускает код передачи, и повтор того же нажатия не может отдать номер заведённого устройства.
"""
from __future__ import annotations

import pytest

from awgbot.agent.devices import ops as devices_ops
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.traffic import _limits
from awgbot.proto.errors import ApiError, HostRefusal

from ..traffic._make import GB


def _adds(monkeypatch) -> list[object]:
    """Журнал вызовов `devices.add`."""
    seen: list[object] = []
    real = devices_ops.Devices.add

    def add(self, profile, *a, **kw):
        seen.append(profile)
        return real(self, profile, *a, **kw)
    monkeypatch.setattr(devices_ops.Devices, "add", add)
    return seen


def _lowered_after_the_check(monkeypatch) -> None:
    """Предел профиля понизили между сверкой и записью предела: первая сверка проходит, дальше — правило."""
    real, passed = _limits.ceiling_check, []

    def check(ctx, owner, limit):
        if not passed:
            passed.append(owner)
            return
        real(ctx, owner, limit)
    monkeypatch.setattr(_limits, "ceiling_check", check)


def test_the_device_has_its_limit_and_no_code_until_the_handover_issues_one(w, monkeypatch):
    p = w.user(700)
    with w.as_(1):
        w.traffic.limit_profile_put(p, 2 * GB, notify=False)
    adds = _adds(monkeypatch)
    with w.as_(700):
        got = w.people.device_limited(p, "Friend", 2 * GB)
    d = got.id
    assert adds == [p], "устройство заведено не через devices.add"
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


def test_a_limit_above_the_profile_makes_no_device_and_never_calls_the_host(w, monkeypatch):
    p = w.user(700)
    with w.as_(1):
        w.traffic.limit_profile_put(p, GB, notify=False)
    adds = _adds(monkeypatch)
    before = len(w.wires.port.calls)
    with w.as_(700), pytest.raises(ApiError) as e:
        w.people.device_limited(p, "Friend", 2 * GB)
    assert (e.value.name, e.value.data.get("why")) == ("failed", "over_profile")
    assert e.value.data.get("limit") == GB, "отказ не называет предел профиля"
    assert adds == [], "устройство заводилось ради предела, который не пройдёт"
    assert w.wires.port.calls[before:] == [], "служба хоста звана ради устройства, которое не заводится"
    assert w.devices.of_profile(p) == []
    assert w.events("devices").kinds() == []


def test_a_limit_refused_after_the_check_takes_the_device_away(w, monkeypatch):
    p = w.user(700)
    with w.as_(1):
        w.traffic.limit_profile_put(p, GB, notify=False)
    _lowered_after_the_check(monkeypatch)
    with w.as_(700), pytest.raises(ApiError) as e:
        w.people.device_limited(p, "Friend", 2 * GB)
    assert (e.value.name, e.value.data.get("why")) == ("failed", "over_profile")
    assert w.devices.of_profile(p) == [], "устройство осталось после отказа предела"
    assert w.wires.peers["awg0"] == {}, "пир остался после отказа предела"
    assert w.events("devices").kinds() == [], "об откате составного действия что-то сказано"


def test_a_rollback_that_could_not_drop_the_peer_keeps_the_record(w, monkeypatch):
    p = w.user(700)
    with w.as_(1):
        w.traffic.limit_profile_put(p, GB, notify=False)
    _lowered_after_the_check(monkeypatch)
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
