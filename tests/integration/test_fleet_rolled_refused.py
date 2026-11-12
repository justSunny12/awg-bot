"""Уведомление об откате сервера сторожем: повтор — только при сетевом отказе.

Метка `update-rolled-back` живёт до доставки уведомления, а такт набора повторяет
недоставленное: недоступный Telegram — частая причина самого отката. Отказ не по
сети (администратор заблокировал бота, чата нет) повтор не исправит — метка
снимается так же, как при доставке, в журнале — строка; другие уведомления такого
отказа не отмечают, как прежде.

Цена ошибки: запрос к Telegram и строка «не удалось отправить» раз в 30 секунд
бессрочно, а метка — до следующего отката. Путь — как у процесса: такт набора,
крючок процесса (`runtime/main/client.py`), рассылка notifier.
"""
from __future__ import annotations

import logging

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError

from awgbot.agent.kernel.transit import Notification
from awgbot.bot import notifier
from awgbot.proto import events as ev
from awgbot.runtime.linkserver import upd as ls_upd
from awgbot.runtime.main.client import rolled_refused_told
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


def _hook(monkeypatch, bot) -> None:
    async def on_fleet(services_, out):                   # как крючок процесса: отметка отказа, затем рассылка
        rolled_refused_told(out.notes)
        await notifier.send_notifications(bot, list(out.notes))
    monkeypatch.setattr(ls_upd, "_on_fleet", on_fleet)


@pytest.mark.parametrize("error", [TelegramForbiddenError(method=None, message="Forbidden: bot was blocked by the user"),
                                   TelegramBadRequest(method=None, message="Bad Request: chat not found")],
                         ids=["blocked", "no-chat"])
async def test_a_refusal_not_of_the_network_drops_the_mark_once(fleet, monkeypatch, caplog, error):
    _rolled_run(fleet)
    bot = _Bot(error)
    _hook(monkeypatch, bot)
    with caplog.at_level(logging.WARNING):
        await ls_upd.on_start(fleet.s)
    assert bot.tries == 1 and not fleet.s.fleet_rolled_pending(), "метка пережила отказ адресата"
    assert any("метка отката снята, повтора не будет" in r.getMessage() for r in caplog.records)
    await ls_upd.fleet_job(fleet.s)
    assert bot.tries == 1, "такт набора повторил то, что адресату не доставить"


async def test_a_network_failure_keeps_the_mark_for_the_next_tick(fleet, monkeypatch):
    _rolled_run(fleet)
    bot = _Bot(OSError(101, "Network is unreachable"))
    _hook(monkeypatch, bot)
    await ls_upd.on_start(fleet.s)
    assert fleet.s.fleet_rolled_pending()
    await ls_upd.fleet_job(fleet.s)
    assert bot.tries == 2 and fleet.s.fleet_rolled_pending()


def test_only_the_notice_of_the_rollback_gets_the_refusal_mark():
    told: list[str] = []
    rolled = Notification(1, "DUMMY", on_sent=lambda: told.append("rolled"), kind=ev.evt_softwareUpdate_rolled_back)
    other = Notification(1, "DUMMY", on_sent=lambda: told.append("other"), kind=ev.evt_gateway_caught_up)
    bare = Notification(1, "DUMMY", kind=ev.evt_softwareUpdate_rolled_back)
    rolled_refused_told([rolled, other, bare])
    assert callable(getattr(rolled, "on_refused", None))
    assert getattr(other, "on_refused", None) is None and getattr(bare, "on_refused", None) is None
    rolled.on_refused()                                   # type: ignore[attr-defined]
    assert told == ["rolled"]


async def test_other_notices_refused_by_telegram_change_nothing(monkeypatch):
    """Рассылка без отметки отказа — как прежде: строка в журнал, on_sent не зовётся."""
    seen: list[str] = []
    n = Notification(1, "DUMMY", on_sent=lambda: seen.append("sent"))
    await notifier.send_notifications(_Bot(TelegramForbiddenError(method=None, message="Forbidden")), [n])
    assert seen == []
