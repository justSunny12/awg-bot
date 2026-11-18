"""Самопроверка обвязки blocks (`_make.py`): подставной список блокировок ядра и загрузка хоста.

Цена ошибки: подставное ядро принимает устаревшее поколение или теряет чужие адреса — тесты отказа
`stale` и «чужое не трогать» зелёные по ошибке обвязки.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.core.fw import api as fw_api

from ._make import Drops, Health, following


def _fw(d: Drops):
    return d.host.of("fw", fw_api.Api)


def test_drops_take_a_newer_generation_and_refuse_a_stale_one():
    d = Drops()
    fw = _fw(d)
    assert fw.drop_get().gen == 0
    assert fw.drop_put(("192.0.2.2",), 1).changed is True
    assert d.closed() == {"192.0.2.2"}
    assert fw.drop_put(("192.0.2.2",), 1).changed is False, "тот же список — без изменений"
    with pytest.raises(HostRefused) as e:
        fw.drop_put(("192.0.2.3",), 1)
    assert e.value.refusal.code == "stale"
    d.accepted_from_outside(("203.0.113.1",))
    assert fw.drop_get().gen == 6 and d.closed() == {"203.0.113.1"}


def test_drops_live_differs_from_accepted_and_refuse_until_healed():
    d = Drops()
    fw = _fw(d)
    d.live = ("192.0.2.5",)
    assert fw.drop_live() == ("192.0.2.5",) and d.closed() == {"192.0.2.5"}
    d.refuse("fw.drop_live")
    with pytest.raises(HostRefused):
        fw.drop_live()
    d.heal()
    assert fw.drop_live() == ("192.0.2.5",)


def test_health_boot_changes_only_on_reboot_and_following_answers():
    h = Health()
    first = h.api.boot().id
    assert h.api.boot().id == first
    h.reboot()
    assert h.api.boot().id != first
    assert following(None).blocks() is None and following(["192.0.2.3"]).blocks() == ["192.0.2.3"]
