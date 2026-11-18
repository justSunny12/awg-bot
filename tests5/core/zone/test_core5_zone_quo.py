"""Зонды кворума (обе роли): `quo_state`, `quo_up`, `quo_down`, `quo_wipe` — шаги самой службы
хоста программами `ip`, `awg`, `nft` в пространстве зондов, без скрипта.

Цена ошибки: закрытый ключ зонда в аргументах или окружении программы — виден в `ps`; файл
конфига зонда не 0600 или оставшийся после отказа — ключ лежит на диске; отказ подъёма,
принятый за успех, — голоса нет, а агент считает зонд поднятым и кворум «видит» сторону, до
которой не достучаться; «стоял с тем же конфигом» перепутан с «поднят заново» — агент
перезапускает зонд каждый такт и рвёт рукопожатие.
"""
from __future__ import annotations

import pytest

from awgbot.core.zone.model import QuoEnv, QuoState

from tests5.core.zone import _make as mk
from tests5.kit.core import outcome


@pytest.fixture()
def quo(core_system):
    mk.quo_programs(core_system)
    return core_system


def _up(core_as, name="awgqah", **over):
    return core_as("agent").call("zone.quo_up", env=mk.QUO, name=name, probe=mk.probe(**over), port=None)


@pytest.mark.parametrize("role", ["server", "gateway"])
def test_without_the_namespace_there_are_no_probes(quo, core_as, role):
    """Пространства нет — `ns=False`, интерфейсов нет; это ответ, а не отказ."""
    got = core_as("agent").call("zone.quo_state", env=QuoEnv(role=role, port=8789))
    assert got == QuoState(ns=False, ifaces=()), got


def test_up_keeps_the_key_only_in_a_private_file_and_never_in_arguments(quo, core_as):
    got = _up(core_as)
    outcome.assert_ran(got, "ok")
    assert got.how in ("up", "same"), got
    found = mk.files_with(quo, mk.PROBE_PRIV)
    assert len(found) == 1, f"ключ зонда лежит не в одном конфиге: {found}"
    assert quo.mode(found[0]) == 0o600, oct(quo.mode(found[0]))
    parent = found[0].rsplit("/", 1)[0]
    assert quo.mode(parent) == 0o700, f"каталог конфигов зондов {parent} открыт: {oct(quo.mode(parent))}"
    mk.no_secret_in_args(quo, mk.PROBE_PRIV, mk.PEER_PSK)
    assert quo.calls(mk.SCRIPT) == [], "зонды ушли в скрипт"


def test_the_same_probe_again_is_same_and_updates_only_the_table(quo, core_as):
    outcome.assert_ran(_up(core_as), "ok")
    before = len(quo.calls("awg"))
    got = _up(core_as)
    outcome.assert_ran(got, "ok", how="same")
    assert len(quo.calls("awg")) == before, "тот же конфиг — интерфейс тронут заново, рукопожатие рвётся"
    assert quo.calls("nft"), "таблица зондов не переписана"


def test_two_probes_keep_their_own_configs(quo, core_as):
    _up(core_as, "awgqah")
    other = mk.key(0x67)
    _up(core_as, "awgqbr", priv=other, allowed="198.51.100.2")
    assert len(mk.files_with(quo, mk.PROBE_PRIV)) == 1 and len(mk.files_with(quo, other)) == 1


@pytest.mark.parametrize("name", ["awg0", "eth0", "awgpair", "awglink1"])
def test_a_name_not_of_a_probe_is_arg_shape_and_writes_nothing(quo, core_as, name):
    got = _up(core_as, name)
    outcome.assert_ran(got, "refused", why="arg_shape")
    assert mk.files_with(quo, mk.PROBE_PRIV) == []


def test_without_awg_tools_up_is_tool_missing_and_writes_nothing(quo, core_as):
    quo.uninstall("awg")
    outcome.assert_ran(_up(core_as), "refused", why="tool_missing")
    assert mk.files_with(quo, mk.PROBE_PRIV) == []


