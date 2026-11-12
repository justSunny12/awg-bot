"""Сквозной путь событий хоста и ожидания шлюзов после восстановления: место выпуска кладёт
событие в настоящую (строгую) очередь, интерфейс Telegram доставляет его в чат
администратора словами прежней функции текста (со ссылкой на карточку слота, как прежде),
доставленное из очереди уходит, второго выпуска нет.

Цена ошибки: после перевода на очередь администратор получает «шлюз на связи» или «не вышел
на связь» без ссылки на карточку (или с ссылкой на снятый слот), тревога простоя приходит
без письма сразу или дважды за один простой.
"""
from __future__ import annotations

import datetime
import json

import pytest

from awgbot.common import config, settings
from awgbot.proto import events as ev
from awgbot.util import timeutil
from tests import eventkit

pytestmark = pytest.mark.integration

BOT = "awg_events_test_bot"


def _slot(services, make_active_client, slot: int = 2, name: str = "DUMMY-gw") -> dict:
    admin = make_active_client(name="Админ", tg_id=int(config.ADMIN_ID), device_limit=0)
    dev = services.add_device(admin.id, name)
    services.db.gateway_add(dev.device_id, f"awglink{slot}", 8440 + slot, f"10.99.99.{(slot - 1) * 4}/30",
                            slot_id=slot)
    return {"empty": False, "slots": [{"slot": slot, "case": "same", "name": name, "label": "",
                                       "link_if": f"awglink{slot}"}]}


def _sent(bot) -> list[tuple[int, str]]:
    return [(int(r[1]), r[2]) for r in bot.records if r[0] == "send_message"]


def _as_sent(text: str) -> str:
    """Прежнее уведомление так и уходило: ссылкам на экраны — метка нового сообщения (рассылка)."""
    from awgbot.bot import links
    return links.mark_new(text)


async def test_a_gateway_back_after_a_restore_reads_as_the_former_notice(services, make_active_client, fake_bot,
                                                                         monkeypatch):
    from awgbot.domain.notices import backup as nb
    monkeypatch.setattr(services, "bot_username", BOT, raising=False)
    report = _slot(services, make_active_client)
    services.restore_wait_start(report)
    eventkit.take(services)
    want = nb.gateway_back(services._wait_ref(2, report["slots"][0]))
    assert services.restore_wait_hello(2) == []
    await eventkit.deliver(services, fake_bot)
    assert _sent(fake_bot) == [(int(config.ADMIN_ID), _as_sent(want))], _sent(fake_bot)
    assert f"t.me/{BOT}?start=" in want, "у заведённого слота прежняя строка — со ссылкой на карточку"
    assert eventkit.queued(services) == [] and services.restore_wait_hello(2) == [] and eventkit.queued(services) == []


async def test_a_gateway_not_back_reads_as_the_former_notice(services, make_active_client, fake_bot, monkeypatch):
    from awgbot.domain.notices import backup as nb
    monkeypatch.setattr(services, "bot_username", BOT, raising=False)
    report = _slot(services, make_active_client)
    services.restore_wait_start(report)
    eventkit.take(services)
    w = json.loads(services.db.get_state("restore_wait"))
    w["at"] = timeutil.to_iso(timeutil.shift(timeutil.now(), -16 * 60))
    services.db.set_state("restore_wait", json.dumps(w))
    rec = report["slots"][0]
    want = nb.gateway_not_back(services._wait_ref(2, rec), empty=False, link_if=rec["link_if"],
                               bot=services._wait_bot(2), no_bot=services._wait_no_bot(2))
    assert services.restore_wait_tick() == []
    await eventkit.deliver(services, fake_bot)
    assert _sent(fake_bot) == [(int(config.ADMIN_ID), _as_sent(want))], _sent(fake_bot)
    assert eventkit.queued(services) == []


async def test_the_sustained_downtime_reads_as_the_former_alert_and_waits_for_the_channel(services, fake_bot):
    """Канал не ответил — тревога ждёт в очереди, второй не выпускается; дошла — словами прежнего
    алерта."""
    from awgbot.render import interface as iface
    minutes = settings.get_int("app.monitoring.service_failure_alert_minutes", 5)
    services.service_failure_alerts(False)
    services.db.set_state("service_down_since",
                          timeutil.to_iso(timeutil.now() - datetime.timedelta(minutes=minutes + 1)))
    services.service_failure_alerts(False)
    [alert] = eventkit.queued(services, ev.evt_interface_service_stayed_down)
    assert eventkit.ack(services, alert, "failed_network")
    assert services.service_failure_alerts(False) == []
    assert eventkit.queued(services, ev.evt_interface_service_stayed_down) == [alert]
    await eventkit.deliver(services, fake_bot)
    assert _sent(fake_bot) == [(int(config.ADMIN_ID), iface.service_stayed_down(minutes))], _sent(fake_bot)
    assert eventkit.queued(services) == []
