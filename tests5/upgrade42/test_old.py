"""Что 4.2.0 оставила в ядре: снимается ровно её формы, чужое остаётся, закрытый адрес не открывается ни на миг.

Система — подставная: правила лежат строками `iptables -S`, по файлу на таблицу и цепочку.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from tests5.kit.arch import ROOT
from tests5.kit.shell import brew_tool, fake_cmd
from tests5.kit.shkit import rewrite

U42, AWG = "/var/lib/awg-u42", "/etc/amnezia/amneziawg"
HOST = ("LISTS=/etc/dnsmasq.d/awgbot-routing.conf\nCHANNEL=8787\nLINK=awglink\nLINK=awglink2\nSUBNET=10.8.1.0/24\n"
        "SUBNET=10.9.1.0/24\nADDR=10.8.1.5\nADDR=10.8.1.6\nBLOCKED=10.8.1.5\n")
DNS = "-p {p} -m {p} --dport 53 -j"
OURS = {
    "mangle.PREROUTING": ["-s 10.8.1.0/24 -j AWGBOT_RT", "-s 10.9.1.0/24 -j AWGBOT_RT"],
    "mangle.FORWARD": [f"-o {i} -p tcp -m tcp --tcp-flags SYN,RST SYN -j TCPMSS --clamp-mss-to-pmtu" for i in ("awglink", "awglink2")],
    "nat.PREROUTING": [f"-s 10.8.1.0/24 {d}" for p in ("udp", "tcp") for d in (
        f"-d 10.77.0.1/32 {DNS.format(p=p)} RETURN", f"{DNS.format(p=p)} DNAT --to-destination 10.8.1.1:53")],
    "nat.POSTROUTING": ["-s 10.8.1.0/24 -j MASQUERADE"],
    "filter.FORWARD": ["-s 10.8.1.5/32 -j DROP", "-s 10.8.1.5/32 -j DROP",
                       "-s 10.8.1.0/24 -p tcp -m tcp --dport 853 -j REJECT --reject-with tcp-reset"]}
ALIEN = {
    "mangle.PREROUTING": ["-s 10.8.2.0/24 -j AWGBOT_RT", "-i eth0 -j ACCEPT"],
    "mangle.FORWARD": ["-o eth0 -p tcp -m tcp --tcp-flags SYN,RST SYN -j TCPMSS --clamp-mss-to-pmtu"],
    "nat.PREROUTING": ["-s 172.17.0.0/16 -p udp -m udp --dport 53 -j DNAT --to-destination 10.8.1.1:53",
                       "-s 10.8.1.0/24 -p udp -m udp --dport 53 -j DNAT --to-destination 10.8.1.1:5353"],
    "nat.POSTROUTING": ["-s 10.8.1.0/24 -o awg0 -j ACCEPT", "-s 172.17.0.0/16 -j MASQUERADE"],
    "filter.FORWARD": ["-s 203.0.113.9/32 -j DROP", "-s 10.8.1.0/24 -m comment --comment awg-bot -j ACCEPT",
                       "-s 10.8.1.6/32 -p tcp -j DROP"]}
IPTABLES = '''
S="{state}"; [ "$1 $2" = "-w 5" ] || exit 9; shift 2
t=filter; [ "$1" != -t ] || {{ t="$2"; shift 2; }}
act="$1"; f="$S/ipt/$t.$2"; chain="$2"; shift 2
[ ! -e "$S/no-ipt" ] || exit 4
echo "$act $t $chain $*" >> "$S/calls"
case "$act" in
    -S) [ -e "$f" ] || exit 1; cat "$f" ;;
    -D) [ ! -e "$S/no-del" ] || exit 1
        grep -qxF -- "-A $chain $*" "$f" || exit 1
        [ -e "$S/sticky" ] || {{ awk -v r="-A $chain $*" '$0 == r && !d {{ d = 1; next }} 1' "$f" > "$f.n"; mv "$f.n" "$f"; }} ;;
    -F) : > "$f" ;;
    -X) grep -rqF -- "-j $chain" "$S/ipt/mangle.PREROUTING" && [ ! -e "$S/alien" ] && exit 1; rm "$f" ;;
esac
'''


class Kernel:
    def __init__(self, tmp: Path) -> None:
        tmp = Path(os.path.realpath(tmp))
        self.root, self.state, self.bin = tmp / "fs", tmp / "state", tmp / "bin"
        for d in (self.state / "ipt", self.bin, self.at(AWG), self.at(f"{U42}/stage")):
            d.mkdir(parents=True)
        (self.bin / "bash").symlink_to(brew_tool("bash") or "/usr/bin/bash")
        self.at(f"{U42}/stage/host").write_text(HOST)
        for chain in OURS:
            mixed = [x for pair in zip(ALIEN[chain], OURS[chain]) for x in pair]
            rest = ALIEN[chain][len(OURS[chain]):] + OURS[chain][len(ALIEN[chain]):]
            self.lay(chain, [*mixed, *rest])
        (self.state / "ipt/mangle.AWGBOT_RT").write_text("-N AWGBOT_RT\n-A AWGBOT_RT -j RETURN\n")
        (self.state / "alien").touch()
        (self.state / "shut").write_text("10.8.1.5\n")
        (self.state / "sets").write_text("vpn_u1\nvpn_u1_tmp\nrt_src_u12\nawgbot_rt_probe\nvpn_users\nmine\n")
        s = self.state
        fake_cmd(self.bin / "iptables", IPTABLES.format(state=s))
        fake_cmd(self.bin / "nft", f'echo "nft $*" >> "{s}/calls"\ncase "$1" in\n get) grep -qxF "$(echo "$6" | tr -d "{{}} ")" "{s}/shut" ;;\n'
                                   f' list) [ -e "{s}/tables/$4" ] ;;\nesac\n')
        fake_cmd(self.bin / "ipset", f'case "$1" in list) cat "{s}/sets" ;; destroy) grep -vxF "$2" "{s}/sets" > "{s}/sets.n"; mv "{s}/sets.n" "{s}/sets" ;; esac\n')
        fake_cmd(self.bin / "sleep", f'echo sleep >> "{s}/calls"\n')
        fake_cmd(self.bin / "systemctl", f'echo "systemctl $*" >> "{s}/calls"\n')
        fake_cmd(self.bin / "awg", f'echo "awg $1 $2" >> "{s}/calls"\ncat "$3" > "{s}/synced"\n')
        fake_cmd(self.bin / "awg-quick", 'cat "$2"\n')
        fake_cmd(self.bin / "ip", f'echo "ip $*" >> "{s}/calls"\ncase "$*" in\n "-4 -o addr"*) cat "{s}/addrs" ;;\n'
                                  f' "-4 rule show"*) cat "{s}/rules" ;;\n "link show"*) [ -e "{s}/links/$3" ] ;;\nesac\n')
        (self.state / "rules").write_text("")
        (self.state / "addrs").write_text("2: awg0 inet 10.8.1.1/24 scope global awg0\n2: awg0 inet 169.254.88.1/24 scope global awg0\n")
        self.lib = tmp / "old.sh"
        self.lib.write_text(rewrite((ROOT / "install/lib/upgrade42-old.sh").read_text(encoding="utf-8"), self.root), encoding="utf-8")

    def at(self, path: str) -> Path:
        return self.root / path.lstrip("/")

    def lay(self, chain: str, rules: list[str]) -> None:
        name = chain.partition(".")[2]
        (self.state / "ipt" / chain).write_text(f"-P {name} ACCEPT\n" + "".join(f"-A {name} {r}\n" for r in rules))

    def left(self) -> dict[str, list[str]]:
        return {c: [ln.split(" ", 2)[2] for ln in (self.state / "ipt" / c).read_text().splitlines()[1:]] for c in OURS}

    def gone_with(self, call: str, path: Path) -> None:
        """Вызов `ip`, который и правда убирает."""
        at = self.bin / "ip.body"
        at.write_text(f'case "$*" in "{call} "*) rm -f "{path}" ;; esac\n{at.read_text()}')

    def calls(self) -> list[str]:
        at = self.state / "calls"
        return at.read_text().replace(str(self.root), "").splitlines() if at.exists() else []

    def run(self, call: str) -> tuple[int, str]:
        text = (f'set -euo pipefail\nU42_DIR="{self.root}{U42}"; INSTALL_DIR="{self.root}/opt/awg-bot"; U42_WHY=""\n. "{self.lib}"\n'
                f'{call} || {{ echo "WHY $U42_WHY"; exit 1; }}\necho "OK$U42_WHY"\n')
        env = {"PATH": f"{self.bin}:/usr/bin:/bin", "LC_ALL": "en_US.UTF-8" if os.uname().sysname == "Darwin" else "C.UTF-8"}
        got = subprocess.run([str(self.bin / "bash"), "-c", text], env=env, capture_output=True, text=True, timeout=60)
        assert "unbound" not in got.stderr and "syntax" not in got.stderr, got.stderr
        return got.returncode, got.stdout.strip()


@pytest.fixture
def kernel(tmp_path) -> Kernel:
    return Kernel(tmp_path)


def test_only_the_rules_of_the_old_version_go(kernel):
    assert kernel.run("u42_rules_drop") == (0, "OK")
    assert kernel.left() == ALIEN, "чужое — на месте и в том же порядке"
    assert not (kernel.state / "ipt/mangle.AWGBOT_RT").exists()
    assert (kernel.state / "sets").read_text().split() == ["vpn_users", "mine"]


def test_a_second_run_finds_nothing_to_do(kernel):
    kernel.run("u42_rules_drop")
    assert kernel.run("u42_rules_drop") == (0, "OK") and kernel.left() == ALIEN


def test_a_shut_address_is_not_opened_until_the_new_version_shuts_it(kernel):
    (kernel.state / "shut").write_text("")
    code, said = kernel.run("u42_rules_drop")
    assert code == 1 and "10.8.1.5" in said and kernel.calls().count("sleep") == 60
    assert not [c for c in kernel.calls() if c.startswith("-D")], "ни одного правила не снято"


def test_an_address_opened_by_the_old_version_is_not_waited_for(kernel):
    """Закрыт в базе, а правила нет: ждать нечего."""
    kernel.lay("filter.FORWARD", ALIEN["filter.FORWARD"])
    (kernel.state / "shut").write_text("")
    assert kernel.run("u42_rules_drop")[0] == 0 and "sleep" not in kernel.calls()


@pytest.mark.parametrize("broken, why", [("no-ipt", "не читаются"), ("no-del", "не снято: mangle"), ("sticky", "вернулись")])
def test_a_rule_that_stays_is_a_refusal(kernel, broken, why):
    (kernel.state / broken).touch()
    code, said = kernel.run("u42_rules_drop")
    assert code == 1 and why in said


ACCT = """table inet awg_bot_acct { # handle 9
	counter rf_up { # handle 1
		packets 1 bytes 2
	}
	counter rfp_up { # handle 3
		packets 0 bytes 0
	}
	counter rfp_dn { # handle 4
		packets 0 bytes 0
	}
	chain forward { # handle 5
		oifname "awglink" counter name "rf_up" # handle 6
%s	}
}
"""
PAIR = '\t\tiifname "awgpair" counter name "rfp_up" # handle 7\n\t\toifname "awgpair" counter name "rfp_dn" # handle 8\n'
COUNTERS = ["delete counter inet awg_bot_acct rfp_up", "delete counter inet awg_bot_acct rfp_dn"]


def acct(kernel: Kernel, text: str | None, refuse: int = 0) -> tuple[int, list[str]]:
    """Таблица учёта и что с ней сделано; `refuse` — сколько раз ядро откажет."""
    s = kernel.state
    if text is not None:
        (s / "acct").write_text(text)
    (s / "refuse").write_text("x\n" * refuse)
    fake_cmd(kernel.bin / "nft", f'if [ "$1" = -a ]; then cat "{s}/acct"; exit; fi\ncat > "{s}/in"\n'
                                 f'if [ -s "{s}/refuse" ]; then sed -i.b 1d "{s}/refuse"; exit 1; fi\ncat "{s}/in" >> "{s}/done"\n')
    code = kernel.run("u42_rfp_drop")[0]
    return code, (s / "done").read_text().splitlines() if (s / "done").exists() else []


def test_the_counters_of_the_pair_leave_the_accounting(kernel):
    rules = [f"delete rule inet awg_bot_acct forward handle {n}" for n in (7, 8)]
    assert acct(kernel, ACCT % PAIR) == (0, [*rules, *COUNTERS]), "счётчик с правилом ядро не отдаст"


@pytest.mark.parametrize("text, refuse, want", [
    (ACCT % "", 0, (0, COUNTERS)), (ACCT % "", 2, (0, COUNTERS)), (ACCT % "", 3, (1, [])), (None, 0, (0, [])),
    ("table inet awg_bot_acct { # handle 9\n\tcounter rf_up { # handle 1\n\t}\n}\n", 0, (0, []))])
def test_the_accounting_itself_stays(kernel, text, refuse, want):
    assert acct(kernel, text, refuse) == want


CONF = """# mine
[Interface]
PrivateKey = DUMMY=
Address = 10.8.1.1/24, 169.254.88.1/24
Address = 169.254.88.2/24
ListenPort = 443

