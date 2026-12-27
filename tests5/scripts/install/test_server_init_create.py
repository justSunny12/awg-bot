"""install/awg-server-init.sh на хосте, где сервера ещё нет: ветка создания — ключи, конфиг интерфейса, общий PSK,
ip_forward, автозагрузка и уборка, когда интерфейс не поднялся. Прогоном скрипта с подставными программами: режимы
и состав файлов читаются с диска после прогона.

Цена ошибки: закрытый ключ сервера или общий PSK читает любой пользователь хоста; конфиг с негодным ключом или без
пересылки — сервер «создан», а у пользователей нет связи; конфиг, оставшийся после неудачи, повторная установка
принимает за готовый сервер и больше его не поднимает.
"""
from __future__ import annotations

import base64
import stat
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import fake_cmd

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "install" / "awg-server-init.sh"
PRIV = base64.b64encode(b"\xab" * 32).decode()
PSK = base64.b64encode(b"\xcd" * 32).decode()
ROOT_CHECK = '"${EUID:-$(id -u)}" -eq 0 ]] || die not_root'
SYSCTL_LINE = 'SYSCTL_FILE="/etc/sysctl.d/99-awg-bot.conf"'


class _Host:
    """Чистый хост под временным каталогом: программы подставные, `sysctl -w` пишет значение в файл, как ядро."""

    def __init__(self, base: Path) -> None:
        self.quick = base / "amnezia" / "amneziawg"
        self.conf = self.quick / "awg0.conf"
        self.psk = self.quick / "wireguard_psk.key"
        self.sysctl = base / "99-awg-bot.conf"
        self.forward = base / "net.ipv4.ip_forward"
        self.forward.write_text("0\n", encoding="utf-8")
        self.calls = base / "calls.log"
        self.calls.write_text("", encoding="utf-8")
        self.bin = base / "bin"
        self.bin.mkdir()
        log = f'echo "${{0##*/}} $*" >> "{self.calls}"\n'
        fake_cmd(self.bin / "awg", f'{log}case "$1" in genkey) echo "{PRIV}" ;; genpsk) echo "{PSK}" ;; *) exit 1 ;; esac\n')
        fake_cmd(self.bin / "sysctl",
                 f'{log}for a in "$@"; do case "$a" in *=*) echo "${{a#*=}}" > "{base}/${{a%%=*}}" ;; esac; done\n')
        fake_cmd(self.bin / "awg-quick", log)
        self.modprobe(0)
        self.systemctl(0)
        # права и файл sysctl хоста — подстановкой: тест идёт без root и не пишет в /etc
        src = SCRIPT.read_text(encoding="utf-8")
        for old, new in ((ROOT_CHECK, "1 -eq 1 ]] || die not_root"), (SYSCTL_LINE, f'SYSCTL_FILE="{self.sysctl}"')):
            assert src.count(old) == 1, old
            src = src.replace(old, new)
        self.script = base / "server-init.sh"
        self.script.write_text(src, encoding="utf-8")

    def modprobe(self, rc: int) -> None:
        fake_cmd(self.bin / "modprobe", f'echo "modprobe $*" >> "{self.calls}"\nexit {rc}\n')

    def systemctl(self, rc: int) -> None:
        """Рядом с вызовом — был ли к нему конфиг: уборка отличима от конфига, которого не создавали."""
        fake_cmd(self.bin / "systemctl",
                 f'c=no-conf; [ -f "{self.conf}" ] && c=conf\necho "systemctl $* [$c]" >> "{self.calls}"\nexit {rc}\n')

    def run(self, port: str = "43125") -> tuple[subprocess.CompletedProcess, dict[str, str]]:
        env = {"PATH": f"{self.bin}:/usr/bin:/bin", "AWG_IF": "awg0", "AWG_QUICK_DIR": str(self.quick),
               "SUBNET_PREFIX": "10.9.1", "LISTEN_PORT": port}
        # umask хоста — обычный 022: закрытые режимы обязан дать сам скрипт
        cp = subprocess.run(["bash", str(self.script)], env=env, capture_output=True, text=True, timeout=60,
                            stdin=subprocess.DEVNULL, umask=0o022)
        return cp, dict(line.split("=", 1) for line in cp.stdout.splitlines() if "=" in line)

    def called(self) -> list[str]:
        return self.calls.read_text(encoding="utf-8").splitlines()


@pytest.fixture
def host(tmp_path) -> _Host:
    return _Host(tmp_path)


def _mode(path: Path) -> str:
    return oct(stat.S_IMODE(path.stat().st_mode))


def _iface(conf: Path) -> dict[str, str]:
    head, *lines = conf.read_text(encoding="utf-8").splitlines()
    assert head == "[Interface]", head
    pairs = [tuple(line.split(" = ", 1)) for line in lines]
    assert len(dict(pairs)) == len(pairs), f"ключ повторён: {pairs}"
    return dict(pairs)


