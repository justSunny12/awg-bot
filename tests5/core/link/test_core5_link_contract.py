"""`link` по договору без исполнения: состав, вид и класс времени, секреты, классы клиентов,
пределы и белый список строк конфига (`conf_check` — чистая функция договора).

Цена ошибки: операция линка, открытая терминалу, — смена ключей линка мимо агента, шлюз
отрезан без следа в базе; ответ с ключами без пометы секрета — закрытый ключ линка в журнале;
строка `PostUp` или `DNS`, пропущенная белым списком, — команда от root на шлюзе по документу
с сервера.
"""
from __future__ import annotations

import os

import pytest

from awgbot.core.link import model as lm
from awgbot.core.link.model import Conf, ConfLine, conf_check

from tests5.kit.core import contract, outcome

OPS = sorted(contract.ops("link"))
S, A, R = "script", "apply", "read"
TABLE = {
    "gw_env": ("read", R, False), "gw_env_put": ("act", A, False), "gw_issued": ("read", R, False),
    "gw_issued_put": ("act", A, False), "gw_join": ("act", S, False), "gw_join_finish": ("act", A, False),
    "gw_link_apply": ("act", S, False), "gw_link_get": ("read", R, True), "gw_reassert": ("act", S, False),
    "gw_rsv_put": ("act", S, False), "gw_rsv_reassert": ("act", S, False), "gw_rsv_state": ("read", R, False),
    "gw_rsv_tg": ("act", S, False), "gw_rsv_transfer": ("read", R, False), "gw_rsv_up": ("act", S, False),
    "gw_state": ("read", R, False), "gw_uplink_begin": ("act", S, False), "gw_uplink_end": ("act", S, False),
    "pair_endpoint_put": ("act", S, False), "pair_join": ("act", S, False), "pair_keys": ("read", R, True),
    "pair_peer_put": ("act", S, False), "pair_rekey": ("act", S, False), "pair_rekey_stage": ("act", S, True),
    "pair_rollback": ("act", S, False), "pair_stage": ("act", S, True), "pair_state": ("read", R, False),
    "slot_join": ("act", S, False), "slot_ping": ("read", A, False), "slot_put": ("act", S, False),
    "slot_rekey": ("act", S, False), "slot_reset": ("act", S, False), "slot_rollback": ("act", S, False),
    "slot_side": ("read", R, True),
}


def test_the_module_has_exactly_the_operations_of_the_table():
    """Режимы строкой (`slot_run`, `pair_run`, `gw_rsv`) сняты: агент называет действие типом."""
    assert set(OPS) == set(TABLE), sorted(set(OPS) ^ set(TABLE))
    assert not {"slot_run", "pair_run", "gw_rsv"} & set(OPS)


@pytest.mark.parametrize("name", OPS)
def test_kind_time_class_and_secret_are_those_of_the_table(name):
    op = f"link.{name}"
    assert (contract.kind(op), contract.time_class(op), contract.secret(op)) == TABLE[name], op


@pytest.mark.parametrize("name", OPS)
def test_classes_are_the_agent_and_for_the_pair_state_the_terminal_too(name):
    want = {"agent", "cli"} if name == "pair_state" else {"agent"}
    assert contract.clients(f"link.{name}") == want


@pytest.mark.parametrize("op, cls", [(f"link.{n}", c) for n in OPS for c in contract.closed_to(f"link.{n}")])
def test_a_closed_class_is_denied_and_nothing_runs(core_system, core_as, op, cls):
    opened: list[int] = []

    def fd():
        opened.append(contract.scratch_fd())
        return opened[-1]
    try:
        caller = core_as(cls)
        caller.hello()
        err = caller.refused(op, **contract.sample_args(op, fd=fd))
    finally:
        for f in opened:
            os.close(f)
    outcome.assert_refusal(err, "denied", "class")
    assert core_system.calls() == []


@pytest.mark.parametrize("cls", ["agent", "cli"])
def test_the_pair_state_reaches_the_executor_for_the_agent_and_the_terminal(core_as, cls):
    """Аварийный путь резерва при остановленном агенте читает линк пары из терминала."""
    try:
        got = core_as(cls).call("link.pair_state", iface="awgpair0")
    except Exception as e:                          # noqa: BLE001
        assert (getattr(e, "name", None), getattr(e, "data", {}).get("why")) != ("denied", "class"), e
    else:
        outcome.check_answer("link.pair_state", got)


def test_the_limits_are_those_of_the_contract():
    assert (lm.UPLINK_WAIT_MAX, lm.PING_COUNT, lm.PING_COUNT_MAX, lm.PING_WAIT_S) == (20, 3, 5, 2)
    assert lm.SCRIPT_S < 120 and lm.GW_SCRIPT_S <= 120, "срок скрипта — внутри класса «скрипт»"


# ── conf_check: белый список ─────────────────────────────────────────────────
def _conf(kind, *lines):
    return Conf(kind=kind, lines=tuple(ConfLine(s, i, k, v) for s, i, k, v in lines))


BASE = (("Interface", 0, "PrivateKey", contract.KEY), ("Interface", 0, "Address", "198.51.100.2/30"),
        ("Peer", 0, "PublicKey", contract.KEY), ("Peer", 0, "AllowedIPs", "198.51.100.1/32"))


@pytest.mark.parametrize("kind, extra", [("link", ("Interface", 0, "Jc", "4")),
                                         ("link", ("Peer", 0, "PersistentKeepalive", "25")),
                                         ("uplink", ("Interface", 0, "Table", "off")),
                                         ("uplink", ("Interface", 0, "MTU", "1380")),
                                         ("uplink", ("Interface", 0, "HeaderProtectionKey", "DUMMY")),
                                         ("rsvlink", ("Interface", 0, "Table", "off"))])
def test_lines_of_the_allow_list_of_their_kind_pass(kind, extra):
    conf_check(_conf(kind, *BASE, extra))


@pytest.mark.parametrize("kind, extra", [("link", ("Interface", 0, "PostUp", "touch /x")),
                                         ("uplink", ("Interface", 0, "PreDown", "touch /x")),
                                         ("link", ("Interface", 0, "DNS", "192.0.2.53")),
                                         ("link", ("Interface", 0, "Table", "off")),
                                         ("link", ("Interface", 0, "MTU", "1380")),
                                         ("link", ("Interface", 0, "HeaderProtectionKey", "DUMMY")),
                                         ("rsvlink", ("Interface", 0, "SaveConfig", "true")),
                                         ("link", ("Peer", 0, "Address", "198.51.100.9/32")),
                                         ("link", ("Interface", 0, "PublicKey", contract.KEY))])
def test_a_key_outside_the_allow_list_of_its_kind_or_section_is_refused(kind, extra):
    with pytest.raises(ValueError):
        conf_check(_conf(kind, *BASE, extra))
