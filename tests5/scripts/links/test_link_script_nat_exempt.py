"""install/routing-link-setup.sh: исключение линка из маскарада — проверка
словами, а не правило iptables (`nat_exempt_check` в `--adopt` и `--reassert`).

Исключение держит таблица бота `inet awg_bot_guard` (её собирает бот и ставит
core): `oifname != { …, "<линк>" } … masquerade`. Скрипт исключение не ставит,
а прежнее правило iptables той же цели (`-o <линк> -j ACCEPT` в nat
POSTROUTING) снимает: над таблицей оно ничего не решает, а «две точки правды»
расходятся при первой правке.

Цена ошибки: скрипт снова вставляет `iptables -t nat -I` — две точки правды, и
при снятии линка из бота правило iptables остаётся; цикл снятия без предела —
`--reassert` из юнита при загрузке висит вечно на iptables, который на `-C`
всегда отвечает 0 (обёртки iptables-nft на части систем), и линк не
поднимается вовсе; ненулевой код проверки — юнит линка «упал», хотя линк
поднят. Сообщение «исключение есть» при исключении для соседнего линка
(`awglink22` вместо `awglink2`) — человек не ищет, почему шлюз видит адрес ВПС.

Скрипт гоняется целиком под sh с подставными `iptables` (с состоянием цепочки),
`nft`, `systemctl`, `awg`, `awg-quick`, `ip`; хост не трогается.
"""
from __future__ import annotations

import subprocess

import pytest

from tests5.kit.shell import SH, fake_cmd
from tests5.scripts.links.test_link_script_rekey import SCRIPT, VPS_LIVE

pytestmark = pytest.mark.unit

LINK = "awglink2"
OLD = f"-s 10.8.1.0/24 -o {LINK} -j ACCEPT"
HAS = "исключение из маскарада есть (таблица awg_bot_guard)"
WILL = "исключение из маскарада поставит сверка бота (таблица awg_bot_guard)"


def _table(*ifs: str) -> str:
    """`nft list table inet awg_bot_guard` с исключением этих интерфейсов."""
    names = ", ".join(f'"{i}"' for i in ifs)
    return ("table inet awg_bot_guard {\n"
            "\tchain postrouting {\n"
            "\t\ttype nat hook postrouting priority srcnat; policy accept;\n"
            f"\t\toifname != {{ {names} }} ip saddr @tunnel_nets4 masquerade\n"
            "\t}\n}\n")


