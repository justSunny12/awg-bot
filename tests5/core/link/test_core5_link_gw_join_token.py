"""Полная обвязка после сопряжения (`gw_join_finish`) над линком на ключах токена: прогон не начинается.

Цена ошибки: между чтением агента и прогоном пришла новая команда подключения и поставила линк по токену с
карантином; прогон `JOIN_FINISH=1` снял бы карантин с линка, которому код ещё не введён, — шлюз открыт серверу,
которого администратор не подтвердил.
"""
from __future__ import annotations

import pytest

from awgbot.core.job.model import WAIT_MAX
from awgbot.core.link.model import JOIN_FINISH_S, GwEnv

from tests5.core.link import _make as mk
from tests5.kit.core import outcome
from tests5.kit.core.system import AWG_DIR

HEAD = f"# awg-bot: контракт линка 7\n[Interface]\nPrivateKey = {mk.PRIV}\nAddress = 198.51.100.2/30\n\n"
ON_TOKEN = HEAD + f"[Peer]\nPublicKey = {mk.PEER_PUB}\nAllowedIPs = 198.51.100.0/30\nEndpoint = 203.0.113.1:51001\n"
KEYED = HEAD + (f"[Peer]\nPublicKey = {mk.PEER_PUB}\nAllowedIPs = 192.0.2.0/24, 198.51.100.0/30\n"
                "Endpoint = 203.0.113.1:51001\n")


@pytest.fixture()
def scripts(core_system, core_gateway):
    mk.install(core_system)
    core_system.install("systemctl")
    return core_system


def _finish(agent, job):
    for _ in range(JOIN_FINISH_S // WAIT_MAX + 2):
        got = agent.call("job.wait", id=job, seconds=WAIT_MAX)
        if got.ran is not None:
            assert got.kind == "gwjoin", got
            return got.ran
    raise AssertionError("задание gwjoin не кончилось")


def _modes(system):
    return [c.args[0] for c in system.calls(mk.GW)]


def test_a_link_back_on_the_token_keys_refuses_with_pairing_and_runs_nothing(scripts, core_as):
    scripts.file(f"{AWG_DIR}/awglink.conf", ON_TOKEN, 0o600)
    agent = core_as("agent")
    job = agent.call("link.gw_join_finish", channel_port=8443, extra=GwEnv(client_subnet="192.0.2.0/24")).job
    outcome.assert_ran(_finish(agent, job), "refused", why="pairing")
    assert _modes(scripts) == [], "полная обвязка пошла над линком на ключах токена"


def test_a_link_on_the_permanent_keys_runs_the_full_setup(scripts, core_as):
    scripts.file(f"{AWG_DIR}/awglink.conf", KEYED, 0o600)
    mk.answer(scripts, mk.GW, out="готово\n")
    agent = core_as("agent")
    job = agent.call("link.gw_join_finish", channel_port=8443, extra=GwEnv(client_subnet="192.0.2.0/24")).job
    outcome.assert_ran(_finish(agent, job), "ok", how="done")
    assert _modes(scripts) == ["--apply"]


def test_a_new_command_between_the_read_and_the_run_is_seen_under_the_lock(scripts, core_as):
    """Агент читал линк на постоянных ключах; к прогону стоит линк по токену — решает файл под замком."""
    scripts.file(f"{AWG_DIR}/awglink.conf", KEYED, 0o600)
    agent = core_as("agent")
    assert agent.call("link.gw_link_get", kind="link") is not None
    scripts.file(f"{AWG_DIR}/awglink.conf", ON_TOKEN, 0o600)
    job = agent.call("link.gw_join_finish", channel_port=None, extra=GwEnv()).job
    outcome.assert_ran(_finish(agent, job), "refused", why="pairing")
    assert _modes(scripts) == []
