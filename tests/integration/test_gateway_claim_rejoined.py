"""Пометка слота по claim канала после повторного подключения «новым устройством».

Слот получил новое устройство, а аплинк шлюза ещё на прежнем (вопрос об аплинке из
документа не принят): claim шлюза несёт ключ прежнего устройства. Правило приёма —
прежнее: устройство слота сменить можно только в карточке шлюза, отметка придёт,
когда шлюз примет аплинк. Строка журнала канала говорит об этом, а не называет шлюз
«уже назначенным» им самим.
"""
from __future__ import annotations

import base64
import logging
import os

import pytest

from awgbot.agent.slots.mark._claim import SlotHeldByAnother
from awgbot.common import config
from awgbot.domain.services import ServiceError
from awgbot.util import gwsign

pytestmark = pytest.mark.integration

PRIV = base64.b64encode(os.urandom(32)).decode()


@pytest.fixture()
def rejoined(services, fake_awg, make_active_client, monkeypatch):
    """Слот 1 на новом устройстве; аплинк шлюза — прежнее устройство администратора."""
    admin = make_active_client(name="Админ", tg_id=config.ADMIN_ID)
    old = services.add_device(admin.id, "old")
    new = services.add_device(admin.id, "new")
    monkeypatch.setattr(services, "_link_privkey", lambda gw=None: PRIV)
    monkeypatch.setattr(services, "_run_link_script", lambda mode, env=None: None)
    services.db.gateway_add(new.device_id, "awglink", 443, "10.99.99.0/30", slot_id=1)
    return services.db.get_device(old.device_id), services.db.get_device(new.device_id)


def _token(pub: str) -> str:
    return gwsign.sign(PRIV, "claim", pub, host="gw")


def test_the_rule_stays_the_slot_keeps_its_device(services, rejoined):
    old, new = rejoined
    with pytest.raises(SlotHeldByAnother) as e:
        services.gateway_claim(_token(old.public_key))
    assert isinstance(e.value, ServiceError) and e.value.slot_id == 1
    assert services.db.gateway(1).device_id == new.id


def test_the_channel_log_says_the_slot_waits_for_the_uplink(services, rejoined, caplog):
    old, new = rejoined
    with pytest.raises(SlotHeldByAnother) as e:
        services.gateway_claim(_token(old.public_key))
    refusal = str(e.value)
    caplog.set_level(logging.INFO, logger="awgbot.domain.services.gwchannel")
    services.gwlink_claim_in(1, _token(old.public_key))
    lines = [r for r in caplog.records if r.name == "awgbot.domain.services.gwchannel"]
    assert len(lines) == 1, [r.getMessage() for r in lines]
    assert lines[0].args == (1,) and refusal not in lines[0].getMessage(), lines[0].getMessage()
    assert services.db.gateway(1).device_id == new.id


def test_other_refusals_keep_the_prior_line(services, rejoined, caplog):
    """Повтор того же токена (нонс) — прежняя строка с причиной отказа."""
    old, _new = rejoined
    tok = _token(old.public_key)
    with pytest.raises(SlotHeldByAnother):
        services.gateway_claim(tok)
    caplog.set_level(logging.INFO, logger="awgbot.domain.services.gwchannel")
    services.gwlink_claim_in(1, tok)
    lines = [r for r in caplog.records if r.name == "awgbot.domain.services.gwchannel"]
    assert len(lines) == 1 and len(lines[0].args) == 2 and lines[0].args[0] == 1, [r.getMessage() for r in lines]
    assert not isinstance(lines[0].args[1], SlotHeldByAnother)
