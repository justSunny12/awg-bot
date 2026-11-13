"""E2E: лимиты трафика — лимит устройства, доп.квота, каскадный блок пользователя."""
import pytest

from awgbot.agent.blocks import ClientBlock, DeviceBlock
from awgbot.common import settings
from tests import eventto

pytestmark = pytest.mark.e2e


def test_device_limit_exceeded_blocks_device(services, fake_awg, make_active_client):
    client = make_active_client(tg_id=600)
    dc = services.add_device(client.id, "d")
    services.set_device_traffic_limit(dc.device_id, 100)
    services.db.add_traffic_bulk([(dc.device_id, 60, 60)])          # 120 > 100
    said = eventto.heard(services, services.check_traffic_limits)
    dev = services.db.get_device(dc.device_id)
    assert int(dev.block_reason) & int(DeviceBlock.TRAFFIC_USER)
    assert dc.address in fake_awg.blocked
    assert any(tg == 600 for _, tg in said)


def test_device_warn_at_80_percent(services, make_active_client):
    client = make_active_client(tg_id=601)
    dc = services.add_device(client.id, "d")
    services.set_device_traffic_limit(dc.device_id, 100)
    services.db.add_traffic_bulk([(dc.device_id, 50, 35)])          # 85 → ≥80%, но <100
    said = eventto.heard(services, services.check_traffic_limits)
    dev = services.db.get_device(dc.device_id)
    assert int(dev.block_reason) & int(DeviceBlock.TRAFFIC_USER) == 0   # ещё не заблокирован
    assert any(tg == 601 for _, tg in said)                # но предупреждён


def test_client_total_first_over_grants_bonus(services, make_active_client):
    client = make_active_client(tg_id=602)
    dc = services.add_device(client.id, "d")
    services.set_client_traffic_limit(client.id, 100)
    services.db.add_traffic_bulk([(dc.device_id, 70, 60)])          # 130 > 100, доп.квоты ещё не было
    services.check_traffic_limits()
    fresh = services.db.get_client(client.id)
    assert fresh.bonus_granted_month == 1                  # выдана разовая доп.квота
    # ожидание — по действующему правилу бонуса, в каком бы формате оно ни стояло в conf
    from awgbot.domain.services.traffic import bonus
    assert fresh.bonus_bytes == bonus.bytes_for(bonus.current(settings), 100)
    assert int(fresh.block_reason) & int(ClientBlock.TRAFFIC_CLIENT) == 0   # ещё не блок


def test_client_cascade_block_after_bonus_exhausted(services, fake_awg, make_active_client):
    client = make_active_client(tg_id=603)
    dc = services.add_device(client.id, "d")
    services.set_client_traffic_limit(client.id, 100)
    # эмулируем «доп.квота уже выдана и исчерпана»
    services.db.update_client_fields(client.id, bonus_granted_month=1, bonus_bytes=0)
    services.db.add_traffic_bulk([(dc.device_id, 70, 60)])          # 130 > 100
    services.check_traffic_limits()
    fresh = services.db.get_client(client.id)
    dev = services.db.get_device(dc.device_id)
    assert int(fresh.block_reason) & int(ClientBlock.TRAFFIC_CLIENT)
    assert int(dev.block_reason) & int(DeviceBlock.TRAFFIC_CLIENT)
    assert dc.address in fake_awg.blocked

    # поднятие лимита пользователя → снятие каскада с пользователя и устройств
    services.set_client_traffic_limit(client.id, 0)        # безлимит
    fresh = services.db.get_client(client.id)
    dev = services.db.get_device(dc.device_id)
    assert int(fresh.block_reason) & int(ClientBlock.TRAFFIC_CLIENT) == 0
    assert int(dev.block_reason) & int(DeviceBlock.TRAFFIC_CLIENT) == 0
    assert dc.address not in fake_awg.blocked


def test_client_and_device_limits_independent(services, make_active_client):
    # каскадный TRAFFIC_CLIENT и собственный TRAFFIC_USER — разные биты
    client = make_active_client(tg_id=604)
    dc = services.add_device(client.id, "d")
    services._device_set_block(dc.device_id, DeviceBlock.TRAFFIC_USER)
    services._device_set_block(dc.device_id, DeviceBlock.TRAFFIC_CLIENT)
    # поднятие лимита пользователя снимает только каскад, не свой лимит устройства
    services.set_client_traffic_limit(client.id, 0)
    dev = services.db.get_device(dc.device_id)
    assert int(dev.block_reason) & int(DeviceBlock.TRAFFIC_CLIENT) == 0
    assert int(dev.block_reason) & int(DeviceBlock.TRAFFIC_USER)   # остался
