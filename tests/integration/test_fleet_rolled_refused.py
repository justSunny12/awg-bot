"""Уведомление об откате сервера сторожем: повтор — только при сетевом отказе.

Метка `update-rolled-back` живёт до доставки уведомления, а недоставленное ждёт в
очереди: недоступный Telegram — частая причина самого отката. Отказ не по сети
(администратор заблокировал бота, чата нет) повтор не исправит — метка снимается
так же, как при доставке (действие исхода «адресату не доставить» того же
события); другие события такого отказа ничем не отмечают, как прежде.

Цена ошибки: метка до следующего отката, такт набора, разбирающий её каждый раз,
и событие, которое выйдет заново, когда очередь забудет строку. Путь — как у
процесса: старт и такт набора, такт интерфейса Telegram над очередью.
"""
from __future__ import annotations

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError

from awgbot.agent.kernel.transit import Notification
from awgbot.bot import notifier
from awgbot.proto import events as ev
from awgbot.runtime.linkserver import upd as ls_upd
from tests import eventkit
from tests.integration.test_fleet_rolled_notice import _rolled_run
from tests.unit import _fleet_common as _fc

fleet = _fc.fleet
pytestmark = pytest.mark.integration


class _Bot:
    def __init__(self, error: BaseException) -> None:
        self.error = error
        self.tries = 0

    async def send_message(self, chat_id, text, **kw):
        self.tries += 1
        raise self.error


@pytest.mark.parametrize("error", [TelegramForbiddenError(method=None, message="Forbidden: bot was blocked by the user"),
                                   TelegramBadRequest(method=None, message="Bad Request: chat not found")],
                         ids=["blocked", "no-chat"])
async def test_a_refusal_not_of_the_network_drops_the_mark_once(fleet, error):
    _rolled_run(fleet)
    bot = _Bot(error)
    await ls_upd.on_start(fleet.s)
    await eventkit.deliver(fleet.s, bot)
    assert bot.tries == 1 and not fleet.s.fleet_rolled_pending(), "метка пережила отказ адресата"
    assert eventkit.queued(fleet.s) == []
    await ls_upd.fleet_job(fleet.s)
    await eventkit.deliver(fleet.s, bot)
    assert bot.tries == 1, "такт набора повторил то, что адресату не доставить"


async def test_a_network_failure_keeps_the_mark_for_the_next_tick(fleet):
    _rolled_run(fleet)
    bot = _Bot(OSError(101, "Network is unreachable"))
    await ls_upd.on_start(fleet.s)
    await eventkit.deliver(fleet.s, bot)
    assert fleet.s.fleet_rolled_pending()
    await ls_upd.fleet_job(fleet.s)
    await eventkit.deliver(fleet.s, bot)
    assert bot.tries == 2 and fleet.s.fleet_rolled_pending()
    assert len(eventkit.queued(fleet.s, ev.evt_softwareUpdate_rolled_back)) == 1


def test_only_the_rollback_drops_its_mark_on_an_undeliverable_outcome(fleet):
    """Исход «адресату не доставить» снимает метку отката только у события отката; у
    другого события того же такта — ничего: метка цела, пока не скажут об откате."""
    _rolled_run(fleet)
    fleet.s.agent.events.emit(ev.evt_gateway_caught_up, "", {"slot": {"id": 1, "name": "DUMMY"}, "label": "",
                                                              "version": "3.5.0"})
    [other] = eventkit.queued(fleet.s, ev.evt_gateway_caught_up)
    assert eventkit.ack(fleet.s, other, "failed_other")
    assert fleet.s.fleet_rolled_pending()
    fleet.s.fleet_on_start()
    [rolled] = eventkit.queued(fleet.s, ev.evt_softwareUpdate_rolled_back)
    assert eventkit.ack(fleet.s, rolled, "failed_other") and not fleet.s.fleet_rolled_pending()


async def test_other_notices_refused_by_telegram_change_nothing():
    """Рассылка прежнего пути без отметки отказа — как прежде: строка в журнал, on_sent не зовётся."""
    seen: list[str] = []
    n = Notification(1, "DUMMY", on_sent=lambda: seen.append("sent"))
    await notifier.send_notifications(_Bot(TelegramForbiddenError(method=None, message="Forbidden")), [n])
    assert seen == []
