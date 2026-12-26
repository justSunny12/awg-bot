"""Порог перегрева в «🔔 Уведомления»: он — для шлюзов, а не для хоста сервера. Строка есть, только когда шлюзы есть, и не
прячется вместе с порогами алертов хоста: их тумблер перегрев шлюза не выключает.

Цена ошибки: алерты хоста выключены, порога температуры на экране нет — администратор уверен, что и перегрев шлюза
молчит, а уведомление приходит; или порог предлагают там, где шлюзов нет.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.mon.model import TEMP_ALERT_C
from awgbot.bot.callbacks import SetCB
from awgbot.bot.keyboards.settings import terms as kb
from awgbot.bot.store import meta
from awgbot.render.settings import notify as words
from tests5.bot.settings._stand import stand

ALERTS = "resource_alerts.enabled"
EDIT = SetCB(sec=kb.NOTIFY, act="edit", key=TEMP_ALERT_C.key)


@pytest.mark.parametrize("alerts", ["true", "false"])
@pytest.mark.parametrize("gateways", [True, False])
async def test_the_overheat_threshold_follows_the_gateways_and_not_the_host_alerts(sockdir, gateways, alerts):
    async with stand(sockdir, **{ALERTS: alerts}) as h:
        await h.s.db.run(meta.set_gateways, gateways)
        await h.press(SetCB(sec=kb.NOTIFY))
        shown = h.shown
    assert (words.TEMP in shown) is gateways and (EDIT.pack() in shown) is gateways
    assert (words.CPU in shown) is (alerts == "true")