[Peer]
PublicKey = A=
AllowedIPs = 10.8.1.5/32

[Peer]
PublicKey = PROBE=
AllowedIPs = 169.254.88.7/32, 169.254.88.8/32

[Peer]
PublicKey = MIXED=
AllowedIPs = 10.8.1.6/32, 169.254.88.9/32
"""


def test_probes_leave_the_file_and_the_kernel(kernel):
    at = kernel.at(f"{AWG}/awg0.conf")
    at.write_text(CONF)
    at.chmod(0o600)
    assert kernel.run(f'u42_probes_drop "{kernel.root}{AWG}" awg0') == (0, "OK")
    want = CONF.replace(", 169.254.88.1/24", "").replace("Address = 169.254.88.2/24\n", "").replace("[Peer]\nPublicKey = PROBE=\nAllowedIPs = 169.254.88.7/32, 169.254.88.8/32\n\n", "")
    assert at.read_text() == want and at.stat().st_mode & 0o777 == 0o600 and [p.name for p in at.parent.iterdir()] == ["awg0.conf"]
    assert (kernel.state / "synced").read_text() == want
    assert [c for c in kernel.calls() if "del" in c] == ["ip addr del 169.254.88.1/24 dev awg0"]


@pytest.mark.parametrize("line, code", [("SUBNET=169.254.88.0/24", 0), ("ADDR=169.254.88.7", 1)])
def test_a_block_of_probes_in_use_is_left_alone(kernel, line, code):
    at = kernel.at(f"{AWG}/awg0.conf")
    at.write_text(CONF)
    with kernel.at(f"{U42}/stage/host").open("a") as f:
        f.write(f"{line}\n")
    assert kernel.run(f'u42_probes_drop "{kernel.root}{AWG}" awg0')[0] == code and at.read_text() == CONF


def test_a_file_without_probes_is_not_touched(kernel):
    kernel.at(f"{AWG}/awg0.conf").write_text("[Interface]\nAddress = 10.8.1.1/24\n")
    assert kernel.run(f'u42_probes_drop "{kernel.root}{AWG}" awg0')[0] == 0
    assert kernel.calls() == []


def reserve(kernel: Kernel) -> None:
    for name in ("quorum-probe", "reserve-zone", "reserve-pair", "reserve-gw"):
        at = kernel.at(f"/opt/awg-bot/install/{name}-setup.sh")
        at.parent.mkdir(parents=True, exist_ok=True)
        at.write_text(f'echo "{name} $1 ${{QUO_CONF_DIR:-}}" >> "{kernel.state}/calls"; exit 1\n')


def test_what_the_reserve_left_goes_by_the_scripts_of_the_old_version(kernel):
    reserve(kernel)
    (kernel.state / "rules").write_text("151:\tfrom 10.8.1.9 iif awgpair [detached] lookup 151 \n151:\tfrom all fwmark 0x1 lookup 9\n")
    kernel.at(f"{AWG}/awgpair.conf").write_text("x")
    assert kernel.run(f'u42_reserve_drop server "{kernel.root}{AWG}"') == (0, "OK")
    said = kernel.calls()
    assert [c.strip() for c in said if "reserve" in c or "quorum" in c] == [
        "quorum-probe --wipe", "reserve-zone --teardown", "reserve-zone --wipe", "reserve-pair --rollback"]
    assert [c for c in said if "rule del" in c] == ["ip -4 rule del pref 151 from 10.8.1.9 iif awgpair lookup 151"]
    assert not kernel.at(f"{AWG}/awgpair.conf").exists()


def test_the_empty_shell_of_the_guest_goes_too(kernel):
    """Скрипты 4.2.0 пространство имён оставляют до перезагрузки: с ним перенос отказывал бы и при повторе."""
    reserve(kernel)
    shell = kernel.at("/run/netns/awg-guest")
    shell.parent.mkdir(parents=True)
    shell.touch()
    code, said = kernel.run(f'u42_reserve_drop server "{kernel.root}{AWG}"')
    assert code == 1 and said == "WHY остатки резерва не убраны: awg-guest"
    kernel.gone_with("netns del", shell)
    assert kernel.run(f'u42_reserve_drop server "{kernel.root}{AWG}"') == (0, "OK") and not shell.exists()
    assert "ip netns del awg-guest" in kernel.calls() and "ip netns del awg-quo" not in kernel.calls()


def test_the_gateway_wipes_its_own_probes_too(kernel):
    reserve(kernel)
    assert kernel.run(f'u42_reserve_drop gateway "{kernel.root}{AWG}"') == (0, "OK")
    assert [c.strip() for c in kernel.calls() if "reserve" in c or "quorum" in c] == [
        "quorum-probe --wipe", "quorum-probe --wipe /var/lib/awg-gw/quorum", "reserve-gw --remove"]


@pytest.mark.parametrize("kind, name", [("links", "awgpair"), ("tables", "awg_quo")])
def test_a_reserve_that_did_not_go_is_a_refusal(kernel, kind, name):
    reserve(kernel)
    (kernel.state / kind).mkdir()
    (kernel.state / kind / name).touch()
    code, said = kernel.run(f'u42_reserve_drop server "{kernel.root}{AWG}"')
    assert code == 1 and said == f"WHY остатки резерва не убраны: {name}"