def test_a_table_nft_refused_is_nft_rejected(quo, core_as):
    quo.program("nft", err="Error: syntax error\n", code=1)
    outcome.assert_ran(_up(core_as), "refused", why="nft_rejected")


def test_an_interface_that_did_not_come_up_leaves_no_key_behind(quo, core_as):
    quo.program("ip", err="RTNETLINK answers: Operation not supported\n", code=2, args=["link", "add"])
    got = _up(core_as)
    outcome.assert_ran(got, "refused")
    assert got.why in ("link_down", "netns"), got
    assert mk.files_with(quo, mk.PROBE_PRIV) == [], "после отказа подъёма файл с ключом зонда остался"


@pytest.mark.parametrize("endpoint", ["203.0.113.5", "203.0.113.5:0", "203.0.113.5:443\nPostUp = id",
                                      "203.0.113.5:443 x", "-vps.example.org:443", ""])
def test_an_endpoint_out_of_shape_never_reaches_a_file(quo, core_as, endpoint):
    """Endpoint ложится строкой в конфиг: перевод строки дал бы директиву от root. Не по
    форме — отказ операции `invalid`: ничего не тронуто, ни одна программа не запущена."""
    err = core_as("agent").refused("zone.quo_up", env=mk.QUO, name="awgqah", probe=mk.probe(endpoint=endpoint),
                                   port=None)
    assert err.name == "invalid", err
    assert mk.files_with(quo, mk.PROBE_PRIV) == []
    assert quo.calls() == []


@pytest.mark.parametrize("opt", [("Jc", "4; PostUp = id"), ("H1", "x"), ("I1", "<zz 1>\nPostUp = id"),
                                 ("PostUp", "id")])
def test_a_parameter_out_of_shape_is_invalid_and_touches_nothing(quo, core_as, opt):
    from awgbot.core.iface.model import Opt
    err = core_as("agent").refused("zone.quo_up", env=mk.QUO, name="awgqah", probe=mk.probe(opts=(Opt(*opt),)),
                                   port=None)
    assert err.name == "invalid", err
    assert mk.files_with(quo, mk.PROBE_PRIV) == []
    assert quo.calls() == []


def test_down_takes_the_probe_with_its_config(quo, core_as):
    _up(core_as)
    outcome.assert_ran(core_as("agent").call("zone.quo_down", env=mk.QUO, name="awgqah"), "ok", how="done")
    assert mk.files_with(quo, mk.PROBE_PRIV) == []


def test_down_without_a_name_is_arg_missing(quo, core_as):
    try:
        got = core_as("agent").call("zone.quo_down", env=mk.QUO, name="")
    except Exception as e:                          # noqa: BLE001 — пустое имя вправе отвергнуть разбор
        assert getattr(e, "name", None) == "invalid", e
    else:
        outcome.assert_ran(got, "refused", why="arg_missing")


def test_wipe_takes_every_probe_and_twice_is_fine(quo, core_as):
    _up(core_as, "awgqah")
    _up(core_as, "awgqbr", priv=mk.key(0x67), allowed="198.51.100.2")
    for _ in range(2):
        outcome.assert_ran(core_as("agent").call("zone.quo_wipe", env=mk.QUO), "ok", how="done")
    assert mk.files_with(quo, mk.PROBE_PRIV) == [] and mk.files_with(quo, mk.key(0x67)) == []


def test_the_roles_keep_their_probe_configs_apart(quo, core_as):
    """Стирание зондов одной роли не чистит каталог другой."""
    core_as("agent").call("zone.quo_up", env=QuoEnv(role="gateway", port=8789), name="awgqah", probe=mk.probe(),
                          port=None)
    core_as("agent").call("zone.quo_wipe", env=QuoEnv(role="server", port=8789))
    assert len(mk.files_with(quo, mk.PROBE_PRIV)) == 1, "стирание сервера сняло конфиг зонда шлюза"


def test_the_opening_process_cannot_touch_the_probes(quo, core_as):
    outcome.assert_refusal(core_as("open").refused("zone.quo_wipe", env=mk.QUO), "denied", "class")
    assert quo.calls() == []
