"""`iface`: чтения и правки со слов ядра — `names`, `show`, `handshake`, `live_addrs`, `addrs_all`,
`peer_endpoint_live`.

Правило «не узнать ≠ нет»: программа отказала, не ответила в срок или её нет — отказ с кодом
(`unavailable{program}`, `failed{spawn | timeout | exit}`), а не пустой ответ.

Цена ошибки: отказ `awg show`, принятый за «пиров нет», — монитор считает всех пользователей
отключёнными и шлёт ложные тревоги, сверка трафика обнуляет счётчики; общий ключ пира в ответе
или в данных отказа — секрет устройства в журнале агента; зависшая программа, не снятая по
сроку, — поток исполнителя занят навсегда, и следующий опрос встаёт за ним.
"""
from __future__ import annotations

import pytest

from awgbot.core.iface import access

from tests5.core.iface import _make as mk
from tests5.kit.core import outcome
from tests5.kit.core.system import alive


def _secrets_absent(value):
    text = repr(value)
    assert mk.PSK not in text and mk.SERVER_PRIV not in text, f"ключ в ответе или отказе: {text[:200]}"


# ── names ────────────────────────────────────────────────────────────────────
def test_names_are_the_interfaces_in_the_kernel_not_the_configs_on_disk(core_gateway, core_system, core_as):
    k = mk.Kernel(core_system)
    k.up("awg0")
    k.up("awglink1")
    core_system.file(f"{mk.AWG_DIR}/awg1.conf", mk.conf_text())          # конфиг есть, интерфейса в ядре нет
    assert sorted(core_as("agent").call("iface.names")) == ["awg0", "awglink1"]


def test_no_interfaces_is_an_empty_answer(core_gateway, core_system, core_as):
    mk.Kernel(core_system)
    assert core_as("agent").call("iface.names") == ()


def test_names_without_the_program_is_unavailable_not_empty(core_gateway, core_system, core_as):
    mk.Kernel(core_system)
    core_system.uninstall("awg")
    outcome.assert_refusal(core_as("agent").refused("iface.names"), "unavailable", "program", program="awg")


def test_names_refused_by_the_program_is_failed_exit(core_gateway, core_system, core_as):
    k = mk.Kernel(core_system)
    k.fail("show", code=1, err="Unable to access interface: Operation not permitted\n")
    outcome.assert_refusal(core_as("agent").refused("iface.names"), "failed", "exit", program="awg", code=1)


def test_names_of_a_program_that_does_not_start_is_failed_spawn(core_gateway, core_system, core_as):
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
    """Линк прежнего выпуска (`awgrsv0`) держит конфиг в своём каталоге: опрос ядра конфига каталога AWG не ищет."""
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


def test_show_that_never_answers_is_failed_timeout_and_the_program_is_killed(core_system, core_as, core_scaled):
    core_scaled(access.READ_S)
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
def test_handshake_is_the_latest_of_all_peers(core_gateway, core_system, core_as):
    k = mk.Kernel(core_system)
    k.up("awglink1", peers={mk.key(1): {"hs": 1700000100}, mk.key(2): {"hs": 1700000500}, mk.key(3): {"hs": 0}})
    got = core_as("agent").call("iface.handshake", iface="awglink1")
    assert (got.present, got.at) == (True, 1700000500), got


def test_a_present_interface_whose_peers_never_answered_is_present_without_a_time(core_gateway, core_system, core_as):
    mk.Kernel(core_system).up("awglink1", peers={mk.key(1): {"hs": 0}})
    got = core_as("agent").call("iface.handshake", iface="awglink1")
    assert (got.present, got.at) == (True, None), got


def test_a_missing_interface_is_absent_not_a_refusal(core_gateway, core_system, core_as):
    mk.Kernel(core_system)
    got = core_as("agent").call("iface.handshake", iface="awglink1")
    assert (got.present, got.at) == (False, None), got


def test_a_present_interface_whose_handshakes_are_not_told_is_failed_not_dead(core_gateway, core_system, core_as):
    """Разовый сбой ядра на живом интерфейсе — отказ, а не «линк мёртв»: иначе монитор
    переключал бы слоты на сбое одной команды."""
    k = mk.Kernel(core_system)
    k.up("awglink1", peers={mk.key(1): {"hs": 1700000100}})
    core_system.program("awg", code=1, err="awg: temporary failure\n", has=["latest-handshakes"])
    core_system.program("awg", code=1, err="awg: temporary failure\n", has=["dump"])
    err = core_as("agent").refused("iface.handshake", iface="awglink1")
    assert err.name == "failed", err


