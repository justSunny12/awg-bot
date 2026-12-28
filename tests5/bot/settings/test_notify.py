"""Порог перегрева в «🔔 Уведомления»: он — для шлюзов, строка есть, только когда они есть; вкладка «🛰» без шлюзов
её не приводит. Стоит среди порогов алертов
хоста, сразу под CPU, и прячется вместе с ними: тумблер у них один.

Цена ошибки: алерты выключены, а перегрев шлюза всё равно приходит, и на экране об этом ни слова; порог предлагают там,
где шлюзов нет.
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
@pytest.mark.parametrize("gateways, tab", [(True, True), (False, True), (False, False)])
async def test_the_overheat_threshold_needs_the_gateways_and_the_host_alerts(sockdir, gateways, tab, alerts):
    async with stand(sockdir, **{ALERTS: alerts}) as h:
        await h.s.db.run(meta.set_gateways, tab)
        if not gateways:
            h.modules["slots"].reset("list").answer("list", [])
        await h.press(SetCB(sec=kb.NOTIFY))
        shown = h.shown
    there = gateways and alerts == "true"
    assert (words.TEMP in shown) is there and (EDIT.pack() in shown) is there
    assert (words.CPU in shown) is (alerts == "true")
    if there:
        assert shown.index(words.CPU) < shown.index(words.TEMP) < shown.index(words.RAM)
