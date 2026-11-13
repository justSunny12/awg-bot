"""
Следствия подписки в причинах блокировки и счётчиках — прежнее правило после
перевода портов модуля подписок на модули блокировок и трафика.

Что стережём: истечение срока закрывает профиль и все его устройства (и в
ядре), продление открывает и закрывает эпизод блокировки строкой истории;
приостановка ставит причину профилю одним битом, без эпизода (она живёт в
записи приостановки), и закрывает устройства; выход из неё открывает их без
строки истории. Новый период обнуляет счётчики периода всех записей профиля —
обеих строк пары переезда и устройства в слоте шлюза, — месячные не трогает,
чужие профили не трогает.

Цена ошибки: истёкший профиль с открытым устройством — бесплатный доступ;
продлённый с закрытым — человек заплатил и без связи; эпизод блокировки на
каждую приостановку — история профиля засорена «блокировками», которых не
было; счётчик периода, не обнулённый на одной строке, — человек видит
расход прошлого периода в новом.
"""
from __future__ import annotations

import datetime

import pytest

from awgbot.agent.blocks import ClientBlock, DeviceBlock
from awgbot.agent.blocks.ops import UNBLOCKED
from awgbot.util import timeutil
from tests import eventto
from tests.integration._migration_common import _twin

pytestmark = pytest.mark.integration


def _block_history(services, client_id: int) -> list[tuple]:
    with services.db._tx() as c:
        return [tuple(r) for r in c.execute(
            "SELECT block_reason, close_reason FROM client_block_histories WHERE client_id = ? ORDER BY id",
            (client_id,)).fetchall()]


def _expire(services, client_id: int) -> None:
    past = timeutil.to_iso(timeutil.now() - datetime.timedelta(days=1))
    services.db.update_client_fields(client_id, period_end=past)
    services.check_expiry()


def _counters(services, device_id: int) -> tuple[int, int, int, int]:
    d = services.db.get_device(device_id)
    return (int(d.traffic.rx_month), int(d.traffic.tx_month), int(d.traffic.rx_period), int(d.traffic.tx_period))


# ── истечение и продление ────────────────────────────────────────────────────

def test_expiry_closes_the_profile_and_its_devices_and_renewal_opens_them_with_one_episode(
        services, fake_awg, make_active_client):
    c = make_active_client(name="e", tg_id=7401, period_kind="month")
    a = services.add_device(c.id, "phone")
    b = services.add_device(c.id, "laptop")
    _expire(services, c.id)
    assert int(services.db.get_client(c.id).block_reason) & int(ClientBlock.EXPIRY)
    for dc in (a, b):
        assert int(services.db.get_device(dc.device_id).block_reason) & int(DeviceBlock.EXPIRY)
        assert dc.address in fake_awg.blocked, "истёкший профиль с открытым устройством в ядре"
    assert _block_history(services, c.id) == [], "эпизод закрыт до снятия причины"
    services.extend_period(c.id, "month", keep_remainder=False)
    assert int(services.db.get_client(c.id).block_reason) == 0
    for dc in (a, b):
        assert int(services.db.get_device(dc.device_id).block_reason) == 0
        assert dc.address not in fake_awg.blocked, "продлён, а устройство закрыто в ядре"
    assert _block_history(services, c.id) == [(int(ClientBlock.EXPIRY), UNBLOCKED)], \
        "снятие последней причины не закрыло эпизод блокировки ровно одной строкой"


def test_a_second_expiry_tick_changes_nothing(services, fake_awg, make_active_client):
    c = make_active_client(name="e2", tg_id=7402, period_kind="month")
    dc = services.add_device(c.id, "phone")
    _expire(services, c.id)
    before = (int(services.db.get_client(c.id).block_reason), int(services.db.get_device(dc.device_id).block_reason))
    assert eventto.heard(services, services.check_expiry) == [], "повторный такт сообщил об истечении снова"
    assert (int(services.db.get_client(c.id).block_reason),
            int(services.db.get_device(dc.device_id).block_reason)) == before


