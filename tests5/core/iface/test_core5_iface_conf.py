"""`iface`: чтения конфигов каталога AWG — `params`, `conf_peers`, `allowed`, `addrs`, `heads`, `psk`.

У интерфейсов не сервера (линки — их ведут скрипты) чтения идут по файлу как записан; у
интерфейса сервера `params`, `addrs`, `heads` — из модели (тесты модели — соседний файл).
Непрочитанный конфиг пропуском не становится: `heads` с одним нечитаемым файлом — отказ
`failed{read, path}`, а не перечень без него.

Цена ошибки: `heads` без непрочитанного линка — таблица файервола собирается без его порта, и
шлюз отрезан; ключ из конфига в ответе открытого чтения — закрытый ключ линка в журнале агента;
пир с ключом не по форме, пропущенный в `allowed`, — его адрес выдаётся новому устройству.
"""
from __future__ import annotations

import pytest

from awgbot.core.iface.model import CONFS

from tests5.core.iface import _make as mk
from tests5.kit.core import contract, outcome

LINK = "awglink1"
LINK_CONF = f"{mk.AWG_DIR}/{LINK}.conf"
STAMP = "# awg-bot: сопряжение 0123456789abcdef\n"


def _link(core_system, *, stamp=False, table_off=True, port=51001, extra="", peers=None):
    text = (STAMP if stamp else "") + "[Interface]\n" + f"PrivateKey = {mk.priv(0x44)}\n" + \
        "Address = 198.51.100.1/30\n" + (f"ListenPort = {port}\n" if port is not None else "") + \
        ("Table = off\n" if table_off else "") + "Jc = 3\nH1 = 7\n"
    for pub, allowed in peers if peers is not None else [(mk.key(5), "198.51.100.2/32, 192.0.2.0/24")]:
        text += f"\n[Peer]\nPublicKey = {pub}\nAllowedIPs = {allowed}\nEndpoint = 203.0.113.9:51001\n"
    core_system.file(LINK_CONF, text + extra, 0o600)


# ── params ───────────────────────────────────────────────────────────────────
def test_params_of_a_link_come_from_its_config(core_system, core_as):
    mk.Kernel(core_system)
    _link(core_system)
    got = core_as("agent").call("iface.params", iface=LINK)
    assert (got.pub, got.port) == (mk.pub_of(mk.priv(0x44)), 51001), got
    assert {o.key: o.value for o in got.opts}.get("Jc") == "3"
    assert mk.priv(0x44) not in repr(got), "закрытый ключ в ответе params"


def test_params_next_are_the_new_keys_lying_beside_the_config(core_system, core_as):
    mk.Kernel(core_system)
    _link(core_system)
    core_system.file(LINK_CONF + ".next", f"[Interface]\nPrivateKey = {mk.priv(0x45)}\nListenPort = 51002\n", 0o600)
    got = core_as("agent").call("iface.params", iface=LINK, stage="next")
    assert (got.pub, got.port) == (mk.pub_of(mk.priv(0x45)), 51002), got


@pytest.mark.parametrize("stage", ["live", "next"])
def test_params_without_the_config_are_invalid_unknown(core_system, core_as, stage):
    mk.Kernel(core_system)
    err = core_as("agent").refused("iface.params", iface=LINK, stage=stage)
    outcome.assert_refusal(err, "invalid", "unknown")


def test_params_without_a_port_have_none(core_system, core_as):
    mk.Kernel(core_system)
    _link(core_system, port=None)
    assert core_as("agent").call("iface.params", iface=LINK).port is None


# ── conf_peers, allowed, addrs ───────────────────────────────────────────────
def test_conf_peers_are_the_peers_of_the_file_with_ipv4_only_and_no_keys_of_the_link(core_system, core_as):
    mk.Kernel(core_system)
    _link(core_system, peers=[(mk.key(5), "198.51.100.2/32, 192.0.2.0/24, fd00::2/128, garbage")])
    [p] = core_as("agent").call("iface.conf_peers", iface=LINK)
    assert p.pub == mk.key(5) and p.ips == ("198.51.100.2/32", "192.0.2.0/24"), p
    assert mk.priv(0x44) not in repr(p)


def test_allowed_gives_every_line_as_written_even_of_a_peer_with_a_key_out_of_shape(core_system, core_as):
    """По `allowed` считаются занятые адреса: пир с негодным ключом их тоже держит."""
    mk.Kernel(core_system)
    _link(core_system, peers=[(mk.key(5), "198.51.100.2/32"), ("not-a-key", "198.51.100.3/32")])
    agent = core_as("agent")
    assert agent.call("iface.allowed", iface=LINK) == ("198.51.100.2/32", "198.51.100.3/32")
    assert [p.pub for p in agent.call("iface.conf_peers", iface=LINK)] == [mk.key(5)]


def test_addrs_of_a_link_are_its_address_lines_as_written(core_system, core_as):
    mk.Kernel(core_system)
    _link(core_system, extra="")
    assert core_as("agent").call("iface.addrs", iface=LINK) == ("198.51.100.1/30",)


@pytest.mark.parametrize("op", ["iface.conf_peers", "iface.allowed", "iface.addrs"])
def test_reads_of_an_interface_without_config_are_invalid_unknown(core_system, core_as, op):
    mk.Kernel(core_system)
    outcome.assert_refusal(core_as("agent").refused(op, iface=LINK), "invalid", "unknown")


