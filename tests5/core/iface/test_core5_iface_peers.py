"""`iface`: пиры интерфейса сервера — `peer_put`, `peer_del`, `rebuild`.

Пир — ровно один адрес `/32` из сетей адресов интерфейса; в модель, в файл (пересборкой) и в
ядро без перезапуска. Ядро не приняло — модель и файл прежние, отказ `failed`. `rebuild`
возвращает стёртые пиры одним вызовом: которых нет в модели — в модель, файл — одной записью,
которых нет в ядре — в ядро; `true` — файл переписан.

Цена ошибки: пир с адресом чужой сети или с двумя адресами — устройство перехватывает трафик
другого пользователя; модель, оставшаяся новой после отказа ядра, — следующая пересборка
поставит пир, которого агент считает неустановленным; пир, возвращённый в файл, но не в ядро, —
стёртое руками устройство не работает до перезапуска интерфейса; конфиг, возвращённый после отказа ядра с правами
«читать всем», — закрытый ключ сервера у любого пользователя хоста.
"""
from __future__ import annotations

import os

import pytest

from awgbot.core.iface.model import Peer

from tests5.core.iface import _make as mk

CONF = f"{mk.AWG_DIR}/awg0.conf"
P1 = (mk.key(1), mk.PSK, "192.0.2.2/32")
P2 = (mk.key(2), None, "192.0.2.3/32")


def _server(core_system, peers=(P1,), **kw):
    return mk.server(core_system, text=mk.conf_text(peers=peers, **kw))


def _model_pubs(system, agent):
    return sorted(p.pub for p in mk.model(system, agent).peers)


def _no_key_in_argv(system):
    for c in system.calls():
        joined = " ".join(c.argv)
        assert mk.PSK not in joined and mk.SERVER_PRIV not in joined, f"ключ в аргументах {c.prog}: {c.argv}"


# ── peer_put ─────────────────────────────────────────────────────────────────
def test_a_new_peer_lands_in_the_model_the_file_and_the_kernel_with_its_shared_key(core_system, core_as):
    k = _server(core_system)
    agent = core_as("agent")
    assert agent.call("iface.peer_put", iface="awg0", peer=mk.peer(2, "192.0.2.3/32")) is True
    assert _model_pubs(core_system, agent) == sorted([mk.key(1), mk.key(2)])
    assert mk.key(2) in mk.conf(core_system)
    live = k.peers("awg0")[mk.key(2)]
    assert (live["allowed"], live["psk"]) == (["192.0.2.3/32"], mk.PSK), live
    assert k.quick() == [], "интерфейс перезапущен ради пира"
    _no_key_in_argv(core_system)


def test_a_peer_without_shared_key_gets_none(core_system, core_as):
    k = _server(core_system)
    core_as("agent").call("iface.peer_put", iface="awg0", peer=mk.peer(2, "192.0.2.3/32", psk=None))
    assert k.peers("awg0")[mk.key(2)]["psk"] is None
    assert mk.values(mk.conf(core_system), "PresharedKey") == [mk.PSK], "у пира без ключа появилась строка ключа"


def test_a_peer_already_in_the_model_is_false_and_changes_nothing(core_system, core_as):
    k = _server(core_system)
    agent = core_as("agent")
    agent.call("iface.peer_del", iface="awg0", pub=mk.key(9))     # первая запись: модель принята, файл — из неё
    before, live = core_system.read(CONF), k.peers("awg0")
    assert agent.call("iface.peer_put", iface="awg0", peer=mk.peer(1, "192.0.2.2/32")) is False
    assert core_system.read(CONF) == before and k.peers("awg0") == live


def test_a_peer_put_twice_changes_the_host_once(core_system, core_as):
    _server(core_system)
    agent = core_as("agent")
    assert agent.call("iface.peer_put", iface="awg0", peer=mk.peer(2, "192.0.2.3/32")) is True
    after = core_system.read(CONF)
    assert agent.call("iface.peer_put", iface="awg0", peer=mk.peer(2, "192.0.2.3/32")) is False
    assert core_system.read(CONF) == after


def test_an_address_from_the_second_address_line_passes(core_system, core_as):
    _server(core_system, addrs=("192.0.2.1/24", "198.51.100.1/26"))
    assert core_as("agent").call("iface.peer_put", iface="awg0", peer=mk.peer(3, "198.51.100.5/32")) is True


@pytest.mark.parametrize("ips", [("192.0.2.0/28",), ("192.0.2.4/32", "192.0.2.5/32"), ("203.0.113.4/32",), ()])
def test_a_peer_not_by_rule_is_invalid_and_nothing_changes(core_system, core_as, ips):
    k = _server(core_system)
    agent = core_as("agent")
    agent.call("iface.params", iface="awg0")
    before, live, calls = core_system.read(CONF), k.peers("awg0"), len(core_system.calls("awg"))
    err = agent.refused("iface.peer_put", iface="awg0", peer=Peer(pub=mk.key(4), psk=None, ips=ips))
    assert err.name == "invalid", err
    assert core_system.read(CONF) == before and k.peers("awg0") == live
    assert len(core_system.calls("awg")) == calls, "пир не по правилу дошёл до ядра"
    assert _model_pubs(core_system, agent) == [mk.key(1)]


