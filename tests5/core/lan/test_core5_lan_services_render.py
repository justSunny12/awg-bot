"""Входной файл помощника записей соседей на шлюзе (`lan.services_put`) — тем же рендером, что файл
резолвера администратора на сервере (`tests5/core/dns/test_core5_dns_records_render.py`): две записи с
одной меткой уникализуются одинаково на обеих сторонах.

Цена ошибки: своя копия рендера у шлюза разошлась бы с сервером при первой правке одной из них.
"""
from __future__ import annotations

import pytest

from awgbot.core.dns.model import lines_ok
from awgbot.core.lan.model import DOMAIN_S
from tests5.core.dns.test_core5_dns_records_render import HOSTS, INSTANCES, NETS, TWINS, unique_records
from tests5.core.lan import _make as mk
from tests5.kit.core import outcome

INPUT = "/var/lib/awg-gw/peer-services.conf.new"      # входной файл помощника — его нынешнее место


@pytest.fixture()
def helpers(core_system, core_gateway):
    mk.install(core_system)
    return core_system


def test_two_records_with_one_label_are_made_unique_in_the_helper_input(helpers, core_as):
    mk.answer(helpers, mk.SERVICES, out="записи SMB применены: 2\n")
    agent = core_as("agent")
    job = agent.call("lan.services_put", services=TWINS, nets=NETS).job
    outcome.assert_ran(mk.wait_job(agent, job, "lansvc", DOMAIN_S), "ok", how="done")
    text = helpers.read(INPUT).decode()
    assert unique_records(text) == (HOSTS, INSTANCES), text
    assert lines_ok(text)
