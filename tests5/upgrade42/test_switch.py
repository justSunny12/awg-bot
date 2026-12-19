"""Переключение: порядок шагов, причина отказа для возврата, замена кода, канал шлюзов и значения обвязки.

Части `upgrade42-*.sh` настоящие, над временным корнем; система и общие функции awg-bot.sh — подставные. Как это ведёт себя с
настоящим systemd, показывает только виртуальная машина.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from awgbot.core.host.sshdtext import dropin_of
from tests5.kit.arch import ROOT
from tests5.kit.shell import brew_tool, fake_cmd
from tests5.kit.shkit import rewrite

U42, ENV = "/var/lib/awg-u42", "/opt/awg-bot/.venvs/new"
UNITS = "/etc/systemd/system"
DROP = f"{UNITS}/ssh.socket.d/awg-bot.conf"
HEAD = '''
set -euo pipefail
INSTALL_DIR="{root}/opt/awg-bot"; DATA_DIR="{root}/var/lib/awg-bot"; ETC_DIR="{root}/etc/awg-bot"; CORE_CONF="$ETC_DIR/core"
SELF_LINK="{root}/usr/local/bin/awg-bot"; AGENT_USER=awg-agent; UNIT_PATH="{root}/etc/systemd/system/awg-bot.service"
log() {{ echo "LOG $*"; }}; warn() {{ echo "WARN $*"; }}; die() {{ echo "DIE $*"; exit 1; }}
install_dir_open() {{ :; }}; venv_switch() {{ ln -sfn "$1" "$INSTALL_DIR/venv"; }}; venv_prune() {{ :; }}
. "{lib}/upgrade42-switch.sh"
'''
FIRST = ["_u42_stop", "_u42_again", "_u42_twin", "_u42_rebuild", "_u42_gate", "_u42_leftovers", "_u42_code_in"]
LAST = ["_u42_check", "_u42_commit", "_u42_after"]
SERVER = ["_u42_files_in", "_u42_units_in", "_u42_up", "u42_resolver", "u42_route", "u42_socket", "u42_rules_drop", *LAST]
GATEWAY = ["_u42_files_in", "_u42_units_in", "_u42_up", "u42_gw_dns_off", "u42_gateway", *LAST]


class Box:
    def __init__(self, tmp: Path) -> None:
        tmp = Path(os.path.realpath(tmp))
        self.root, self.bin, self.lib, self.log = tmp / "fs", tmp / "bin", tmp / "lib", tmp / "calls"
        for d in (self.bin, self.lib, self.at(U42) / "stage", self.at("/opt/awg-bot/install"), self.at(UNITS), self.at("/usr/local/bin")):
            d.mkdir(parents=True)
        (self.bin / "bash").symlink_to(brew_tool("bash") or "/usr/bin/bash")
        for name in ("systemctl", "nft", "ss", "sleep"):
            fake_cmd(self.bin / name, f'echo "{name} $*" >> "{self.log}"\n[ "{name}" != nft ] || [ "$1" != -f ] || cat >> "{self.log}"\n'
                                      f'[ "{name}" != ss ] || cat "{tmp}/ss"\n')
        (tmp / "ss").write_text("LISTEN 0 128 0.0.0.0:2222 0.0.0.0:*\n")
        self.ss = tmp / "ss"
        for part in ("", "-prev", "-back", "-old", "-net", "-switch"):
            text = (ROOT / "install/lib" / f"upgrade42{part}.sh").read_text(encoding="utf-8")
            (self.lib / f"upgrade42{part}.sh").write_text(rewrite(text, self.root), encoding="utf-8")

    def at(self, path: str) -> Path:
        return self.root / path.lstrip("/")

    def put(self, path: str, text: str) -> Path:
        self.at(path).parent.mkdir(parents=True, exist_ok=True)
        self.at(path).write_text(text, encoding="utf-8")
        return self.at(path)

    def script(self, name: str) -> None:
        self.put(f"/opt/awg-bot/install/{name}", f'echo "{name} $*" >> "{self.log}"\nenv | grep -E "^(CLIENT|ADMIN|AWG_IF|DNS_T|LINK|LAN|PEER|RES|GATEWAY|HOST_C)" | sort >> "{self.log}"\n')

    def calls(self) -> str:
        return self.log.read_text().replace(str(self.root), "") if self.log.exists() else ""

    def run(self, body: str) -> tuple[int, str]:
        env = {"PATH": f"{self.bin}:/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL": "en_US.UTF-8" if os.uname().sysname == "Darwin" else "C.UTF-8"}
        got = subprocess.run([str(self.bin / "bash"), "-c", HEAD.format(root=self.root, lib=self.lib) + body], env=env,
                             capture_output=True, text=True, timeout=60)
        assert "unbound" not in got.stderr and "syntax" not in got.stderr, got.stderr
        return got.returncode, got.stdout.replace(str(self.root), "")


@pytest.fixture
def box(tmp_path) -> Box:
    return Box(tmp_path)


def steps(names: list[str], broken: str = "", how: str = "return 1") -> str:
    """Шаги — заглушками: каждая называет себя; `broken` отказывает."""
    return "".join(f'{n}() {{ echo "STEP {n}"; {how if n == broken else ":"}; }}\n' for n in names)


def done(said: str) -> list[str]:
    return [ln.split()[1] for ln in said.splitlines() if ln.startswith("STEP")]


def test_the_first_half_hands_over_to_the_code_in_its_place(box):
    box.put("/opt/awg-bot/awg-bot.sh", 'echo "NEXT $*"\n')
    code, said = box.run(steps(FIRST) + f'u42_switch server /etc/amnezia {ENV}\n')
    assert code == 0 and done(said) == FIRST and said.endswith(f"NEXT __u42 finish server /etc/amnezia {ENV}\n")


@pytest.mark.parametrize("role, names", [("server", SERVER), ("gateway", GATEWAY)])
def test_the_second_half_goes_in_order(box, role, names):
    """Бот и уборка — после отметки удачи; прежние правила снимаются, когда новые уже стоят."""
    code, said = box.run(steps(names) + f"u42_finish {role} /etc/amnezia {ENV}\n")
    assert code == 0 and done(said) == names and not (box.at(U42) / "why").exists()


@pytest.mark.parametrize("how, why", [("return 1", "шаг «проверяю» не отработал (код 1)"), ('U42_WHY="own words"; return 1', "own words"),
                                      ('die "shared words"', "shared words"), ("false; echo GONE", "шаг «проверяю» не отработал (код 1)")])
def test_a_refusal_stops_everything_and_leaves_its_reason(box, how, why):
    code, said = box.run(steps(SERVER, "_u42_check", how) + f"u42_finish server /etc/amnezia {ENV}\n")
    assert code == 1 and done(said)[-1] == "_u42_check" and "GONE" not in said
    assert (box.at(U42) / "why").read_text() == f"{why}\n"


def test_the_new_code_replaces_the_old_one_whole(box):
    for path in ("awgbot/old.py", ".hidden", "install/x.sh", ".venvs/old/keep", ".u42-code/awgbot/new.py", ".u42-code/awg-bot.sh", ".u42-code/.dot"):
        box.put(f"/opt/awg-bot/{path}", path)
    assert box.run(f'U42_ENV="{box.root}{ENV}"; _u42_code_in\n')[0] == 0
    at = box.at("/opt/awg-bot")
    assert sorted(str(p.relative_to(at)) for p in at.rglob("*") if p.is_file()) == [".dot", ".venvs/old/keep", "awg-bot.sh", "awgbot/new.py"]
    assert os.readlink(at / "venv") == str(box.at(ENV)) and os.access(at / "awg-bot.sh", os.X_OK)
    assert os.readlink(box.at("/usr/local/bin/awg-bot")) == str(at / "awg-bot.sh")


@pytest.mark.parametrize("role, chain, way", [("server", "input", "iifname"), ("gateway", "output", "oifname")])
def test_the_channel_is_shut_on_the_links_only(box, role, chain, way):
    box.put(f"{U42}/stage/host", "CHANNEL=8787\nLINK=awglink\nLINK=awglink2\n")
    assert box.run(f"U42_ROLE={role}; _u42_gate\n")[0] == 0
    said = box.calls()
    assert f"hook {chain} priority -10; policy accept;" in said
    assert [ln.strip() for ln in said.splitlines() if "dport" in ln] == [
        f'{way} "{i}" tcp dport 8787 reject with tcp reset' for i in ("awglink", "awglink2")]


@pytest.mark.parametrize("now, code", [("slot_1=1\n", 0), ("slot_1=1\nslot_2=1\n", 1)])
def test_what_was_agreed_to_must_come_out_again(box, now, code):
    box.put(f"{U42}/counts", "slot_1=1\n")
    box.put(f"{U42}/stage/counts", now)
    box.put(f"{U42}/stage/host", "LISTS=/etc/dnsmasq.d/a.conf\n")
    box.put(f"{U42}/lists", "/etc/dnsmasq.d/a.conf\n")
    assert box.run("U42_ROLE=server; u42_build() { :; }\n_u42_rebuild\n")[0] == code


def test_the_resolver_takes_every_address_of_the_old_one(box):
    box.script("awg-resolver-setup.sh")
    box.put(f"{U42}/stage/host", "LISTS=/etc/dnsmasq.d/lists.conf\n".replace("/etc", f"{box.root}/etc"))
    for name in ("awgbot-base", "lists", "mine"):
        box.put(f"/etc/dnsmasq.d/{name}.conf", "x")
    box.put("/etc/dnsmasq.d/awgbot-resolver.conf", "cache-size=1\nlisten-address=10.8.1.1\nlisten-address=10.9.1.1\n")
    assert box.run("u42_resolver\n")[0] == 0
    assert [ln for ln in box.calls().splitlines() if "setup" in ln] == [
        "awg-resolver-setup.sh install 10.8.1.1", "awg-resolver-setup.sh add 10.9.1.1"]
    assert [p.name for p in box.at("/etc/dnsmasq.d").iterdir()] == ["mine.conf"]


ROUTING = "# head\nCLIENT_SUBNET=10.8.1.0/24\nCLIENT_DNS_ADDR=10.8.1.1\nCLIENT_DNS2_ADDR=10.8.1.1\nADMIN_DNS=10.77.0.1\nAWG_IF=awg0\n"


@pytest.mark.parametrize("unit, text, code, runs", [
    (True, ROUTING, 0, ["--apply", "--install-unit"]), (False, ROUTING, 0, []),
    (True, ROUTING.replace("awg0", "$(id)"), 1, []), (True, ROUTING.replace("ADMIN_DNS=10.77.0.1\n", ""), 1, [])])
def test_the_routing_gets_the_values_of_the_host_service(box, unit, text, code, runs):
    box.script("routing-host-setup.sh")
    box.put("/etc/awg-bot/core/routing.env", text)
    if unit:
        box.put(f"{UNITS}/awg-bot-routing.service", "x")
    assert box.run("u42_route\n")[0] == code
    said = box.calls()
    assert [ln.split()[1] for ln in said.splitlines() if "setup.sh" in ln] == runs
    assert said.count("DNS_TAKEOVER=1") == bool(runs) and said.count("AWG_IF=awg0") == len(runs)


def test_the_gateway_keeps_the_values_of_its_unit(box):
    box.script("routing-gw-setup.sh")
    box.put(f"{U42}/stage/host", "LINK=awglink\n")
    box.put(f"{UNITS}/awg-link-gw.service", '[Service]\nEnvironment=CLIENT_SUBNET=10.8.1.0/24\nEnvironment=LINK_IF=awglink\n'
            'Environment="ADMIN_IPS=10.8.1.2 10.8.1.3"\nEnvironment=GATEWAY_PUBKEY=DUMMY=\nEnvironment=LAN_MODE=1\n')
    assert box.run("u42_gateway /etc/amnezia\n")[0] == 0
    said = box.calls().splitlines()
    assert "routing-gw-setup.sh --apply /etc/amnezia/awglink.conf" in said
    assert {"ADMIN_IPS=10.8.1.2 10.8.1.3", "GATEWAY_PUBKEY=DUMMY=", "LAN_MODE=1", "HOST_CONF_DIR=/etc/amnezia"} <= set(said)


@pytest.mark.parametrize("ours", [True, False])
def test_the_shared_dnsmasq_is_stopped_only_when_it_is_ours(box, ours):
    box.put("/etc/dnsmasq.d/awg-gw-lan.conf", "x")
    box.put("/etc/dnsmasq.d/omv.conf", "x")
    if ours:
        box.put("/etc/awg-gw/dnsmasq.installed", "")
    assert box.run("u42_gw_dns_off\n")[0] == 0
    assert ("systemctl disable --now dnsmasq.service" in box.calls()) is ours
    assert [p.name for p in box.at("/etc/dnsmasq.d").iterdir()] == ["omv.conf"]


WAS = "[Socket]\nListenStream=\nListenStream=2222\n"


@pytest.mark.parametrize("text, heard, code, now", [
    (WAS, "0.0.0.0", 0, dropin_of(2222)), (WAS, "[::]", 1, dropin_of(2222)), (WAS + "Backlog=9\n", "0.0.0.0", 0, WAS + "Backlog=9\n")])
def test_the_login_socket_keeps_its_port_on_both_families(box, text, heard, code, now):
    at = box.put(DROP, text)
    box.ss.write_text(f"LISTEN 0 128 {heard}:2222 {heard}:*\n")
    assert box.run("u42_socket\n")[0] == code and at.read_text() == now


@pytest.mark.parametrize("deaf, code, notes", [
    ("", 0, []), ("10.9.1.1", 1, None), ("example.com", 0, ["внешних имён"]), ("10.77.0.1", 0, ["администратора"])])
def test_the_resolver_must_answer_and_the_rest_is_told(box, deaf, code, notes):
    """Порт занят — ещё не ответ. Внешний DNS и резолвер администратора возврата не стоят, но молчать о них нельзя."""
    box.put(f"{U42}/dns", "10.8.1.1\n10.9.1.1\n")
    box.put("/etc/awgbot-admin-dns/dnsmasq.conf", "port=53\nlisten-address=10.77.0.1\n")
    box.put(f"{U42}/stage/report.txt", "REPORT\n")
    got, said = box.run(f'u42_asks() {{ [[ " $* " != *" {deaf or "-"} "* ]]; }}\nu42_dns_check\n_u42_commit\n')
    assert got == code
    if notes is None:
        assert not (box.at(U42) / "COMMIT").exists()
        return
    text = (box.at(U42) / "report.txt").read_text()
    assert text.startswith("REPORT\n") and (box.at(U42) / "COMMIT").exists()
    assert len(text.splitlines()) == (1 if not notes else 4) and all(n in text for n in notes)


def test_no_resolver_is_nothing_to_ask(box):
    box.put(f"{U42}/dns", "")
    assert box.run('u42_asks() { echo ASKED; return 1; }\nu42_dns_check\n') == (0, "")