def test_a_peer_the_kernel_refuses_leaves_the_model_and_the_file_as_they_were(core_system, core_as):
    k = _server(core_system)
    agent = core_as("agent")
    agent.call("iface.params", iface="awg0")
    before = core_system.read(CONF)
    for verb in ("set", "syncconf", "setconf", "addconf"):
        k.fail(verb, err=f"awg: refused {mk.PSK}\n")
    err = agent.refused("iface.peer_put", iface="awg0", peer=mk.peer(2, "192.0.2.3/32"))
    assert err.name == "failed", err
    assert mk.PSK not in repr(err.data), "общий ключ в данных отказа"
    assert core_system.read(CONF) == before, "файл не возвращён после отказа ядра"
    assert _model_pubs(core_system, agent) == [mk.key(1)], "модель не возвращена после отказа ядра"
    assert core_system.mode(CONF) & 0o077 == 0, "возвращённый конфиг с закрытым ключом открыт группе или всем"


def test_a_peer_put_on_an_interface_without_config_is_invalid_unknown(core_system, core_as):
    mk.Kernel(core_system).up("awg0")
    err = core_as("agent").refused("iface.peer_put", iface="awg0", peer=mk.peer(2, "192.0.2.3/32"))
    assert (err.name, err.data.get("why")) == ("invalid", "unknown"), err


def test_two_interfaces_are_changed_independently(core_system, core_as):
    k = _server(core_system)
    core_system.file(f"{mk.AWG_DIR}/awg1.conf", mk.conf_text(addrs=("198.51.100.1/24",), port=40001), 0o600)
    k.up("awg1", addrs=["198.51.100.1/24"], port=40001)
    agent = core_as("agent")
    agent.call("iface.peer_put", iface="awg1", peer=mk.peer(5, "198.51.100.5/32"))
    assert mk.key(5) in mk.conf(core_system, "awg1") and mk.key(5) not in mk.conf(core_system, "awg0")
    assert set(k.peers("awg0")) == {mk.key(1)}


# ── peer_del ─────────────────────────────────────────────────────────────────
def test_peer_del_takes_the_peer_out_of_the_model_the_file_and_the_kernel(core_system, core_as):
    k = _server(core_system, peers=(P1, P2))
    agent = core_as("agent")
    assert agent.call("iface.peer_del", iface="awg0", pub=mk.key(1)) is True
    assert _model_pubs(core_system, agent) == [mk.key(2)]
    assert mk.key(1) not in mk.conf(core_system) and mk.key(2) in mk.conf(core_system)
    assert set(k.peers("awg0")) == {mk.key(2)}


def test_peer_del_of_a_peer_not_in_the_model_is_false(core_system, core_as):
    k = _server(core_system)
    agent = core_as("agent")
    agent.call("iface.params", iface="awg0")
    assert agent.call("iface.peer_del", iface="awg0", pub=mk.key(9)) is False
    assert set(k.peers("awg0")) == {mk.key(1)}


# ── peer_renew ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("mine, psk", [(P1, mk.PSK), (P2, None)], ids=["shared-key", "no-shared-key"])
def test_a_renewed_peer_is_the_same_peer_without_its_past_and_the_rest_is_untouched(core_system, core_as, mine, psk):
    k = _server(core_system, peers=(P1, P2))
    k.up("awg0", peers={p[0]: {"allowed": [p[2]], "psk": p[1], "hs": 1700000000, "rx": 5, "tx": 7,
                               "endpoint": "203.0.113.7:51820"} for p in (P1, P2)})
    agent = core_as("agent")
    agent.call("iface.params", iface="awg0")
    before, was = core_system.read(CONF), k.peers("awg0")
    assert agent.call("iface.peer_renew", iface="awg0", pub=mine[0]) is True
    now = k.peers("awg0")
    fresh = now.pop(mine[0])
    was.pop(mine[0])
    assert (fresh["allowed"], fresh["psk"], fresh["hs"], fresh["rx"]) == ([mine[2]], psk, 0, 0), fresh
    assert now == was and core_system.read(CONF) == before and k.quick() == []
    sets = [c for c in core_system.calls("awg") if "set" in c.argv]
    assert len(sets) == 1, "снятие и возврат — не одной командой: обрыв между ними оставил бы устройство без пира"
    _no_key_in_argv(core_system)


def test_a_peer_absent_from_the_model_or_the_kernel_is_not_renewed(core_system, core_as):
    k = _server(core_system, peers=(P1, P2))
    k.up("awg0", peers={P1[0]: {"allowed": [P1[2]]}})
    agent = core_as("agent")
    assert agent.call("iface.peer_renew", iface="awg0", pub=mk.key(9)) is False
    assert agent.call("iface.peer_renew", iface="awg0", pub=P2[0]) is False, "пир, которого в ядре нет, заведён"
    assert set(k.peers("awg0")) == {P1[0]} and not [c for c in core_system.calls("awg") if "set" in c.argv]


