"""Сборка `gw.sshaccess`: три договора одним модулем, свой такт — только доведение смены порта, события записаны
за модулем.

Цена ошибки: сборка роли шлюза не находит исполнителя `sshaccess.*`/`firewall.*` — экран «🛡 SSH-доступ» бота шлюза
падает на каждом открытии; свой такт без шага монитора называет «таблица не на порту» то, что ещё не пробовали.
"""
from __future__ import annotations

from awgbot.agent.firewall import api as firewall_api
from awgbot.agent.gw.sshaccess import api as gw_ssh_api
from awgbot.agent.kernel.sched import OnStart
from awgbot.agent.sshaccess import api as sshaccess_api
from awgbot.agent.roles import GATEWAY_ORDER
from tests5.kit import owner_of
from tests5.kit.events import shipped

from ._make import gw_ssh_stand


def test_the_build_gives_three_contracts_in_the_order_of_the_role(tmp_path):
    st, _, _ = gw_ssh_stand(tmp_path)
    assert [st.name, *[b.name for b in st.extra]] == ["gw.sshaccess", "sshaccess", "firewall"]
    assert st.built.contract is gw_ssh_api.Api
    contracts = {b.name: b.contract for b in st.extra}
    assert contracts["sshaccess"] is sshaccess_api.Api
    assert contracts["firewall"] is firewall_api.Inbound, "на шлюзе исполняется только половина «вход»"
    i = GATEWAY_ORDER.index("gw.sshaccess")
    assert GATEWAY_ORDER[i + 1:i + 3] == ("sshaccess", "firewall")


def test_the_only_tick_of_the_module_finishes_a_port_change_and_runs_on_start(tmp_path):
    st, _, _ = gw_ssh_stand(tmp_path)
    assert [j.name for j in st.built.jobs] == ["gw.sshaccess.change"], "follow — шаг такта монитора, не свой такт"
    assert isinstance(st.built.jobs[0].when, OnStart), "запись, пережившая перезапуск агента, не доводится"
    assert all(not b.jobs for b in st.extra)


def test_the_followed_event_is_the_modules_own_record():
    cat = shipped()
    name = "evt_gateway_ssh_port_followed"
    assert cat.owner(name) == owner_of("gw.sshaccess")
    assert set(cat.variants(name)) == {"followed", "reassert_failed"}
    name = "evt_gateway_ssh_port_change"
    assert cat.owner(name) == owner_of("gw.sshaccess")
    assert set(cat.variants(name)) == {"done", "failed"}
