"""`link`, сторона шлюза: снятое значение строки юнита обвязки пустеет на месте, откат
транзакции аплинка и правки строк агентом возвращает текст юнита байт в байт, пустая строка
читается как «не задано».

Цена ошибки: откат, удаливший пустую строку, которую пишет скрипт, — текст юнита после отказа
отличается от прежнего, следующий прогон скрипта переписывает юнит и перечитывает юниты
(`daemon-reload`) без нужды; снятая строка `ADMIN_IPS` — скрипт подставляет вместо неё список
SSH-доступа снаружи; пустая строка, прочитанная как значение, — агент считает заданным то, чего
нет (пустой список устройств администратора вместо «не задано», режим локальной сети
«выключен» вместо «не задан»).
"""
from __future__ import annotations

import pytest

from awgbot.core.link.gw_env import env_for_script, env_of, rewrite
from awgbot.core.link.model import GwEnv, UplinkKeys

from tests5.core.link import _make as mk
from tests5.kit.core import outcome

OLD_PREV = mk.keys(0x56)
HEAD = ("[Unit]\nDescription=awg link gw\n\n[Service]\nType=oneshot\nRemainAfterExit=yes\n"
        "Environment=CLIENT_SUBNET=192.0.2.0/24\nEnvironment=LINK_IF=awglink1\n")
EXEC = "ExecStart=/usr/local/sbin/routing-gw-setup.sh\n"
TAIL = "Environment=LAN_MODE=0\n" + EXEC + "\n[Install]\nWantedBy=multi-user.target\n"
QUOTED_BY_SCRIPT = frozenset({"ADMIN_IPS", "LAN_SUBNETS", "PEER_LAN_NETS"})


@pytest.fixture()
def scripts(core_system, core_gateway):
    mk.install(core_system)
    core_system.install("systemctl")
    return core_system


def _line(key: str, value: str, quoted: bool) -> str:
    return f'Environment="{key}={value}"\n' if quoted else f"Environment={key}={value}\n"


def _unit(pub: str | None, prev: str | None, quoted: bool) -> str:
    """Юнит со строками ключей: `None` — строки нет, `""` — пустая строка, как её пишет скрипт."""
    keys = "".join(_line(k, v, quoted) for k, v in (("GATEWAY_PUBKEY", pub), ("GATEWAY_PREV_PUBKEY", prev))
                   if v is not None)
    return HEAD + keys + TAIL


def _script_unit(values: dict[str, str], form: str) -> str:
    """Юнит в виде шаблона скрипта: все строки окружения на месте, незаданные — пустые. `form`:
    `script` — кавычки там, где их ставит скрипт; `bare`/`quoted` — у всех строк одинаково."""
    order = ("CLIENT_SUBNET", "LINK_IF", "ADMIN_IPS", "GATEWAY_PUBKEY", "GATEWAY_PREV_PUBKEY", "LAN_MODE",
             "LAN_SUBNETS", "RESOLVER", "PEER_LAN_NETS", "LINK_CHANNEL_PORT")
    lines = "".join(_line(k, values.get(k, ""), k in QUOTED_BY_SCRIPT if form == "script" else form == "quoted")
                    for k in order)
    return ("[Unit]\nDescription=awg link gw\n\n[Service]\nType=oneshot\nRemainAfterExit=yes\n" + lines
            + "Environment=AWG_GW_UNIT_RUN=1\nEnvironmentFile=-/etc/awg-gw/firewall.env\n" + EXEC
            + "TimeoutStartSec=15min\n\n[Install]\nWantedBy=multi-user.target\n")


def _uplink_round(scripts, core_as, keys: UplinkKeys, restore: UplinkKeys) -> str:
    """Начало транзакции аплинка с ключами `keys`, откат прежними `restore`; ответ — текст юнита."""
    agent = core_as("agent")
    before = scripts.read(mk.UNIT).decode()
    mk.answer(scripts, mk.GW, out="uplink: installed\n")
    outcome.assert_ran(agent.call("link.gw_uplink_begin", conf=mk.conf("uplink"), uplink_if="awg0", keys=keys,
                                  wait=5), "ok", how="installed")
    assert scripts.read(mk.UNIT).decode() != before, "начало не записало ключи"
    mk.answer(scripts, mk.GW, out="uplink: reverted\n")
    outcome.assert_ran(agent.call("link.gw_uplink_end", uplink_if="awg0", commit=False, restore=restore), "ok",
                       how="reverted")
    return scripts.read(mk.UNIT).decode()


# (ключ, прежний ключ) в юните до транзакции; строки, которые начало поставило заново
CASES = {
    "both": (mk.PUB, OLD_PREV, ()),
    "prev_blank": (mk.PUB, "", ()),
    "both_blank": ("", "", ()),
    "prev_absent": (mk.PUB, None, ("GATEWAY_PREV_PUBKEY",)),
    "key_absent": (None, None, ("GATEWAY_PUBKEY",)),
}