# ── handshakes ───────────────────────────────────────────────────────────────
def test_the_handshakes_of_all_interfaces_come_in_one_question_without_keys(core_gateway, core_system, core_as):
    k = mk.Kernel(core_system)
    k.up("awg0", peers={mk.key(1): {"hs": 1700000100}})
    k.up("awglink1", peers={mk.key(2): {"hs": 0}, mk.key(3): {"hs": 1700000500}})
    k.up("awgbare", peers={})
    got = core_as("agent").call("iface.handshakes")
    assert {(p.iface, p.pub, p.at) for p in got} == {("awg0", mk.key(1), 1700000100), ("awglink1", mk.key(2), None),
                                                     ("awglink1", mk.key(3), 1700000500)}, got
    (call,) = core_system.calls("awg")
    assert list(call.args) == ["show", "all", "latest-handshakes"], "ключи интерфейсов печатает только `dump`"


@pytest.mark.parametrize("code, out", [(1, f"awg0\t{mk.key(1)}\t1700000100\n"), (0, "awg0 noise\n"),
                                       (0, f"awg0\t{mk.key(1)}\tnever\n")], ids=["exit", "fields", "moment"])
def test_an_answer_about_not_every_interface_is_failed_not_a_short_list(core_gateway, core_system, core_as, code, out):
    """Программа назвала не все интерфейсы или сказала непонятное — отказ целиком: неполный перечень прочли бы как
    «интерфейса нет»."""
    mk.Kernel(core_system)
    core_system.program("awg", code=code, out=out, err="awg: temporary failure\n", has=["latest-handshakes"])
    assert core_as("agent").refused("iface.handshakes").name == "failed"


@pytest.mark.parametrize("word", ["all", "interfaces"])
def test_handshake_of_the_words_all_and_interfaces_is_invalid(core_gateway, core_system, core_as, word):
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


def test_addrs_all_gives_every_interface_with_its_v4_addresses_even_without_any(core_gateway, core_system, core_as):
    k = mk.Kernel(core_system)
    k.up("awg0")
    k.edit(links={"lo": ["127.0.0.1/8"], "eth0": ["198.51.100.10/24"], "eth1": []})
    got = {a.name: a.addrs for a in core_as("agent").call("iface.addrs_all")}
    assert got == {"lo": ("127.0.0.1/8",), "eth0": ("198.51.100.10/24",), "eth1": (), "awg0": ("192.0.2.1/24",)}


def test_addrs_all_is_served_to_the_server_too(core_system, core_as):
    """Сервер сверяет с адресами хоста подсеть второго интерфейса переезда."""
    k = mk.Kernel(core_system)
    k.edit(links={"lo": ["127.0.0.1/8"], "docker0": ["172.17.0.1/16"]})
    got = {a.name: a.addrs for a in core_as("agent").call("iface.addrs_all")}
    assert got["docker0"] == ("172.17.0.1/16",)


def test_addrs_all_that_cannot_be_read_is_a_refusal_not_no_interfaces(core_gateway, core_system, core_as):
    k = mk.Kernel(core_system)
    k.fail("ip", code=1, err="Cannot open netlink socket\n")
    err = core_as("agent").refused("iface.addrs_all")
    assert err.name == "failed", err


# ── peer_endpoint_live ────────────────────────────────────────────────────
@pytest.mark.parametrize("endpoint", ["203.0.113.7:51820", "[2001:db8::7]:51820"])
def test_endpoint_goes_to_the_kernel_and_not_to_the_config(core_gateway, core_system, core_as, endpoint):
    k = mk.server(core_system, "awglink1", peers=[(mk.key(6), None, "198.51.100.2/32")])
    before = mk.conf(core_system, "awglink1")
    core_as("agent").call("iface.peer_endpoint_live", iface="awglink1", pub=mk.key(6), endpoint=endpoint)
    assert k.peers("awglink1")[mk.key(6)]["endpoint"] == endpoint
    assert mk.conf(core_system, "awglink1") == before


@pytest.mark.parametrize("endpoint", ["203.0.113.7", "host.example.org:51820", "203.0.113.7:99999", "-x:1",
                                      "203.0.113.7:51820 extra"])
def test_an_endpoint_out_of_shape_is_invalid_before_any_program(core_gateway, core_system, core_as, endpoint):
    mk.server(core_system, "awglink1", peers=[(mk.key(6), None, "198.51.100.2/32")])
    err = core_as("agent").refused("iface.peer_endpoint_live", iface="awglink1", pub=mk.key(6), endpoint=endpoint)
    assert err.name == "invalid", err
    assert core_system.calls("awg") == []


