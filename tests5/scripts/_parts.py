"""Общие заготовки тестов скриптов поставки: функции скрипта по тексту, временный корень снятия установки,
прежние правила перехвата DNS.

Функции гоняются bash'ем из настоящих скриптов. Абсолютные пути функции
(`/usr/local/sbin`, `/etc`, `/run`, `/var/lib`) переписаны во временный корень;
`rm`, `systemctl`, `ip`, `nft`, `sh`, `mountpoint`, `umount`, `awg-quick` —
функции-журналы: ничего на машине прогона не удаляется и не снимается.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from tests5.kit.shell import core_funcs, core_globals, flat, put_core_env, sh_func

ROOT = Path(__file__).resolve().parents[2]
CLI = (ROOT / "awg-bot.sh").read_text(encoding="utf-8")
INSTALLER = (ROOT / "install" / "awg-bot-install.sh").read_text(encoding="utf-8")

# вход reconfigure и uninstall (замок установки, сторож, проба замка заданий) и отпуск замка перед агентом —
# пустые: их проверяет test_jobs_lock_probe.py, обвязкам шагов они не мешают
GATE_OFF = "install_gate() { :; }; update_unlock() { :; }; update_mark_clear() { :; }"

# шаги установщика, которые перенастройка роли шлюза заменяет журналом
STUBS = ("require_root", "ensure_awg_kernel", "ensure_python", "ensure_resolver_sets", "ensure_fw_tools", "ensure_venv_ready", "seed_conf",
         "core_env_seed", "install_unit", "core_start", "systemctl", "cleanup_delivery", "warn", "log", "sleep",
         "parts_users", "parts_dirs", "agent_up")


def _func(text: str, name: str) -> str:
    m = re.search(rf"^{re.escape(name)}\(\) \{{.*?^\}}$", text, re.S | re.M)
    assert m, f"нет функции {name}()"
    return m.group(0)


def _rooted(body: str) -> str:
    """Абсолютные пути функции — под $R (временный корень)."""
    for prefix in ("/usr/local/sbin/", "/etc/", "/run/", "/var/lib/", "/root/", "/opt/"):
        body = re.sub(rf'(?<![\w$./-]){re.escape(prefix)}', f'$R{prefix}', body)
    return body


class _Host:
    """Временный корень и журнал вызовов; правило iif awggr-h стоит `rules` раз."""

    def __init__(self, tmp: Path, *, rules: int = 2):
        self.tmp = tmp
        self.root = tmp / "root"
        self.log = tmp / "calls.log"
        self.log.write_text("", encoding="utf-8")
        self.rules = tmp / "rules"
        self.rules.write_text(f"{rules}\n", encoding="utf-8")
        self.zone = tmp / "zone-copy.sh"

    def put(self, rel: str, text: str = "", *, exe: bool = False) -> Path:
        p = self.root / rel.lstrip("/")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        if exe:
            p.chmod(0o755)
        return p

    def zone_script(self, *, fail: bool = False) -> Path:
        self.zone.write_text(f'echo "zone $*" >> "{self.log}"\n' + ("exit 1\n" if fail else "exit 0\n"),
                             encoding="utf-8")
        return self.zone

    def stubs(self) -> str:
        log = self.log
        return "\n".join([
            f'R="{self.root}"',
            f'_j() {{ echo "$*" | sed "s#$R##g" >> "{log}"; }}',
            'rm() { _j "rm $*"; }', 'systemctl() { _j "systemctl $*"; }', 'nft() { _j "nft $*"; return 1; }',
            'sh() { _j "sh $*"; }', 'umount() { _j "umount $*"; }', 'awg-quick() { _j "awg-quick $*"; }',
            'userdel() { _j "userdel $*"; }',
            'mountpoint() { return 0; }', 'setsid() { :; }',
            # ip rule del: правило снимается, пока стоит; остальное — журнал
            f'ip() {{ _j "ip $*"; if [ "$1 $2" = "rule del" ]; then n=$(cat "{self.rules}"); '
            f'[ "$n" -gt 0 ] || return 1; echo $((n - 1)) > "{self.rules}"; fi; return 0; }}',
            'ok() { echo "OK $*"; }', 'warn() { echo "WARN $*"; }', 'log() { echo "LOG $*"; }',
            'confirm() { return 1; }',
        ])

    def calls(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines()

    def rules_left(self) -> int:
        return int(self.rules.read_text(encoding="utf-8").strip())


# ── awg-bot uninstall: хвост ────────────────────────────────────────────────

# каталог конфигов AWG из настроек и конфиги продукта в нём — тем же правилом, что у возврата (хвост снятия
# снимает пиры-зонды и линки только в своих конфигах)
OWN_FUNCS = ("prev_data_dir_ok", "prev_data_awg_dir", "iface_conf_names", "prev_own_is", "prev_own_list",
             "install_role", "yaml_get_in")


def own_part() -> str:
    """Функции «свои конфиги AWG» и их глобальные; настройки — под $ETC_DIR, файл читается как есть."""
    src = flat()
    return "\n".join(['CORE_ENV="$ETC_DIR/core/core.env"; AGENT_CONF="$ETC_DIR/agent"',
                      'UNIT_PATH="$R/etc/systemd/system/awg-bot.service"; IFACE_FIXED_UNITS="awg-link-gw.service"',
                      'part_read() { [[ -f "$1" ]] && cat -- "$1"; }', core_funcs(src),
                      *(sh_func(src, n) for n in OWN_FUNCS)])


def tail_part() -> str:
    """Что хвосту снятия нужно сверх его функции: свои конфиги AWG и вынос прежних конфигов интерфейсов."""
    return own_part() + "\n" + _rooted(_func(CLI, "iface_prev_out"))


def _post(h: _Host, *, zone: str | None, role: str = "server") -> subprocess.CompletedProcess:
    env_zone = f'AWG_ZONE_SCRIPT="{zone}"' if zone is not None else "unset AWG_ZONE_SCRIPT"
    prog = "\n".join(["set -uo pipefail", h.stubs(), core_globals("$R"),
                      f'DATA_DIR="{h.tmp}/data"; ETC_DIR="{h.tmp}/etc-awg-bot"', tail_part(),
                      f'SELF_PATH="{h.tmp}/self"', f"AWG_ROLE={role}", env_zone,
                      _rooted(_func(CLI, "cmd_post_uninstall")), "cmd_post_uninstall"])
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                          env={"PATH": "/usr/bin:/bin"})


# ── установщик со сносом прошлой установки ─────────────────────────────────

def _wipe(h: _Host, *, role: str = "main") -> subprocess.CompletedProcess:
    inst = h.tmp / "inst"
    (inst / "install").mkdir(parents=True, exist_ok=True)
    put_core_env(h.tmp / "etc", role)
    prog = "\n".join(["set -uo pipefail", h.stubs(),
                      f'INSTALL_DIR="{inst}"; ETC_DIR="{h.tmp / "etc"}"; DATA_DIR="{h.tmp / "data"}"',
                      f'SELF_LINK="{h.tmp / "link"}"',
                      _func(INSTALLER, "installed_role"), _func(INSTALLER, "awg_dir_ok"),
                      _rooted(_func(INSTALLER, "wipe_previous")), "wipe_previous"])
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                          env={"PATH": "/usr/bin:/bin"})


# ── правила перехвата DNS выпуска без core ──────────────────────────────────

SUBNET = "10.8.1.0/24"
REJECT = f"-s {SUBNET} -p tcp --dport 853 -j REJECT --reject-with tcp-reset"
ADMIN_DNS = "10.255.53.53"


def _legacy_rules(dns_addr: str) -> dict[str, list[str]]:
    """Прежние правила перехвата и отказа DoT так, как их ставил прежний выпуск."""
    nat = []
    for p in ("udp", "tcp"):
        nat.append(f"-s {SUBNET} -d {ADMIN_DNS} -p {p} --dport 53 -j RETURN")
        nat.append(f"-s {SUBNET} -p {p} --dport 53 -j DNAT --to-destination {dns_addr}:53")
    return {"nat.PREROUTING": nat, "filter.FORWARD": [REJECT]}
