"""`iface`: чтения и правки со слов ядра — `names`, `show`, `handshake`, `live_addrs`, `addrs_all`,
`peer_allowed_live`, `peer_endpoint_live`; гостевая сборка над исполнителем зоны.

Правило «не узнать ≠ нет»: программа отказала, не ответила в срок или её нет — отказ с кодом
(`unavailable{program}`, `failed{spawn | timeout | exit}`), а не пустой ответ.

Цена ошибки: отказ `awg show`, принятый за «пиров нет», — монитор считает всех пользователей
отключёнными и шлёт ложные тревоги, сверка трафика обнуляет счётчики; общий ключ пира в ответе
или в данных отказа — секрет устройства в журнале агента; зависшая программа, не снятая по
сроку, — поток исполнителя занят навсегда, и следующий опрос встаёт за ним.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError
from awgbot.proto.ops import time_ms

from tests5.core.iface import _make as mk
from tests5.kit.core import contract, outcome
from tests5.kit.core.system import alive


def _secrets_absent(value):
    text = repr(value)
    assert mk.PSK not in text and mk.SERVER_PRIV not in text, f"ключ в ответе или отказе: {text[:200]}"


# ── names ────────────────────────────────────────────────────────────────────
def test_names_are_the_interfaces_in_the_kernel_not_the_configs_on_disk(core_system, core_as):
    k = mk.Kernel(core_system)
    k.up("awg0")
    k.up("awglink1")
    core_system.file(f"{mk.AWG_DIR}/awg1.conf", mk.conf_text())          # конфиг есть, интерфейса в ядре нет
    assert sorted(core_as("agent").call("iface.names")) == ["awg0", "awglink1"]


def test_no_interfaces_is_an_empty_answer(core_system, core_as):
    mk.Kernel(core_system)
    assert core_as("agent").call("iface.names") == ()


def test_names_without_the_program_is_unavailable_not_empty(core_system, core_as):
    mk.Kernel(core_system)
    core_system.uninstall("awg")
    outcome.assert_refusal(core_as("agent").refused("iface.names"), "unavailable", "program", program="awg")


def test_names_refused_by_the_program_is_failed_exit(core_system, core_as):
    k = mk.Kernel(core_system)
    k.fail("show", code=1, err="Unable to access interface: Operation not permitted\n")
    outcome.assert_refusal(core_as("agent").refused("iface.names"), "failed", "exit", program="awg", code=1)


def test_names_of_a_program_that_does_not_start_is_failed_spawn(core_system, core_as):
    mk.Kernel(core_system)
    core_system.unstartable("awg")
    outcome.assert_refusal(core_as("agent").refused("iface.names"), "failed", "spawn", program="awg")


# ── show ─────────────────────────────────────────────────────────────────────
def test_show_gives_the_peers_with_handshakes_and_counters_without_keys(core_system, core_as):
    k = mk.Kernel(core_system)
    k.up("awg0", peers={mk.key(1): {"allowed": ["192.0.2.2/32"], "psk": mk.PSK, "endpoint": "203.0.113.5:51820",
                                    "hs": 1700000000, "rx": 1024, "tx": 2048, "ka": 25},
                        mk.key(2): {"allowed": ["192.0.2.3/32"]}})
    got = {p.pub: p for p in core_as("agent").call("iface.show", iface="awg0")}
    assert set(got) == {mk.key(1), mk.key(2)}
    one, two = got[mk.key(1)], got[mk.key(2)]
    assert (one.endpoint, one.allowed, one.handshake, one.rx, one.tx, one.keepalive) == \
        ("203.0.113.5:51820", ("192.0.2.2/32",), 1700000000, 1024, 2048, 25), one
    assert (two.endpoint, two.handshake, two.keepalive) == (None, None, None), \
        "нулевое рукопожатие и выключенный keepalive — «не было», а не 0"
    _secrets_absent(got)


def test_show_needs_no_config_on_disk(core_system, core_as):
    """Линк к резерву держит конфиг в своём каталоге: опрос ядра конфига каталога AWG не ищет."""
    k = mk.Kernel(core_system)
    k.up("awgrsv0", peers={mk.key(1): {"allowed": ["192.0.2.2/32"]}})
    assert [p.pub for p in core_as("agent").call("iface.show", iface="awgrsv0")] == [mk.key(1)]


def test_show_of_an_interface_missing_from_the_kernel_is_failed_without_keys(core_system, core_as):
    mk.Kernel(core_system)
    err = core_as("agent").refused("iface.show", iface="awg0")
    assert err.name == "failed", err
    _secrets_absent(err.data)


@pytest.mark.parametrize("word", ["all", "interfaces"])
def test_the_words_all_and_interfaces_are_not_names_and_never_reach_the_program(core_system, core_as, word):
    mk.Kernel(core_system)
    err = core_as("agent").refused("iface.show", iface=word)
    assert err.name == "invalid", err
    assert core_system.calls("awg") == []


def test_a_refused_show_carries_no_key_from_the_program_output(core_system, core_as):
    k = mk.Kernel(core_system)
    k.up("awg0", peers={mk.key(1): {"allowed": ["192.0.2.2/32"], "psk": mk.PSK}})
    k.fail("show", code=1, err=f"awg: broken pipe near {mk.PSK}\n")
    err = core_as("agent").refused("iface.show", iface="awg0")
    outcome.assert_refusal(err, "failed", "exit", program="awg", code=1)
    _secrets_absent(err.data)


def test_show_that_never_answers_is_failed_timeout_and_the_program_is_killed(core_system, core_as, core_fast):
    mk.Kernel(core_system).up("awg0")
    core_system.program("awg", hang=True, ignore_term=True, args=["show"])
    err = core_as("agent").refused("iface.show", iface="awg0")
    outcome.assert_refusal(err, "failed", "timeout", program="awg")
    assert all(not alive(c.pid) for c in core_system.calls("awg")), "awg, не ответившая в срок, осталась жить"


def test_show_of_one_interface_does_not_see_the_peers_of_another(core_system, core_as):
    k = mk.Kernel(core_system)
    k.up("awg0", peers={mk.key(1): {"allowed": ["192.0.2.2/32"]}})
    k.up("awglink1", peers={mk.key(2): {"allowed": ["198.51.100.2/32"]}})
    assert [p.pub for p in core_as("agent").call("iface.show", iface="awglink1")] == [mk.key(2)]


# ── handshake ────────────────────────────────────────────────────────────────
def test_handshake_is_the_latest_of_all_peers(core_system, core_as):
    k = mk.Kernel(core_system)
    k.up("awglink1", peers={mk.key(1): {"hs": 1700000100}, mk.key(2): {"hs": 1700000500}, mk.key(3): {"hs": 0}})
    got = core_as("agent").call("iface.handshake", iface="awglink1")
    assert (got.present, got.at) == (True, 1700000500), got


def test_a_present_interface_whose_peers_never_answered_is_present_without_a_time(core_system, core_as):
    mk.Kernel(core_system).up("awglink1", peers={mk.key(1): {"hs": 0}})
    got = core_as("agent").call("iface.handshake", iface="awglink1")
    assert (got.present, got.at) == (True, None), got


def test_a_missing_interface_is_absent_not_a_refusal(core_system, core_as):
    mk.Kernel(core_system)
    got = core_as("agent").call("iface.handshake", iface="awglink1")
    assert (got.present, got.at) == (False, None), got


def test_a_present_interface_whose_handshakes_are_not_told_is_failed_not_dead(core_system, core_as):
    """Разовый сбой ядра на живом интерфейсе — отказ, а не «линк мёртв»: иначе монитор
    переключал бы слоты на сбое одной команды."""
    k = mk.Kernel(core_system)
    k.up("awglink1", peers={mk.key(1): {"hs": 1700000100}})
    core_system.program("awg", code=1, err="awg: temporary failure\n", has=["latest-handshakes"])
    core_system.program("awg", code=1, err="awg: temporary failure\n", has=["dump"])
    err = core_as("agent").refused("iface.handshake", iface="awglink1")
    assert err.name == "failed", err


@pytest.mark.parametrize("word", ["all", "interfaces"])
def test_handshake_of_the_words_all_and_interfaces_is_invalid(core_system, core_as, word):
    mk.Kernel(core_system)
    assert core_as("agent").refused("iface.handshake", iface=word).name == "invalid"
    assert core_system.calls("awg") == []


# ── live_addrs, addrs_all ────────────────────────────────────────────────────
def test_live_addrs_are_the_kernel_addresses_with_their_prefix(core_system, core_as):
    mk.Kernel(core_system).up("awg0", addrs=["192.0.2.1/24", "192.0.2.129/25"])
    assert core_as("agent").call("iface.live_addrs", iface="awg0") == ("192.0.2.1/24", "192.0.2.129/25")


def test_live_addrs_of_a_missing_interface_are_empty(core_system, core_as):
    mk.Kernel(core_system)
    assert core_as("agent").call("iface.live_addrs", iface="awg9") == ()


def test_addrs_all_gives_every_interface_with_its_v4_addresses_even_without_any(core_system, core_as):
    k = mk.Kernel(core_system)
    k.up("awg0")
    k.edit(links={"lo": ["127.0.0.1/8"], "eth0": ["198.51.100.10/24"], "eth1": []})
    got = {a.name: a.addrs for a in core_as("agent").call("iface.addrs_all")}
    assert got == {"lo": ("127.0.0.1/8",), "eth0": ("198.51.100.10/24",), "eth1": (), "awg0": ("192.0.2.1/24",)}


def test_addrs_all_that_cannot_be_read_is_a_refusal_not_no_interfaces(core_system, core_as):
    k = mk.Kernel(core_system)
    k.fail("ip", code=1, err="Cannot open netlink socket\n")
    err = core_as("agent").refused("iface.addrs_all")
    assert err.name == "failed", err


# ── peer_allowed_live, peer_endpoint_live ────────────────────────────────────
def test_allowed_live_goes_to_the_kernel_and_not_to_the_config(core_system, core_as):
    k = mk.server(core_system, "awgpair0", peers=[(mk.key(5), None, "198.51.100.2/32")])
    before = mk.conf(core_system, "awgpair0")
    core_as("agent").call("iface.peer_allowed_live", iface="awgpair0", pub=mk.key(5),
                          allowed=("0.0.0.0/0",))
    assert k.peers("awgpair0")[mk.key(5)]["allowed"] == ["0.0.0.0/0"]
    assert mk.conf(core_system, "awgpair0") == before, "расширение транзита записалось в конфиг"


def test_allowed_live_of_an_interface_without_its_config_is_invalid(core_system, core_as):
    mk.Kernel(core_system).up("awgpair0")
    err = core_as("agent").refused("iface.peer_allowed_live", iface="awgpair0", pub=mk.key(5), allowed=())
    assert err.name == "invalid", err


def test_allowed_live_refused_by_the_program_is_failed_without_keys(core_system, core_as):
    k = mk.server(core_system, "awgpair0", peers=[(mk.key(5), mk.PSK, "198.51.100.2/32")])
    k.fail("set", err=f"awg: interface down {mk.PSK}\n")
    err = core_as("agent").refused("iface.peer_allowed_live", iface="awgpair0", pub=mk.key(5),
                                   allowed=("0.0.0.0/0",))
    assert err.name == "failed", err
    _secrets_absent(err.data)


@pytest.mark.parametrize("endpoint", ["203.0.113.7:51820", "[2001:db8::7]:51820"])
def test_endpoint_goes_to_the_kernel_and_not_to_the_config(core_system, core_as, endpoint):
    k = mk.server(core_system, "awglink1", peers=[(mk.key(6), None, "198.51.100.2/32")])
    before = mk.conf(core_system, "awglink1")
    core_as("agent").call("iface.peer_endpoint_live", iface="awglink1", pub=mk.key(6), endpoint=endpoint)
    assert k.peers("awglink1")[mk.key(6)]["endpoint"] == endpoint
    assert mk.conf(core_system, "awglink1") == before


@pytest.mark.parametrize("endpoint", ["203.0.113.7", "host.example.org:51820", "203.0.113.7:99999", "-x:1",
                                      "203.0.113.7:51820 extra"])
def test_an_endpoint_out_of_shape_is_invalid_before_any_program(core_system, core_as, endpoint):
    mk.server(core_system, "awglink1", peers=[(mk.key(6), None, "198.51.100.2/32")])
    err = core_as("agent").refused("iface.peer_endpoint_live", iface="awglink1", pub=mk.key(6), endpoint=endpoint)
    assert err.name == "invalid", err
    assert core_system.calls("awg") == []


def test_endpoint_of_an_interface_without_its_config_is_invalid(core_system, core_as):
    mk.Kernel(core_system).up("awglink1")
    err = core_as("agent").refused("iface.peer_endpoint_live", iface="awglink1", pub=mk.key(6),
                                   endpoint="203.0.113.7:51820")
    assert err.name == "invalid", err


def test_endpoint_refused_by_the_program_is_failed(core_system, core_as):
    k = mk.server(core_system, "awglink1", peers=[(mk.key(6), None, "198.51.100.2/32")])
    k.fail("set")
    err = core_as("agent").refused("iface.peer_endpoint_live", iface="awglink1", pub=mk.key(6),
                                   endpoint="203.0.113.7:51820")
    assert err.name == "failed", err


def test_the_same_endpoint_twice_is_harmless(core_system, core_as):
    k = mk.server(core_system, "awglink1", peers=[(mk.key(6), None, "198.51.100.2/32")])
    for _ in range(2):
        core_as("agent").call("iface.peer_endpoint_live", iface="awglink1", pub=mk.key(6),
                              endpoint="203.0.113.7:51820")
    assert k.peers("awglink1")[mk.key(6)]["endpoint"] == "203.0.113.7:51820"


# ── гостевая сборка ──────────────────────────────────────────────────────────
def test_the_guest_show_of_a_program_that_does_not_answer_in_time_is_failed_timeout(core_system, core_guest,
                                                                                     core_zone):
    """В зоне `awg` идёт через исполнитель зоны; не уложилась в срок — тот же отказ по сроку,
    что на хосте, а не пустой перечень пиров клона."""
    core_system.program("awg", hang=True, install=False)
    with pytest.raises(ApiError) as e:
        core_guest.iface.show(iface="awgc0")
    outcome.assert_refusal(e.value, "failed", "timeout", program="awg")
    ceiling = time_ms(contract.op_fn("iface.show")) / 1000
    assert core_zone.timeouts and all(t <= ceiling for t in core_zone.timeouts), \
        f"срок программы чтения в зоне — в пределах класса времени операции: {core_zone.timeouts}"


def test_the_guest_show_reads_the_clone_peers_through_the_zone(core_system, core_guest):
    dump = (f"{mk.SERVER_PRIV}\t{mk.pub_of(mk.SERVER_PRIV)}\t40000\toff\n"
            f"{mk.key(1)}\t(none)\t(none)\t192.0.2.2/32\t1700000000\t10\t20\toff\n")
    core_system.program("awg", out=dump, install=False)
    got = core_guest.iface.show(iface="awgc0")
    assert [(p.pub, p.rx, p.tx) for p in got] == [(mk.key(1), 10, 20)]
    assert all(c.cwd == "zone" for c in core_system.calls()), "гость запускал программы мимо зоны"
    _secrets_absent(got)


def test_the_guest_cannot_restart_or_define_interfaces(core_guest):
    for name, kw in (("restart", {"iface": "awgc0"}), ("names", {})):
        with pytest.raises(ApiError) as e:
            getattr(core_guest.iface, name)(**kw)
        outcome.assert_refusal(e.value, "denied", "class")