# ── приостановка ─────────────────────────────────────────────────────────────

def test_pause_marks_the_profile_without_an_episode_and_closes_its_devices(services, fake_awg, make_active_client):
    c = make_active_client(name="v", tg_id=7403, period_kind="year")
    dc = services.add_device(c.id, "phone")
    ok, _reserved, _notes, _code = services.enter_pause(c.id, 3)
    assert ok
    assert int(services.db.get_client(c.id).block_reason) == int(ClientBlock.PAUSED)
    assert int(services.db.get_device(dc.device_id).block_reason) == int(DeviceBlock.PAUSED)
    assert dc.address in fake_awg.blocked
    ok, _days, _end, _notes = services.exit_pause(c.id, auto=False)
    assert ok
    assert int(services.db.get_client(c.id).block_reason) == 0
    assert int(services.db.get_device(dc.device_id).block_reason) == 0
    assert dc.address not in fake_awg.blocked, "приостановка снята, а устройство закрыто в ядре"
    assert _block_history(services, c.id) == [], "приостановка записана в историю блокировок"


def test_leaving_a_pause_keeps_the_other_reasons_of_the_profile(services, fake_awg, make_active_client):
    """Причина приостановки снимается одна: свой предел устройства и причина
    профиля по трафику остаются, устройство в ядре закрыто."""
    c = make_active_client(name="w", tg_id=7404, period_kind="year")
    dc = services.add_device(c.id, "phone")
    services._client_set_block(c.id, ClientBlock.TRAFFIC_CLIENT)
    services._device_set_block(dc.device_id, DeviceBlock.TRAFFIC_USER)
    assert services.enter_pause(c.id, 3)[0]
    assert services.exit_pause(c.id, auto=False)[0]
    assert int(services.db.get_client(c.id).block_reason) == int(ClientBlock.TRAFFIC_CLIENT)
    assert int(services.db.get_device(dc.device_id).block_reason) == int(DeviceBlock.TRAFFIC_USER)
    assert dc.address in fake_awg.blocked


# ── счётчики нового периода ──────────────────────────────────────────────────

def test_a_new_period_zeroes_the_period_counters_of_both_pair_rows_only(services, mig, make_active_client):
    c = make_active_client(name="x", tg_id=7405, period_kind="month")
    other = make_active_client(name="y", tg_id=7406, period_kind="month")
    d = services.add_device(c.id, "phone").device_id
    o = services.add_device(other.id, "phone").device_id
    services.migration_start()
    twin = _twin(services, d).id
    services.db.add_traffic_bulk([(d, 10, 20), (twin, 30, 40), (o, 50, 60)])
    services.extend_period(c.id, "month", keep_remainder=False)
    assert _counters(services, d) == (10, 20, 0, 0), "месячные тронуты или периодные не обнулены"
    assert _counters(services, twin) == (30, 40, 0, 0), "двойник переезда сохранил расход прошлого периода"
    assert _counters(services, o) == (50, 60, 50, 60), "обнулены счётчики чужого профиля"


def test_a_new_period_zeroes_the_period_counters_of_a_gateway_slot_device_too(services, make_active_client):
    c = make_active_client(name="z", tg_id=7407, period_kind="month")
    phone = services.add_device(c.id, "phone").device_id
    pi = services.add_device(c.id, "pi").device_id
    services.db.gateway_add(pi, "awglink", 443, "10.99.99.0/30", slot_id=1)
    services.db.add_traffic_bulk([(phone, 1, 2), (pi, 3, 4)])
    services.extend_period(c.id, "month", keep_remainder=False)
    assert _counters(services, phone) == (1, 2, 0, 0)
    assert _counters(services, pi) == (3, 4, 0, 0), "устройство в слоте шлюза сохранило счётчики периода"
