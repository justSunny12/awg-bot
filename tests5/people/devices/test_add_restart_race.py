"""Отметка ожидания перезапуска встала между проверкой до замка и рождением записи на основном: транзакция рождения
сверяет её сама — `busy{why: restart}`, записи и пира нет; после перезапуска выдача идёт.

Цена ошибки: повышение уже сверило записи без двойника и этой не видело — запись ложится на интерфейс, который
погаснет, человек получает конфиг, не работающий ни секунды, а уборка прежнего снимает запись молча.
"""
from __future__ import annotations

import pytest

from awgbot.agent.devices.model import Relocating
from awgbot.proto.errors import ApiError

from ._make import MAIN, PREFIX
from .test_rekey_former import _promote


def _busy(call) -> None:
    with pytest.raises(ApiError) as e:
        call()
    assert (e.value.name, e.value.data) == ("busy", {"why": "restart"}), e.value


def _restarted(w) -> None:
    w.window.state = Relocating(open=False, show_new=False, restart_pending=False)


def test_a_restart_mark_after_the_first_check_refuses_the_add_inside_the_birth(w):
    def prefix(iface):
        w.window.restart_pending()                        # повышение закоммитило отметку — после проверки до замка
        return PREFIX[iface]
    w.wires.port.reset("prefix").answer_with("prefix", prefix)
    p = w.user(700)
    _busy(lambda: w.dev(p))
    assert w.devices.wire() == [] and w.wires.peers[MAIN] == {}, "запись легла на уходящий основной"
    _restarted(w)
    w.wires.port.reset("prefix").answer_with("prefix", lambda iface: PREFIX[iface])
    assert w.devices.get(w.dev(p)).iface == MAIN


def test_a_promotion_between_the_lane_read_and_the_first_admin_device_is_busy(w):
    """Основной прочитан под замком, а повышение (роли и отметка) закоммитилось до транзакции записи: ответ —
    подождать перезапуска, а не отказ интерфейса; записи и отметки «выдано» нет."""
    adm = w.admin(1)
    fired: list[int] = []

    def psk(iface):
        if not fired:
            fired.append(1)
            _promote(w, 0)
            w.window.restart_pending()
        return "DUMMY"
    w.wires.port.reset("psk").answer_with("psk", psk)
    _busy(lambda: w.devices.admin_device(False))
    assert w.devices.of_profile(adm) == [], "запись легла на прежний основной"


def test_the_first_admin_device_waits_for_the_restart(w):
    adm = w.admin(1)
    w.window.restart_pending()
    _busy(lambda: w.devices.admin_device(False))
    assert w.devices.of_profile(adm) == [] and w.wires.peers[MAIN] == {}, "первое устройство легло до перезапуска"
    _restarted(w)
    assert w.devices.admin_device(False).profile == adm, "отказ оставил отметку «выдано»"