@pytest.mark.parametrize("quoted", [False, True], ids=["bare", "quoted"])
@pytest.mark.parametrize("case", list(CASES))
def test_a_reverted_transaction_returns_the_lines_it_found_and_leaves_its_own_blank(scripts, core_as, case,
                                                                                     quoted):
    """Стоящие строки возвращаются байт в байт; строка, которой не было (юнит не от скрипта), —
    пустая там, куда её поставило начало: значение то же, «не задано»."""
    pub, prev, added = CASES[case]
    before = _unit(pub, prev, quoted)
    scripts.file(mk.UNIT, before)
    # агент: новый ключ, прежним — нынешний; журнал помнит прочитанное (пустое — «нет»)
    after = _uplink_round(scripts, core_as, UplinkKeys(pub=mk.PEER_PUB, prev_pub=pub or None),
                          UplinkKeys(pub=pub or None, prev_pub=prev or None))
    assert after == before.replace(EXEC, "".join(f'Environment="{k}="\n' for k in added) + EXEC)
    assert env_of(after) == env_of(before)


@pytest.mark.parametrize("keys", [(mk.PUB, OLD_PREV), (mk.PUB, ""), ("", "")], ids=["both", "prev_blank", "blank"])
def test_a_reverted_transaction_returns_a_script_written_unit_byte_for_byte(scripts, core_as, keys):
    pub, prev = keys
    before = _script_unit({"CLIENT_SUBNET": "192.0.2.0/24", "LINK_IF": "awglink1", "LAN_MODE": "0",
                           "GATEWAY_PUBKEY": pub, "GATEWAY_PREV_PUBKEY": prev}, "script")
    scripts.file(mk.UNIT, before)
    after = _uplink_round(scripts, core_as, UplinkKeys(pub=mk.PEER_PUB, prev_pub=pub or None),
                          UplinkKeys(pub=pub or None, prev_pub=prev or None))
    assert after == before


@pytest.mark.parametrize("form", ["script", "bare", "quoted"])
def test_an_agent_edit_reverted_with_its_own_answer_returns_the_unit_byte_for_byte(scripts, core_as, form):
    """Откат правки строк агентом — той же правкой с прежними значениями и незаданными полями ответа."""
    before = _script_unit({"CLIENT_SUBNET": "192.0.2.0/24", "LINK_IF": "awglink1", "LAN_MODE": "1",
                           "LAN_SUBNETS": "192.0.2.0/25", "RESOLVER": "198.51.100.53"}, form)
    scripts.file(mk.UNIT, before)
    agent = core_as("agent")
    got = agent.call("link.gw_env_put", patch=GwEnv(admin_ips=("192.0.2.10",), peer_lan_nets=("203.0.113.0/24",),
                                                    resolver="198.51.100.54"), drop=("lan_subnets",))
    assert got.changed and set(got.dropped) == {"admin_ips", "peer_lan_nets"}, got
    assert scripts.read(mk.UNIT).decode() != before
    back = agent.call("link.gw_env_put", patch=got.prev, drop=got.dropped)
    assert back.changed, back
    assert scripts.read(mk.UNIT).decode() == before


@pytest.mark.parametrize("quoted", [False, True], ids=["bare", "quoted"])
def test_a_dropped_value_empties_the_standing_line_in_its_own_form(quoted):
    got = rewrite(_unit(mk.PUB, OLD_PREV, quoted), {"GATEWAY_PREV_PUBKEY": None, "RESOLVER": None})
    assert got == _unit(mk.PUB, "", quoted), "строка снята, сменила вид или появилась лишняя"


def test_a_dropped_value_of_a_missing_line_adds_nothing():
    assert rewrite(_unit(mk.PUB, None, False), {"GATEWAY_PREV_PUBKEY": None}) == _unit(mk.PUB, None, False)


@pytest.mark.parametrize("quoted", [False, True], ids=["bare", "quoted"])
def test_a_blank_line_reads_as_not_set(scripts, core_as, quoted):
    blank = ("GATEWAY_PUBKEY", "GATEWAY_PREV_PUBKEY", "ADMIN_IPS", "LAN_MODE", "LAN_SUBNETS", "RESOLVER",
             "LINK_CHANNEL_PORT")
    text = HEAD + "".join(_line(k, "", quoted) for k in blank) + EXEC
    scripts.file(mk.UNIT, text)
    got = core_as("agent").call("link.gw_env")
    assert got == GwEnv(client_subnet="192.0.2.0/24", link_if="awglink1"), got
    assert env_of(text) == got
    assert set(env_for_script(got)) == {"CLIENT_SUBNET", "LINK_IF"}