# ── heads ────────────────────────────────────────────────────────────────────
def test_heads_name_every_config_by_name_with_port_table_off_stamp_and_addresses(core_system, core_as):
    mk.server(core_system)
    _link(core_system, stamp=True)
    got = {h.name: h for h in core_as("agent").call("iface.heads")}
    assert sorted(got) == ["awg0", LINK]
    link = got[LINK]
    assert (link.port, link.table_off, link.joining, link.addrs) == (51001, True, True, ("198.51.100.1/30",)), link
    assert (got["awg0"].table_off, got["awg0"].joining) == (False, False)
    assert [h.name for h in core_as("agent").call("iface.heads")] == ["awg0", LINK], "порядок — по имени"


def test_heads_without_the_awg_directory_are_empty(core_system, core_as):
    mk.Kernel(core_system)
    core_system.remove(mk.AWG_DIR)
    assert core_as("agent").call("iface.heads") == ()


def test_a_name_not_in_interface_shape_is_not_an_interface(core_system, core_as):
    mk.Kernel(core_system)
    _link(core_system)
    core_system.file(f"{mk.AWG_DIR}/bad name!.conf", "[Interface]\nListenPort = 1\n")
    core_system.file(f"{mk.AWG_DIR}/notes.txt", "x\n")
    assert [h.name for h in core_as("agent").call("iface.heads")] == [LINK]


def test_one_unreadable_config_makes_heads_a_refusal_with_its_path(core_system, core_as):
    mk.Kernel(core_system)
    _link(core_system)
    core_system.unreadable(f"{mk.AWG_DIR}/awglink2.conf")
    err = core_as("agent").refused("iface.heads")
    outcome.assert_refusal(err, "failed", "read")
    assert core_system.logical(err.data.get("path", "")) == f"{mk.AWG_DIR}/awglink2.conf", err
    assert err.data.get("detail"), "слово errno — в detail"


def test_more_configs_than_the_limit_is_limit_confs_not_a_cut_list(core_system, core_as):
    mk.Kernel(core_system)
    for n in range(CONFS + 1):
        core_system.file(f"{mk.AWG_DIR}/awglink{n}.conf", f"[Interface]\nListenPort = {50000 + n}\n", 0o600)
    err = core_as("agent").refused("iface.heads")
    outcome.assert_refusal(err, "limit", "confs")


def test_heads_carry_no_key(core_system, core_as):
    mk.server(core_system)
    _link(core_system)
    text = repr(core_as("agent").call("iface.heads"))
    assert mk.SERVER_PRIV not in text and mk.priv(0x44) not in text


# ── psk ──────────────────────────────────────────────────────────────────────
def test_psk_is_the_server_shared_key_without_spaces(core_system, core_as):
    mk.Kernel(core_system)
    core_system.file(f"{mk.AWG_DIR}/wireguard_psk.key", f"  {mk.PSK}\n\n", 0o600)
    assert core_as("agent").call("iface.psk") == mk.PSK


def test_psk_without_the_file_is_invalid_unknown(core_system, core_as):
    mk.Kernel(core_system)
    outcome.assert_refusal(core_as("agent").refused("iface.psk"), "invalid", "unknown")


def test_psk_unreadable_is_failed_read(core_system, core_as):
    mk.Kernel(core_system)
    core_system.unreadable(f"{mk.AWG_DIR}/wireguard_psk.key")
    outcome.assert_refusal(core_as("agent").refused("iface.psk"), "failed", "read")


def test_psk_not_in_key_shape_is_failed_read_without_the_value(core_system, core_as):
    mk.Kernel(core_system)
    core_system.file(f"{mk.AWG_DIR}/wireguard_psk.key", "DUMMY-NOT-A-KEY\n", 0o600)
    err = core_as("agent").refused("iface.psk")
    outcome.assert_refusal(err, "failed", "read")
    assert "DUMMY-NOT-A-KEY" not in repr(err.data)


def test_psk_is_marked_secret_by_the_contract():
    assert contract.secret("iface.psk") and contract.secret("iface.image")


# ── image: отказы ────────────────────────────────────────────────────────────
def test_image_of_an_unknown_interface_is_invalid_unknown(core_system, core_as):
    mk.Kernel(core_system)
    outcome.assert_refusal(core_as("agent").refused("iface.image", iface="awg0"), "invalid", "unknown")


def test_image_over_the_peer_limit_is_limit_peers(core_system, core_as):
    from awgbot.core.iface.model import IMAGE_PEERS
    # пиров сверх предела: адреса частной сети /16 интерфейса (в документационные /24 не влезают),
    # ключи — сборкой в коде
    import base64
    peers = [(base64.b64encode(n.to_bytes(4, "big") * 8).decode(), None, f"10.9.{n // 250}.{n % 250 + 2}/32")
             for n in range(IMAGE_PEERS + 1)]
    mk.server(core_system, text=mk.conf_text(addrs=("10.9.0.1/16",), peers=peers), up=False)
    outcome.assert_refusal(core_as("agent").refused("iface.image", iface="awg0"), "limit", "peers")
