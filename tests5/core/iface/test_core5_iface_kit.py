"""Самопроверка подставного ядра тестов `iface` (`_make.py`): программы отвечают по картине так,
как отвечали бы настоящие, — иначе тесты модуля проверяли бы выдумку.

Цена ошибки: подставное ядро, принимающее строки awg-quick в `syncconf`, пропустит тело,
которое не срезает директивы (на хосте `awg syncconf` такой файл отвергает и пир не встаёт);
неверно выведенный открытый ключ — тесты `params` сверяли бы не тот ключ.
"""
from __future__ import annotations

import base64
import json
import subprocess

from tests5.core.iface import _make as mk


def _run(system, prog, *args, stdin=b""):
    p = subprocess.run([str(system.path(f"/usr/sbin/{prog}")), *args], input=stdin, capture_output=True,
                       timeout=30, check=False)
    return p.stdout.decode(), p.stderr.decode(), p.returncode


def test_the_public_key_is_the_x25519_of_rfc_7748():
    a = bytes.fromhex("77076d0a7318a57d3c16c17251b26645df4c2f87ebc0992ab177fba51db92c2a")
    want = bytes.fromhex("8520f0098930a754748b7ddcb43ef75a0dbf3a0d26381af4eba4a98eaa9b4e6a")
    assert mk.pub_of(base64.b64encode(a).decode()) == base64.b64encode(want).decode()


def test_awg_pubkey_answers_the_same_key(core_system):
    mk.Kernel(core_system)
    out, _err, code = _run(core_system, "awg", "pubkey", stdin=(mk.SERVER_PRIV + "\n").encode())
    assert (out.strip(), code) == (mk.pub_of(mk.SERVER_PRIV), 0)


def test_a_dump_shows_the_interface_and_its_peers(core_system):
    k = mk.Kernel(core_system)
    k.up("awg0", peers={mk.key(1): {"allowed": ["192.0.2.2/32"], "hs": 1700000000, "rx": 5, "tx": 7}})
    out, _err, code = _run(core_system, "awg", "show", "awg0", "dump")
    lines = out.splitlines()
    assert code == 0 and len(lines) == 2, out
    assert lines[1].split("\t")[:4] == [mk.key(1), "(none)", "(none)", "192.0.2.2/32"]
    assert _run(core_system, "awg", "show", "interfaces")[0].split() == ["awg0"]


def test_a_missing_interface_is_refused_like_the_real_program(core_system):
    mk.Kernel(core_system)
    _out, err, code = _run(core_system, "awg", "show", "awg9", "dump")
    assert code == 1 and "No such device" in err


def test_syncconf_refuses_awg_quick_lines_and_takes_a_stripped_file(core_system):
    k = mk.Kernel(core_system)
    k.up("awg0")
    text = mk.conf_text(peers=[(mk.key(1), None, "192.0.2.2/32")])
    core_system.file("/tmp/a.conf", text)
    _o, err, code = _run(core_system, "awg", "syncconf", "awg0", "/tmp/a.conf")
    assert code == 1 and "Address" in err, "Address в syncconf должен отвергаться, как у настоящего awg"
    stripped = "\n".join(ln for ln in text.splitlines() if not ln.startswith("Address"))
    _o, _e, code = _run(core_system, "awg", "syncconf", "awg0", "/dev/stdin", stdin=stripped.encode())
    assert code == 0 and set(k.peers("awg0")) == {mk.key(1)}


def test_set_adds_and_removes_a_peer_and_reads_the_shared_key_from_a_file(core_system):
    k = mk.Kernel(core_system)
    k.up("awg0")
    core_system.file("/tmp/psk", mk.PSK + "\n")
    _run(core_system, "awg", "set", "awg0", "peer", mk.key(2), "preshared-key", "/tmp/psk", "allowed-ips",
         "192.0.2.3/32")
    assert k.peers("awg0")[mk.key(2)]["psk"] == mk.PSK
    _run(core_system, "awg", "set", "awg0", "peer", mk.key(2), "remove")
    assert k.peers("awg0") == {}


def test_ip_answers_one_line_and_json_forms_and_edits_addresses(core_system):
    k = mk.Kernel(core_system)
    k.up("awg0")
    out = _run(core_system, "ip", "-4", "-o", "addr", "show", "dev", "awg0")[0]
    assert "inet 192.0.2.1/24" in out and out.count("\n") == 1
    _run(core_system, "ip", "addr", "add", "192.0.2.129/25", "dev", "awg0")
    found = json.loads(_run(core_system, "ip", "-j", "-4", "addr", "show")[0])
    assert {"eth0", "lo", "awg0"} == {i["ifname"] for i in found}
    assert k.get()["ifaces"]["awg0"]["addrs"] == ["192.0.2.1/24", "192.0.2.129/25"]


def test_awg_quick_up_reads_the_config_and_down_drops_the_interface(core_system):
    k = mk.Kernel(core_system)
    core_system.file(f"{mk.AWG_DIR}/awg0.conf", mk.conf_text(peers=[(mk.key(1), None, "192.0.2.2/32")],
                                                             extra_iface="PostUp = true\n"))
    assert _run(core_system, "awg-quick", "up", "awg0")[2] == 0
    assert set(k.peers("awg0")) == {mk.key(1)} and k.get()["ifaces"]["awg0"]["ups"] == ["PostUp = true"]
    assert _run(core_system, "awg-quick", "down", "awg0")[2] == 0
    assert "awg0" not in k.get()["ifaces"]


def test_a_planted_failure_answers_its_code(core_system):
    k = mk.Kernel(core_system)
    k.up("awg0")
    k.fail("syncconf", code=1)
    assert _run(core_system, "awg", "syncconf", "awg0", "/dev/stdin")[2] == 1
    k.heal()
    assert _run(core_system, "awg", "show", "awg0")[2] == 0
