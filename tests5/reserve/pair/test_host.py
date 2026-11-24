"""Сторона хоста подпакета пары (`pair/_host/core.Core`): операции `core.link` линка пары и исход скриптового шага."""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.reserve.pair._host.core import Core
from awgbot.agent.reserve.pair.api import LinkRefused
from awgbot.core.link.model import PairLink, PairStaged, PairState
from awgbot.core.model import Ran
from tests5.kit import FakeHost

LINK = PairLink(iface="awgpair", net="198.51.100.12/30", port=47101,  # type: ignore[arg-type]
                pair_id="0123456789abcdef")


def test_a_refused_script_is_a_link_refusal_with_the_executor_code():
    """Цена ошибки: отказ скрипта линка выглядит прошедшим шагом — приглашение выпущено над линком, которого нет."""
    host = FakeHost()
    host.answer("link.pair_rollback", Ran(end="refused", why="self_install", text="DUMMY tail"))
    with pytest.raises(LinkRefused) as got:
        Core(host).rollback(LINK)
    assert (got.value.code, got.value.detail) == ("self_install", "DUMMY tail")


def test_a_script_cut_by_its_deadline_is_a_link_refusal_too():
    """Цена ошибки: скрипт снят по сроку, а шаг считается сделанным."""
    host = FakeHost()
    host.answer("link.pair_rekey", Ran(end="timeout"))
    with pytest.raises(LinkRefused) as got:
        Core(host).rekey(LINK, "commit")
    assert got.value.code == "timeout"


def test_a_stage_refused_halfway_gives_no_keys_but_a_refusal():
    """Цена ошибки: постановка сорвалась на полпути, а вызывающий читает ключи, которых нет."""
    host = FakeHost()
    host.answer("link.pair_stage", PairStaged(ran=Ran(end="refused", why="link_down"), keys=None))
    with pytest.raises(LinkRefused) as got:
        Core(host).stage(LINK)
    assert got.value.code == "link_down"


def test_an_unknown_rekey_step_never_reaches_the_host():
    """Цена ошибки: шаг смены ключей не из перечня уходит службе хоста и возвращается отказом без кода."""
    host = FakeHost()
    with pytest.raises(LinkRefused) as got:
        Core(host).rekey(LINK, "revert")
    assert got.value.code == "arg_shape" and host.ops() == []


def test_the_peer_address_goes_to_the_link_config_only():
    """Цена ошибки: «запомнить адрес» переподнимает линк пары — сессия рвётся посреди хода."""
    host = FakeHost()
    host.answer("link.pair_endpoint_put", Ran(end="ok", how="set"))
    Core(host).endpoint_put(LINK, "203.0.113.9:47102")
    assert host.ops() == ["link.pair_endpoint_put"]
    assert host.calls_of("link.pair_endpoint_put")[0]["endpoint"] == "203.0.113.9:47102"


def test_a_host_refusal_is_not_read_as_no_link():
    """Цена ошибки: «служба хоста не ответила» читается как «линка нет» — по нему принимаются решения."""
    host = FakeHost()
    host.refuse("link.pair_state", "failed", why="read")
    with pytest.raises(HostRefused):
        Core(host).state(LINK.iface)
    host.reset("link.pair_state").answer("link.pair_state",
                                         PairState(conf=True, up=True, stamp=None, endpoint=None, rekey=False))
    assert Core(host).state(LINK.iface).up is True