class _Vps:
    """ВПС для режимов `--adopt` и `--reassert`. `chain` — правила nat
    POSTROUTING подставного iptables (`-C`/`-D`/`-I` честно по файлу);
    `always_there` — `-C` всегда отвечает 0, а `-D` ничего не снимает;
    `guard` — текст таблицы бота (None — таблицы нет, `nft list` — код 1)."""

    def __init__(self, tmp):
        self.tmp = tmp
        self.bin = tmp / "bin"; self.bin.mkdir()
        self.conf_dir = tmp / "amneziawg"; self.conf_dir.mkdir()
        (self.conf_dir / f"{LINK}.conf").write_text(VPS_LIVE, encoding="utf-8")
        self.unit = tmp / "awg-link@.service"
        self.log = tmp / "calls.log"; self.log.write_text("", encoding="utf-8")
        self.chain = tmp / "nat.POSTROUTING"; self.chain.write_text("", encoding="utf-8")
        self.flag = tmp / "always"
        self.guard_file = tmp / "guard.nft"
        fake_cmd(self.bin / "id", "echo 0\n")
        for name in ("systemctl", "install", "mkdir", "awg-quick", "ip", "awg"):
            fake_cmd(self.bin / name, f'echo "{name} $*" >> {self.log}\nexit 0\n')
        fake_cmd(self.bin / "iptables",
                 f'echo "iptables $*" >> {self.log}\n'
                 f'R={self.chain}\n'
                 '[ "$1" = -t ] && shift 2\n'
                 'op="$1"; shift 2\n'
                 f'[ -f {self.flag} ] && exit 0\n'
                 'case "$op" in\n'
                 '  -C) grep -qxF -- "$*" "$R"; exit $? ;;\n'
                 '  -D) grep -qxF -- "$*" "$R" || exit 1\n'
                 '      awk -v r="$*" \'!d && $0 == r {d = 1; next} {print}\' "$R" > "$R.t" && mv "$R.t" "$R"; exit 0 ;;\n'
                 '  -I|-A) printf "%s\\n" "$*" >> "$R"; exit 0 ;;\n'
                 'esac\nexit 2\n')
        fake_cmd(self.bin / "nft",
                 f'echo "nft $*" >> {self.log}\n'
                 f'[ "$1 $2 $3 $4" = "list table inet awg_bot_guard" ] && [ -f {self.guard_file} ] '
                 f'&& {{ cat {self.guard_file}; exit 0; }}\n'
                 'echo "Error: No such file or directory" >&2; exit 1\n')

    def rules(self, *lines: str) -> None:
        self.chain.write_text("".join(ln + "\n" for ln in lines), encoding="utf-8")

    def always_there(self) -> None:
        self.flag.write_text("1", encoding="utf-8")

    def guard(self, text: str | None) -> None:
        if text is None:
            self.guard_file.unlink(missing_ok=True)
        else:
            self.guard_file.write_text(text, encoding="utf-8")

    def run(self, mode: str) -> subprocess.CompletedProcess:
        self.log.write_text("", encoding="utf-8")
        env = {"PATH": f"{self.bin}:/usr/bin:/bin", "LINK_IF": LINK, "LINK_CIDR": "10.99.99.4/30",
               "LINK_PORT": "8443", "CONF_DIR": str(self.conf_dir), "UNIT_TEMPLATE": str(self.unit),
               "GW_CONF_OUT": str(self.tmp / f"gw-{LINK}.conf"), "_APP_YAML": str(self.tmp / "нет.yaml"),
               "CLIENT_SUBNET": "10.8.1.0/24", "LINK_KEEPALIVE": "25-35"}
        return subprocess.run([SH, str(SCRIPT), mode], capture_output=True, text=True, env=env, timeout=30)

    def calls(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines()

    def chain_now(self) -> list[str]:
        return [ln for ln in self.chain.read_text(encoding="utf-8").splitlines() if ln]


@pytest.fixture
def vps(tmp_path):
    return _Vps(tmp_path)


MODES = pytest.mark.parametrize("mode", ["--adopt", "--reassert"])


@MODES
def test_without_the_bot_table_it_says_the_bot_will_put_it_and_puts_nothing(vps, mode):
    r = vps.run(mode)
    assert r.returncode == 0, r.stdout + r.stderr
    assert WILL in r.stdout, r.stdout
    assert HAS not in r.stdout
    assert not [c for c in vps.calls() if c.startswith("iptables -t nat -I")], vps.calls()
    assert vps.chain_now() == [], "скрипт поставил правило NAT"


@MODES
def test_with_the_exemption_in_the_bot_table_it_says_so(vps, mode):
    vps.guard(_table("awg0", "awglink", LINK))
    r = vps.run(mode)
    assert r.returncode == 0, r.stdout + r.stderr
    assert HAS in r.stdout and WILL not in r.stdout, r.stdout


@MODES
def test_the_exemption_of_a_lookalike_link_is_not_taken_for_ours(vps, mode):
    """Исключение есть только у `awglink22` — для `awglink2` его нет."""
    vps.guard(_table("awg0", LINK + "2"))
    r = vps.run(mode)
    assert WILL in r.stdout and HAS not in r.stdout, r.stdout


@MODES
def test_a_bot_table_without_masquerade_for_the_link_is_not_an_exemption(vps, mode):
    vps.guard("table inet awg_bot_guard {\n\tchain input {\n\t\tiifname \"awglink2\" accept\n\t}\n}\n")
    r = vps.run(mode)
    assert WILL in r.stdout, r.stdout


@MODES
def test_the_former_iptables_exemption_is_dropped_with_every_copy(vps, mode):
    foreign = "-s 172.17.0.0/16 ! -o docker0 -j MASQUERADE"
    vps.rules(OLD, foreign, OLD)
    r = vps.run(mode)
    assert r.returncode == 0, r.stdout + r.stderr
    assert vps.chain_now() == [foreign], vps.chain_now()
    assert [c for c in vps.calls() if c.startswith("iptables -t nat -D")] == [f"iptables -t nat -D POSTROUTING {OLD}"] * 2


@MODES
def test_an_iptables_that_always_says_present_does_not_spin(vps, mode):
    """`-C` всегда 0, `-D` ничего не снимает: снятие обрывается пределом, а
    скрипт кончается кодом 0 — юнит линка при загрузке не висит."""
    vps.always_there()
    r = vps.run(mode)
    assert r.returncode == 0, r.stdout + r.stderr
    dels = [c for c in vps.calls() if c.startswith("iptables -t nat -D")]
    assert 1 <= len(dels) <= 8, len(dels)
    assert WILL in r.stdout


def test_a_missing_nft_is_still_exit_0(vps):
    (vps.bin / "nft").unlink()
    r = vps.run("--reassert")
    assert r.returncode == 0 and WILL in r.stdout, r.stdout + r.stderr


def test_the_plan_names_the_check_not_an_iptables_insert(vps):
    """План нового линка (без --apply) обещает проверку исключения, а не
    вставку правила iptables, и ничего не запускает."""
    env = {"PATH": f"{vps.bin}:/usr/bin:/bin", "LINK_IF": "awglink3", "LINK_CIDR": "10.99.99.8/30",
           "LINK_PORT": "8443", "CONF_DIR": str(vps.conf_dir), "UNIT_TEMPLATE": str(vps.unit),
           "GW_CONF_OUT": str(vps.tmp / "gw-awglink3.conf"), "_APP_YAML": str(vps.tmp / "нет.yaml"),
           "CLIENT_SUBNET": "10.8.1.0/24", "LINK_KEEPALIVE": "25-35", "ENDPOINT_HOST": "vps.example.org"}
    r = subprocess.run([SH, str(SCRIPT)], capture_output=True, text=True, timeout=30, env=env)
    assert "iptables -t nat -I" not in r.stdout, r.stdout
    assert "проверить исключение 10.8.1.0/24 → awglink3 из маскарада" in r.stdout, r.stdout + r.stderr
    assert not [c for c in vps.calls() if c.startswith("iptables -t nat")], vps.calls()