def test_the_directory_and_both_secrets_are_closed_to_others(host):
    cp, _ = host.run()
    assert cp.returncode == 0, cp.stderr
    assert _mode(host.quick) == "0o700", "каталог конфигов открыт другим пользователям хоста"
    assert _mode(host.conf) == "0o600", "конфиг с закрытым ключом сервера читают другие"
    assert _mode(host.psk) == "0o600", "общий PSK читают другие"
    assert sorted(p.name for p in host.quick.iterdir()) == ["awg0.conf", "wireguard_psk.key"], \
        "рядом осталась черновая копия с ключом"


def test_an_open_directory_and_psk_left_on_the_host_are_closed_and_the_psk_kept(host):
    """Каталог завёл пакет или прежняя установка с обычными правами. PSK — тот же: им уже могут пользоваться."""
    host.quick.mkdir(parents=True)
    host.quick.chmod(0o755)
    host.psk.write_text("DUMMY\n", encoding="utf-8")
    host.psk.chmod(0o644)
    cp, _ = host.run()
    assert cp.returncode == 0, cp.stderr
    assert (_mode(host.quick), _mode(host.psk)) == ("0o700", "0o600"), "прежние открытые права остались"
    assert host.psk.read_text(encoding="utf-8") == "DUMMY\n", "существующий PSK перевыпущен"


def test_the_config_carries_the_generated_key_and_the_named_topology(host):
    cp, kv = host.run()
    assert cp.returncode == 0, cp.stderr
    got = _iface(host.conf)
    assert set(got) == {"Address", "ListenPort", "PrivateKey", "Jc", "Jmin", "Jmax", "S1", "S2",
                        "H1", "H2", "H3", "H4"}, got
    assert got["PrivateKey"] == PRIV, "в конфиге не тот ключ, что выдал awg genkey"
    assert (got["Address"], got["ListenPort"]) == ("10.9.1.1/24", "43125")
    assert host.psk.read_text(encoding="utf-8") == f"{PSK}\n"
    assert kv == {"AWG_IF": "awg0", "CONF": str(host.conf), "LISTEN_PORT": "43125", "SUBNET_PREFIX": "10.9.1",
                  "SUBNET_CIDR": "10.9.1.0/24", "SERVER_ADDR": "10.9.1.1", "CREATED": "1"}, cp.stdout
    for secret in (PRIV, PSK):
        assert secret not in cp.stdout + cp.stderr, "секрет ушёл в вывод установки"


def test_the_obfuscation_is_within_what_every_client_accepts(host):
    """Числа случайные, поэтому сверяются границы; порт не назван — тоже свой, из диапазона."""
    cp, kv = host.run(port="")
    assert cp.returncode == 0, cp.stderr
    got = {k: int(v) for k, v in _iface(host.conf).items() if k not in ("Address", "PrivateKey")}
    assert 20000 <= got["ListenPort"] <= 60000 and kv["LISTEN_PORT"] == str(got["ListenPort"]), got
    assert 3 <= got["Jc"] <= 10 and (got["Jmin"], got["Jmax"]) == (50, 1000), got
    assert 15 <= got["S1"] <= 150 and 15 <= got["S2"] <= 150 and got["S1"] + 56 != got["S2"], got
    heads = [got[f"H{n}"] for n in range(1, 5)]
    assert len(set(heads)) == 4 and all(5 <= h <= 2147483647 for h in heads), "типы пакетов неразличимы"


def test_forwarding_is_on_now_and_after_a_reboot_and_the_interface_is_enabled(host):
    cp, _ = host.run()
    assert cp.returncode == 0, cp.stderr
    assert host.forward.read_text(encoding="utf-8") == "1\n", "пересылка не включена до перезагрузки"
    assert host.sysctl.read_text(encoding="utf-8") == "net.ipv4.ip_forward = 1\n"
    assert _mode(host.sysctl) == "0o644"
    assert "systemctl enable --now awg-quick@awg0 [conf]" in host.called(), host.called()


def test_a_config_is_removed_when_the_interface_did_not_come_up_and_a_retry_creates_the_server(host):
    """Останься конфиг — повтор установки ответил бы «сервер уже есть» и больше его не поднимал."""
    host.systemctl(1)
    cp, kv = host.run()
    assert cp.returncode == 1 and "ОШИБКА[iface_down_removed]" in cp.stderr, cp.stdout + cp.stderr
    assert kv == {}, "отказ, а установщику отдана топология"
    assert "systemctl enable --now awg-quick@awg0 [conf]" in host.called(), "до подъёма дело не дошло"
    assert "awg-quick down awg0" in host.called(), "наполовину поднятый интерфейс оставлен"
    assert [p.name for p in host.quick.iterdir()] == ["wireguard_psk.key"], "конфиг неподнявшегося сервера остался"
    host.systemctl(0)
    cp, kv = host.run()
    assert cp.returncode == 0 and kv.get("CREATED") == "1", cp.stdout + cp.stderr
    assert _iface(host.conf)["PrivateKey"] == PRIV


def test_without_the_kernel_module_nothing_is_created(host):
    host.modprobe(1)
    cp, kv = host.run()
    assert cp.returncode == 1 and "ОШИБКА[module]" in cp.stderr and kv == {}, cp.stdout + cp.stderr
    assert not host.quick.exists() and not host.sysctl.exists(), "хост изменён до отказа"
    assert host.called() == ["modprobe amneziawg"], host.called()
