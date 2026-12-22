"""Переключение: порядок шагов, причина отказа для возврата, замена кода, канал шлюзов и значения обвязки.

Части `upgrade42-*.sh` настоящие, над временным корнем; система и общие функции awg-bot.sh — подставные. Как это ведёт себя с
настоящим systemd, показывает только виртуальная машина.
"""
from __future__ import annotations

import os

import pytest

from awgbot.core.host.sshdtext import dropin_of
from tests5.upgrade42.switchbox import ENV, U42, UNITS, Box

DROP = f"{UNITS}/ssh.socket.d/awg-bot.conf"
FIRST = ["_u42_stop", "_u42_again", "_u42_twin", "_u42_rebuild", "_u42_gate", "_u42_leftovers", "_u42_code_in"]
LAST = ["_u42_check", "_u42_commit", "_u42_after"]
SERVER = ["_u42_files_in", "_u42_units_in", "_u42_up", "u42_resolver", "u42_route", "u42_socket", "u42_rules_drop", *LAST]
GATEWAY = ["_u42_files_in", "_u42_units_in", "_u42_up", "u42_gw_dns_off", "u42_gateway", *LAST]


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
    at = box.at("/opt/awg-bot")
    (at / ".venvs").chmod(0o700)
    assert box.run(f'U42_ENV="{box.root}{ENV}"; _u42_code_in\n')[0] == 0
    assert (at / ".venvs").stat().st_mode & 0o777 == 0o755, "окружение читают пользователи частей, а не только root"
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
    (True, ROUTING.replace("awg0", "$(id)"), 1, []), (True, ROUTING.replace("CLIENT_DNS2_ADDR=10.8.1.1\n", ""), 0, ["--apply", "--install-unit"]),
    (True, ROUTING.replace("CLIENT_DNS2_ADDR=10.8.1.1", "CLIENT_DNS2_ADDR=$(id)"), 1, []), (True, ROUTING.replace("ADMIN_DNS=10.77.0.1\n", ""), 1, [])])
def test_the_routing_gets_the_values_of_the_host_service(box, unit, text, code, runs):
    box.script("routing-host-setup.sh")
    box.put("/etc/awg-bot/core/routing.env", text)
    if unit:
        box.put(f"{UNITS}/awg-bot-routing.service", "x")
    assert box.run("u42_route\n")[0] == code
    said = box.calls()
    assert [ln.split()[1] for ln in said.splitlines() if "setup.sh" in ln] == runs
    assert said.count("CLIENT_DNS2_ADDR=") == (len(runs) if "DNS2" in text else 0), "нет — значит, не названо и пустым"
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


@pytest.mark.parametrize("mark", [True, False])
@pytest.mark.parametrize("goes", [True, False])
def test_the_shared_dnsmasq_is_stopped_only_when_the_build_says_so(box, goes, mark):
    box.put("/etc/dnsmasq.d/awg-gw-lan.conf", "x")
    box.put("/etc/dnsmasq.d/omv.conf", "x")
    box.put(f"{U42}/stage/host", "LINK=awglink\n" + "DNS_OFF=1\n" * goes)
    if mark:
        box.put("/etc/awg-gw/dnsmasq.installed", "")
    assert box.run("u42_gw_dns_off\n")[0] == 0
    assert ("systemctl disable --now dnsmasq.service" in box.calls()) is goes
    assert not box.at("/etc/awg-gw/dnsmasq.installed").exists()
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
