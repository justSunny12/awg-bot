"""Сборка агента на шлюзе (awgbot/agent/gwserver.py, awgbot/domain/gateway/agentwire.py):
идентичность и права над базой шлюза; профилей и устройств у него нет.

Цена ошибки: администратор, названный шлюзу сопряжением, не опознаётся как администратор —
команды терминала шлюза и вопросы человеку остаются без прав; сборка, собранная дважды,
— два кэша и два набора замков над одной базой.
"""
from __future__ import annotations

import pytest

from awgbot.common import config
from awgbot.domain.gateway import GatewayServices
from awgbot.domain.services import agentwire

pytestmark = pytest.mark.unit


@pytest.fixture()
def gw(db):
    db.admin_sync(config.ADMIN_ID)
    return GatewayServices(db)


def test_the_gateway_agent_is_built_once_over_the_gateway_base(gw):
    agent = gw.agent
    assert agent is gw.agent and agent.kernel is gw.db._kernel


def test_the_admin_named_by_the_environment_is_the_admin_for_the_agent(gw):
    admin = gw.agent.identity.admin()
    assert admin is not None and str(config.ADMIN_ID) in {b.subject for b in admin.bindings if b.provider == "telegram"}
    for actor in (f"telegram:{config.ADMIN_ID}", "cli:root"):
        with agentwire.acting(actor):
            who = gw.agent.access.whoami()
        assert "admin" in who.roles and who.profile is None and who.held == [], who


def test_a_stranger_has_no_roles_on_the_gateway(gw):
    with agentwire.acting("telegram:999001"):
        who = gw.agent.access.whoami()
    assert who.roles == [] and who.participant is None