def test_a_refused_renewal_is_failed_without_keys(core_system, core_as):
    k = _server(core_system)
    k.fail("set")
    err = core_as("agent").refused("iface.peer_renew", iface="awg0", pub=P1[0])
    assert err.name == "failed" and mk.PSK not in repr(err.data)


# ── rebuild ──────────────────────────────────────────────────────────────────
def test_rebuild_returns_a_peer_erased_by_hand_to_the_file_and_the_kernel(core_system, core_as):
    k = _server(core_system, peers=(P1, P2))
    agent = core_as("agent")
    agent.call("iface.params", iface="awg0")
    erased = mk.conf_text(peers=[P2])
    core_system.file(CONF, erased, 0o600)
    w = k.get()
    w["ifaces"]["awg0"]["peers"].pop(mk.key(1))
    k.edit(ifaces=w["ifaces"])                          # ядро успели перечитать
    assert agent.call("iface.rebuild", iface="awg0", back=(mk.peer(1, "192.0.2.2/32"),)) is True
    assert mk.key(1) in mk.conf(core_system)
    assert k.peers("awg0")[mk.key(1)]["allowed"] == ["192.0.2.2/32"], "стёртый пир не вернулся в ядро"
    assert k.quick() == [], "возврат пира перезапустил интерфейс"
    assert _model_pubs(core_system, agent) == sorted([mk.key(1), mk.key(2)])


def test_rebuild_puts_a_peer_missing_from_the_model_into_it(core_system, core_as):
    k = _server(core_system)
    agent = core_as("agent")
    assert agent.call("iface.rebuild", iface="awg0", back=(mk.peer(3, "192.0.2.4/32"),)) is True
    assert _model_pubs(core_system, agent) == sorted([mk.key(1), mk.key(3)])
    assert mk.key(3) in mk.conf(core_system) and mk.key(3) in k.peers("awg0")


def test_rebuild_with_nothing_to_return_over_a_file_in_step_writes_nothing(core_system, core_as):
    _server(core_system)
    agent = core_as("agent")
    agent.call("iface.peer_put", iface="awg0", peer=mk.peer(2, "192.0.2.3/32"))
    ino, before = os.stat(core_system.path(CONF)).st_ino, core_system.read(CONF)
    assert agent.call("iface.rebuild", iface="awg0", back=(mk.peer(1, "192.0.2.2/32"),)) is False
    assert os.stat(core_system.path(CONF)).st_ino == ino and core_system.read(CONF) == before


def test_rebuild_writes_the_file_once_for_many_peers(core_system, core_as):
    _server(core_system)
    agent = core_as("agent")
    agent.call("iface.params", iface="awg0")
    ino = os.stat(core_system.path(CONF)).st_ino
    back = tuple(mk.peer(n, f"192.0.2.{20 + n}/32") for n in (3, 4, 5))
    assert agent.call("iface.rebuild", iface="awg0", back=back) is True
    text = mk.conf(core_system)
    assert all(mk.key(n) in text for n in (3, 4, 5))
    assert os.stat(core_system.path(CONF)).st_ino != ino


def test_rebuild_with_a_peer_not_by_rule_is_invalid_and_changes_nothing(core_system, core_as):
    k = _server(core_system)
    agent = core_as("agent")
    agent.call("iface.params", iface="awg0")
    before, live = core_system.read(CONF), k.peers("awg0")
    err = agent.refused("iface.rebuild", iface="awg0",
                        back=(mk.peer(3, "192.0.2.4/32"), Peer(pub=mk.key(4), psk=None, ips=("192.0.2.0/28",))))
    assert err.name == "invalid", err
    assert core_system.read(CONF) == before and k.peers("awg0") == live and _model_pubs(core_system, agent) == [mk.key(1)]


def test_rebuild_the_kernel_refuses_leaves_the_model_and_the_file_as_they_were(core_system, core_as):
    k = _server(core_system)
    agent = core_as("agent")
    agent.call("iface.params", iface="awg0")
    before = core_system.read(CONF)
    for verb in ("set", "syncconf", "setconf", "addconf"):
        k.fail(verb)
    err = agent.refused("iface.rebuild", iface="awg0", back=(mk.peer(3, "192.0.2.4/32"),))
    assert err.name == "failed", err
    assert core_system.read(CONF) == before and _model_pubs(core_system, agent) == [mk.key(1)]
    assert core_system.mode(CONF) & 0o077 == 0, "возвращённый конфиг с закрытым ключом открыт группе или всем"


def test_rebuild_of_an_unknown_interface_is_invalid_unknown(core_system, core_as):
    mk.Kernel(core_system)
    err = core_as("agent").refused("iface.rebuild", iface="awg0", back=())
    assert (err.name, err.data.get("why")) == ("invalid", "unknown"), err

