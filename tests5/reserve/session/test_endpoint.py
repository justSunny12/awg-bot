"""Адрес второй стороны руками и чтением: `endpoint` (`awg-bot reserve peer-addr`) и `endpoint_put` с отказами
`invalid`, `no_pair`, `rekey`, `host`; событие `evt_reservePair_peer_address_changed` — на смену адреса, не порта."""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host.errors import HostRefused
from awgbot.agent.reserve.acts.model import PeerAddr
from awgbot.agent.reserve.session.model import EndpointRefused

from ._make import CONF_EP, KERNEL_EP, LINK, PEER, refusal


def _changed(rig) -> list:
    return rig.events.of("evt_reservePair_peer_address_changed")


def test_endpoint_reads_the_config_the_kernel_the_handshake_age_and_up(inviter):
    """Цена ошибки: администратор чинит адрес второго сервера вслепую — терминал показывает не то, что в конфиге и
    в ядре."""
    got = inviter.session.endpoint()
    assert got == PeerAddr(conf=CONF_EP, kernel=KERNEL_EP, handshake_age=30, up=True)   # type: ignore[arg-type]
    assert inviter.pair_host.calls_of("state")[0]["iface"] == LINK


def test_endpoint_without_a_handshake_has_no_age(inviter):
    """Цена ошибки: «рукопожатие 0 с назад» у линка, который ни разу не поднимался."""
    inviter.handshake_age = None
    inviter.kernel_ep = None
    got = inviter.session.endpoint()
    assert got.handshake_age is None and got.kernel == ""


def test_endpoint_without_a_pair_is_empty_and_asks_no_host(tmp_path):
    """Цена ошибки: команда без пары падает или трогает службу хоста по несуществующему линку."""
    from ._make import make
    rig = make(tmp_path)
    rig.unpaired()
    assert rig.session.endpoint() == PeerAddr(conf="", kernel="", handshake_age=None, up=False)   # type: ignore[arg-type]
    assert rig.pair_host.calls_of("state") == []


@pytest.mark.parametrize("who", ["pair_host", "peers"])
def test_endpoint_with_an_unanswered_host_is_host_refused(inviter, who):
    """Цена ошибки: «не узнать» выглядит как «адреса нет» — администратор вписывает адрес поверх верного."""
    if who == "pair_host":
        inviter.pair_host.reset("state").raises("state", refusal("link.pair_state"))
    else:
        inviter.rx = None
    with pytest.raises(HostRefused):
        inviter.session.endpoint()


@pytest.mark.parametrize("text", ["not-an-address", "203.0.113.9:0", "203.0.113.9:70000", "", "203.0.113.9:x",
                                  "203.0.113.300"])
def test_a_malformed_endpoint_is_invalid_and_writes_nothing(inviter, text):
    """Цена ошибки: мусор ложится в конфиг линка пары — линк перестаёт подниматься, пара глохнет."""
    with pytest.raises(EndpointRefused) as e:
        inviter.session.endpoint_put(text)
    assert e.value.why == "invalid"
    assert inviter.pair_host.calls_of("endpoint_put") == []
    assert _changed(inviter) == []


def test_endpoint_put_without_a_pair_is_no_pair(tmp_path):
    """Цена ошибки: команда пишет адрес в конфиг линка, которого нет, — или падает с трассой."""
    from ._make import make
    rig = make(tmp_path)
    rig.unpaired()
    with pytest.raises(EndpointRefused) as e:
        rig.session.endpoint_put("203.0.113.9:51831")
    assert e.value.why == "no_pair"
    assert rig.pair_host.calls_of("endpoint_put") == []


def test_endpoint_put_during_a_link_rekey_is_rekey(inviter):
    """Цена ошибки: адрес, вписанный посреди смены ключей линка, теряется при её фиксации (или ломает её)."""
    inviter.rekey = True
    with pytest.raises(EndpointRefused) as e:
        inviter.session.endpoint_put("203.0.113.9:51831")
    assert e.value.why == "rekey"
    assert inviter.pair_host.calls_of("endpoint_put") == []


def test_endpoint_put_refused_by_the_host_is_host_and_says_nothing(inviter):
    """Цена ошибки: администратору «адрес сменён», а в конфиге прежний."""
    inviter.pair_host.reset("endpoint_put").raises("endpoint_put", refusal("link.pair_endpoint_put"))
    with pytest.raises(EndpointRefused) as e:
        inviter.session.endpoint_put("203.0.113.9:51831")
    assert e.value.why == "host"
    assert _changed(inviter) == []


def test_endpoint_put_without_a_port_keeps_the_former_port_and_says_the_new_address_once(inviter):
    """Цена ошибки: порт линка пропадает из конфига (линк не поднимается), а о смене адреса администратор не узнаёт."""
    got = inviter.session.endpoint_put("203.0.113.9")
    assert isinstance(got, PeerAddr)
    calls = inviter.pair_host.calls_of("endpoint_put")
    assert len(calls) == 1
    assert calls[0]["endpoint"] == "203.0.113.9:51831", "порт не прежний"
    assert calls[0]["link"].iface == LINK
    changed = _changed(inviter)
    assert len(changed) == 1
    assert changed[0].fields == {"peer": PEER, "addr": "203.0.113.9"}


def test_endpoint_put_with_a_new_port_of_the_same_address_writes_without_a_word(inviter):
    """Цена ошибки: администратор получает «адрес второго сервера сменился», хотя сменился только порт."""
    inviter.session.endpoint_put("203.0.113.7:52000")
    assert inviter.pair_host.calls_of("endpoint_put")[0]["endpoint"] == "203.0.113.7:52000"
    assert _changed(inviter) == []
