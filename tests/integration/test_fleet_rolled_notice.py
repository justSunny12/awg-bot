"""Откат сервера сторожем: уведомление не теряется, если Telegram молчит.

Метку `update-rolled-back` пишет сторож обновления; прежний процесс на старте
разбирает по ней ход набора и выпускает событие в очередь. Метка уходит только
после доставки (действие после доставки с моментом метки из поля события); не
дошло — повтор следующим стартом или тактом набора склеивается с ждущим по метке,
а ход второй раз не трогается (метка помечена `taken`).

Цена ошибки: недоступный Telegram — главная причина такого отката, и метка,
снятая до отправки, оставляла администратора без единого слова о том, что
обновление отменено; повтор, разбирающий ход заново, снял бы ступень нового
хода, начатого после; повтор уже доставленного — дубль в чате.
"""
from __future__ import annotations

import json

import pytest

from awgbot.domain.selfupdate import marks
from awgbot.runtime.linkserver import upd as ls_upd
from awgbot.util import jsonfile
from tests.unit import _fleet_common as _fc
from tests.unit._fleet_common import rel
from awgbot.proto import events as ev
from tests import eventkit

fleet = _fc.fleet
pytestmark = pytest.mark.integration

TEXT = ("⚠️ Обновление до v3.5.0 отменено: обновлённый сервер AWG не вышел на связь за 10 минут — вернул v3.4.0. "
        "Журнал: <code>journalctl -u awg-bot -o short-iso</code>")
AT = "2026-11-11T11:02:30+03:00"


def _mark(fleet, at: str = AT) -> None:
    (fleet.tmp / "update-rolled-back").write_text(json.dumps({"version": "3.5.0", "prev": "3.4.0", "at": at}),
                                                  encoding="utf-8")


def _rolled_run(fleet) -> None:
    """Ход до v3.5.0: ступень сервера ушла апдейтеру, сторож вернул прежнюю."""
    fleet.releases(rel("v3.4.0", both=True), rel("v3.5.0", both=True))
    fleet.slot(1)
    fleet.start()
    fleet.s.fleet_server_act(fleet.tick())
    _mark(fleet)


def _rolled(fleet) -> list:
    return eventkit.queued(fleet.s, ev.evt_softwareUpdate_rolled_back)


def test_an_undelivered_notice_keeps_the_mark_and_the_run_is_handled_once(fleet):
    _rolled_run(fleet)
    out = fleet.s.fleet_on_start()
    assert fleet.run()["state"] == "rolled_back" and out.notes == []
    [event] = _rolled(fleet)
    assert event.fields == {"version": "3.5.0", "prev": "3.4.0", "window": 600, "mark": AT}, event.fields
    assert (event.role, event.urgency) == ("admin", "silent")
    kept = json.loads((fleet.tmp / "update-rolled-back").read_text(encoding="utf-8"))
    assert kept["taken"] is True and kept["tag"] == "v3.5.0" and kept["at"] == AT
    # Telegram не ответил; администратор тем временем начал новый ход
    assert eventkit.ack(fleet.s, event, "failed_network")
    fleet.start()
    before = fleet.run()
    assert before["state"] == "running"
    again = fleet.s.fleet_on_start()
    assert _rolled(fleet) == [event], "повтор — вторым событием"
    assert again.server == "" and fleet.run() == before, "повтор уведомления разобрал по метке новый ход"
    assert eventkit.ack(fleet.s, event)
    assert not (fleet.tmp / "update-rolled-back").exists()
    fleet.s.fleet_on_start()
    assert eventkit.queued(fleet.s) == [], "доставленное уведомление пришло второй раз"


def test_a_delivered_notice_drops_the_mark(fleet):
    _rolled_run(fleet)
    fleet.s.fleet_on_start()
    assert fleet.s.fleet_rolled_pending(), "метка снята до доставки"
    [event] = _rolled(fleet)
    assert eventkit.ack(fleet.s, event)
    assert not (fleet.tmp / "update-rolled-back").exists() and not fleet.s.fleet_rolled_pending()


def test_delivery_does_not_drop_the_mark_of_a_later_rollback(fleet):
    """За время доставки сторож отката положил новую метку — её уведомление ещё впереди."""
    _rolled_run(fleet)
    fleet.s.fleet_on_start()
    _mark(fleet, at="2026-11-11T12:00:00+03:00")
    [event] = _rolled(fleet)
    assert eventkit.ack(fleet.s, event)
    assert marks.rolled_mark(str(fleet.tmp))["at"] == "2026-11-11T12:00:00+03:00"


def test_a_mark_that_cannot_be_marked_taken_is_dropped_as_before(fleet, monkeypatch):
    """Дописать `taken` не вышло — метка уходит сразу, как прежде: второй разбор хода
    хуже потерянного уведомления."""
    _rolled_run(fleet)

    def refuse(*a, **kw):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(jsonfile, "write", refuse)
    fleet.s.fleet_on_start()
    assert len(_rolled(fleet)) == 1 and fleet.run()["state"] == "rolled_back"
    assert not (fleet.tmp / "update-rolled-back").exists()


def test_a_broken_mark_is_not_pending(fleet):
    (fleet.tmp / "update-rolled-back").write_text("{", encoding="utf-8")
    assert not fleet.s.fleet_rolled_pending() and fleet.s.fleet_on_start().notes == []
    assert eventkit.queued(fleet.s) == []
    assert (fleet.tmp / "update-rolled-back").exists(), "битую метку не трогаем — как и прежде"


class _Bot:
    """Telegram, который сначала не отвечает (сеть), потом отвечает."""

    def __init__(self) -> None:
        self.down = True
        self.tries = 0
        self.sent: list[str] = []

    async def send_message(self, chat_id, text, **kw):
        self.tries += 1
        if self.down:
            raise OSError(101, "Network is unreachable")
        self.sent.append(text)
        return object()


async def test_the_fleet_tick_delivers_the_notice_once_telegram_is_back(fleet):
    """Старт — Telegram молчит: метка цела, событие ждёт. Такт набора событие не
    множит; такт интерфейса после возврата связи доставляет его один раз прежним
    текстом, и метка уходит; следующий такт молчит."""
    _rolled_run(fleet)
    bot = _Bot()
    await ls_upd.on_start(fleet.s)
    await eventkit.deliver(fleet.s, bot)
    assert bot.tries == 1 and bot.sent == [] and fleet.s.fleet_rolled_pending()
    await ls_upd.fleet_job(fleet.s)
    assert len(_rolled(fleet)) == 1, "такт набора выпустил событие второй раз"
    bot.down = False
    await eventkit.deliver(fleet.s, bot)
    assert bot.sent == [TEXT] and not fleet.s.fleet_rolled_pending()
    await ls_upd.fleet_job(fleet.s)
    await eventkit.deliver(fleet.s, bot)
    assert bot.sent == [TEXT] and bot.tries == 2, "уведомление пришло второй раз"
