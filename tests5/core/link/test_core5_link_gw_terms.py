"""`link`: сроки прогонов скрипта обвязки шлюза — в пределах класса вызова «скрипт», но не короче остатка бюджета.

Цена ошибки: скрипт постановки линка или аплинка, снятый по сроку раньше, чем кончился бюджет операции, оставляет
интерфейс на полпути (down/up линка, stop/start юнита аплинка идут минуты); прогон дольше вызова агент принимает за
отказ, а служба хоста доводит его без итога.
"""
from __future__ import annotations

from awgbot.common import timeouts
from awgbot.core.link import api as link_api
from awgbot.core.link import gw
from awgbot.proto.ops import time_ms


def test_the_link_and_uplink_scripts_get_the_whole_budget_left_after_the_lock():
    assert gw.LINK_S >= gw.BEGIN_S, "--link-apply снимается раньше, чем кончается бюджет операции"
    assert gw.UPLINK_S >= gw.BEGIN_S, "--uplink снимается раньше, чем кончается бюджет операции"


def test_the_budget_fits_the_call_class_of_the_operations():
    for op in (link_api.Api.gw_link_apply, link_api.Api.gw_uplink_begin, link_api.Api.gw_uplink_end,
               link_api.Api.gw_reassert):
        assert time_ms(op) == int(timeouts.LOCAL_SCRIPT * 1000), op.__name__
    assert gw.BEGIN_S < timeouts.LOCAL_SCRIPT, "бюджет операции не оставляет времени на ответ"
    assert gw.RESTART_S < timeouts.LOCAL_SCRIPT and gw.UPLINK_END_S < timeouts.LOCAL_SCRIPT