def test_endpoint_of_an_interface_without_its_config_is_invalid(core_gateway, core_system, core_as):
    mk.Kernel(core_system).up("awglink1")
    err = core_as("agent").refused("iface.peer_endpoint_live", iface="awglink1", pub=mk.key(6),
                                   endpoint="203.0.113.7:51820")
    assert err.name == "invalid", err


def test_endpoint_refused_by_the_program_is_failed(core_gateway, core_system, core_as):
    k = mk.server(core_system, "awglink1", peers=[(mk.key(6), None, "198.51.100.2/32")])
    k.fail("set")
    err = core_as("agent").refused("iface.peer_endpoint_live", iface="awglink1", pub=mk.key(6),
                                   endpoint="203.0.113.7:51820")
    assert err.name == "failed", err


def test_the_same_endpoint_twice_is_harmless(core_gateway, core_system, core_as):
    k = mk.server(core_system, "awglink1", peers=[(mk.key(6), None, "198.51.100.2/32")])
    for _ in range(2):
        core_as("agent").call("iface.peer_endpoint_live", iface="awglink1", pub=mk.key(6),
                              endpoint="203.0.113.7:51820")
    assert k.peers("awglink1")[mk.key(6)]["endpoint"] == "203.0.113.7:51820"


# ── rebind ────────────────────────────────────────────────────────────────
def test_a_new_source_port_goes_to_the_kernel_and_nothing_else_changes(core_gateway, core_system, core_as):
    k = mk.server(core_system, "awg0", text=mk.conf_text(port=None), peers=[(mk.key(6), None, "198.51.100.2/32")])
    before, peers = mk.conf(core_system, "awg0"), k.peers("awg0")
    assert core_as("agent").call("iface.rebind", iface="awg0") is True
    assert [tuple(c.argv[1:]) for c in core_system.calls("awg") if "set" in c.argv] == [("set", "awg0", "listen-port", "0")]
    assert mk.conf(core_system, "awg0") == before and k.peers("awg0") == peers


def test_a_port_fixed_in_the_config_is_left_alone(core_gateway, core_system, core_as):
    mk.server(core_system, "awg0", text=mk.conf_text(port=40000))
    assert core_as("agent").call("iface.rebind", iface="awg0") is False
    assert not [c for c in core_system.calls("awg") if "set" in c.argv]


def test_a_config_odd_in_other_ways_still_gets_a_new_port(core_gateway, core_system, core_as):
    """Закреплён ли порт, решает одна строка конфига: прочее его чтению не помеха."""
    text = "\n".join(ln for ln in mk.conf_text(port=None).splitlines() if not ln.startswith("PrivateKey"))
    mk.server(core_system, "awg0", text=text + "\n")
    assert core_as("agent").call("iface.rebind", iface="awg0") is True


def test_a_new_port_of_an_interface_without_its_config_is_invalid_and_a_refusal_is_failed(core_gateway, core_system,
                                                                                               core_as):
    mk.Kernel(core_system).up("awg7")
    assert core_as("agent").refused("iface.rebind", iface="awg7").name == "invalid"
    k = mk.server(core_system, "awg0", text=mk.conf_text(port=None))
    k.fail("set")
    assert core_as("agent").refused("iface.rebind", iface="awg0").name == "failed"


@pytest.mark.parametrize("err_text, said", [("awg: device busy\n", "device busy"), ("", "")], ids=["errors", "no-errors"])
def test_a_refusal_of_a_program_with_keys_carries_its_errors_and_never_its_ordinary_output(core_system, core_as,
                                                                                                err_text, said):
    k = mk.Kernel(core_system)
    k.up("awg0", peers={mk.key(1): {"allowed": ["192.0.2.2/32"]}})
    core_system.program("awg", code=1, out="peer line from stdout\n", err=err_text, has=["dump"])
    err = core_as("agent").refused("iface.show", iface="awg0")
    outcome.assert_refusal(err, "failed", "exit", program="awg", code=1)
    assert said in err.data["detail"] and "stdout" not in err.data["detail"], err.data
    if not said:
        assert err.data["detail"] == "", err.data


def test_a_refused_handshake_read_names_the_program_and_its_errors(core_gateway, core_system, core_as):
    k = mk.Kernel(core_system)
    k.up("awglink1", peers={mk.key(1): {"hs": 1700000100}})
    core_system.program("awg", code=1, out="noise\n", err="awg: temporary failure\n", has=["latest-handshakes"])
    err = core_as("agent").refused("iface.handshake", iface="awglink1")
    outcome.assert_refusal(err, "failed", "exit", program="awg", code=1)
    assert "temporary failure" in err.data["detail"] and "noise" not in err.data["detail"], err.data
