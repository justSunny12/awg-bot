"""dnsmasq при снятии установки (awg-bot.sh `cmd_post_uninstall`, установщик
`wipe_previous`). Обе роли держат свой экземпляр резолвера — сервер `awgbot-dns`
(/etc/awgbot-dns), шлюз `awg-gw-dns` (/etc/awg-gw/dns) — и снимают его целиком
вместе с обвязкой: остановка, снятие с автозагрузки, файл юнита, каталог. Системная
служба dnsmasq и её каталог настроек не трогаются ни на одной роли: на шлюзе ими
может владеть OMV или его плагин; прежняя отметка «dnsmasq ставил продукт» больше
ничего не решает.

Хвост гоняется bash'ем из настоящего скрипта во временном корне (обвязка
test_reserve_uninstall): rm, systemctl, sh — журналы.

Цена ошибки: выключенный чужой dnsmasq — сломанная служба другого хозяина хоста
(DNS локальной сети под OMV); оставленный свой юнит — экземпляр, который на
загрузке зовёт снятый каталог.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import core_globals
from tests5.scripts._parts import CLI, INSTALLER, _func, _Host, _rooted, tail_part

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]


def _confirm(*, binding: bool = True) -> str:
    """Ответы человека: снять обвязку роли — по слову теста, прочее — «нет»."""
    return ('confirm() { case "$1" in '
            f'*"Снять её"*) return {0 if binding else 1} ;; '
            '*) return 1 ;; esac; }')


def _post(h: _Host, role: str, *, extra: str = "", **answers) -> subprocess.CompletedProcess:
    prog = "\n".join(["set -uo pipefail", h.stubs(), core_globals("$R"),
                      f'DATA_DIR="{h.tmp}/data"; ETC_DIR="{h.tmp}/etc-awg-bot"',
                      f'SELF_PATH="{h.tmp}/self"', f"AWG_ROLE={role}", "unset AWG_ZONE_SCRIPT",
                      tail_part(), _rooted(_func(CLI, "cmd_post_uninstall")), _confirm(**answers), extra, "cmd_post_uninstall"])
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                          env={"PATH": "/usr/bin:/bin"})


def _dns(h: _Host) -> list[str]:
    return [c for c in h.calls() if c.startswith("systemctl ") and c.split()[-1] == "dnsmasq"]


def _said(r: subprocess.CompletedProcess) -> list[str]:
    """Строки хвоста о dnsmasq (пути каталога теста могут нести это имя — по началу строки)."""
    return [ln for ln in r.stdout.splitlines() if re.match(r"(OK|LOG|WARN) dnsmasq ", ln)]


OWN = ("systemctl disable --now awgbot-dns", "rm -f /etc/systemd/system/awgbot-dns.service", "rm -rf /etc/awgbot-dns")


def _server(tmp: Path) -> _Host:
    """Сервер со своим экземпляром резолвера и чужими настройками системного dnsmasq рядом."""
    h = _Host(tmp)
    h.put("/etc/awgbot-dns/dnsmasq.conf", "bind-interfaces\n")
    h.put("/etc/awgbot-dns/conf.d/awgbot-resolver.conf", "listen-address=192.0.2.1\n")
    h.put("/etc/awgbot-dns/conf.d/awgbot-routing.conf", "nftset=/example.org/4#inet#awg_bot_route#ru4\n")
    h.put("/etc/systemd/system/awgbot-dns.service", "[Service]\n")
    h.put("/etc/dnsmasq.d/local.conf", "server=203.0.113.53\n")
    return h


# ── сервер ───────────────────────────────────────────────────────────────────

def test_the_server_removes_its_own_resolver_whole_and_leaves_the_system_dnsmasq_alone(tmp_path):
    h = _server(tmp_path)
    r = _post(h, "server")
    assert r.returncode == 0, r.stdout + r.stderr
    calls = h.calls()
    assert all(c in calls for c in OWN), calls
    assert _dns(h) == [] and not [c for c in calls if "dnsmasq.service" in c] and not _said(r), calls
    assert not [c for c in calls if "/etc/dnsmasq.d" in c], "чужие настройки системного dnsmasq тронуты"


def test_a_kept_binding_keeps_the_own_resolver(tmp_path):
    h = _server(tmp_path)
    r = _post(h, "server", binding=False)
    assert r.returncode == 0 and not [c for c in h.calls() if "awgbot-dns" in c], h.calls()


def test_the_own_resolver_alone_is_found_as_a_binding(tmp_path):
    """Обвязки транзита нет, свой экземпляр есть — снятие его находит и убирает."""
    h = _Host(tmp_path)
    h.put("/etc/systemd/system/awgbot-dns.service", "[Service]\n")
    _post(h, "server")
    assert all(c in h.calls() for c in OWN), h.calls()


# ── шлюз ─────────────────────────────────────────────────────────────────────

GW_OWN = ("systemctl disable --now awg-gw-dns.service", "rm -f /etc/systemd/system/awg-gw-dns.service")


def _gateway(tmp: Path, *, script: bool = True) -> _Host:
    """Шлюз со своим экземпляром резолвера, чужими настройками системного dnsmasq рядом и прежней отметкой."""
    h = _Host(tmp)
    h.put("/etc/awg-gw/dns/dnsmasq.conf", "bind-dynamic\n")
    h.put("/etc/awg-gw/dns/conf.d/awg-gw-base.conf", "listen-address=127.0.0.1,192.0.2.10\n")
    h.put("/etc/awg-gw/dnsmasq.installed")
    h.put("/etc/systemd/system/awg-gw-dns.service", "[Service]\n")
    h.put("/etc/dnsmasq.d/omv.conf", "interface=eth0\n")
    if script:
        h.put("/usr/local/sbin/routing-gw-setup.sh", "exit 0\n", exe=True)
    return h


def _untouched(h: _Host) -> None:
    calls = h.calls()
    assert _dns(h) == [] and not [c for c in calls if "dnsmasq.service" in c], calls
    assert not [c for c in calls if "/etc/dnsmasq.d" in c], "чужие настройки системного dnsmasq тронуты"
    assert (h.root / "etc/dnsmasq.d/omv.conf").read_text(encoding="utf-8") == "interface=eth0\n"


@pytest.mark.parametrize("script", [True, False])
def test_a_gateway_removes_its_own_resolver_and_never_touches_the_system_dnsmasq(tmp_path, script):
    """И мимо скрипта обвязки (копии нет): юнит своего экземпляра снимается снятием самим, каталог — с
    /etc/awg-gw; прежняя отметка системную службу не выключает."""
    h = _gateway(tmp_path, script=script)
    r = _post(h, "gateway")
    assert r.returncode == 0, r.stdout + r.stderr
    calls = h.calls()
    assert all(c in calls for c in GW_OWN) and "rm -rf /etc/awg-gw /var/lib/awg-gw" in calls, calls
    assert calls.index(GW_OWN[0]) < calls.index(GW_OWN[1]) \
        < max(i for i, c in enumerate(calls) if c == "systemctl daemon-reload"), calls
    _untouched(h)
    assert not _said(r), r.stdout


def test_a_kept_gateway_binding_keeps_its_resolver(tmp_path):
    h = _gateway(tmp_path)
    r = _post(h, "gateway", binding=False)
    assert r.returncode == 0 and not [c for c in h.calls() if "awg-gw-dns" in c], h.calls()
    _untouched(h)


def test_the_gateway_resolver_unit_alone_is_found_as_a_binding(tmp_path):
    h = _Host(tmp_path)
    h.put("/etc/systemd/system/awg-gw-dns.service", "[Service]\n")
    _post(h, "gateway")
    assert all(c in h.calls() for c in GW_OWN), h.calls()


# ── установщик со сносом ─────────────────────────────────────────────────────

def _wipe(h: _Host, *, mark: bool) -> subprocess.CompletedProcess:
    etc = h.tmp / "etc"
    (etc / "conf").mkdir(parents=True, exist_ok=True)
    (etc / "conf" / "app.yaml").write_text("# role: \"gateway\"\n", encoding="utf-8")
    if mark:
        (etc / "dnsmasq.installed").write_text("", encoding="utf-8")
    prog = "\n".join(["set -uo pipefail", h.stubs(),
                      f'INSTALL_DIR="{h.tmp / "inst"}"; ETC_DIR="{etc}"; DATA_DIR="{h.tmp / "data"}"',
                      f'SELF_LINK="{h.tmp / "link"}"',
                      # каталоги установки — настоящим rm: отметка обязана пережить снос каталога настроек
                      f'rm() {{ _j "rm $*"; case "$*" in *"{etc}"*) /bin/rm "$@" ;; esac; }}',
                      _func(INSTALLER, "installed_role"),
                      _rooted(_func(INSTALLER, "wipe_previous")), "wipe_previous"])
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                          env={"PATH": "/usr/bin:/bin"})


def _wipe_gw(h: _Host) -> subprocess.CompletedProcess:
    etc = h.tmp / "etc"
    (etc / "core").mkdir(parents=True, exist_ok=True)
    (etc / "core" / "core.env").write_text("AWG_CORE_ROLE=gateway\n", encoding="utf-8")
    prog = "\n".join(["set -uo pipefail", h.stubs(),
                      f'INSTALL_DIR="{h.tmp / "inst"}"; ETC_DIR="{etc}"; DATA_DIR="{h.tmp / "data"}"',
                      f'SELF_LINK="{h.tmp / "link"}"',
                      _func(INSTALLER, "installed_role"),
                      _rooted(_func(INSTALLER, "wipe_previous")), "wipe_previous"])
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                          env={"PATH": "/usr/bin:/bin"})


@pytest.mark.parametrize("script", [True, False])
def test_the_wiping_install_on_a_gateway_removes_its_resolver_and_never_touches_the_system_dnsmasq(tmp_path, script):
    h = _gateway(tmp_path, script=script)
    r = _wipe_gw(h)
    assert r.returncode == 0, r.stdout + r.stderr
    calls = h.calls()
    assert all(c in calls for c in GW_OWN) and "rm -rf /etc/awg-gw /var/lib/awg-gw" in calls, calls
    assert calls.index(GW_OWN[1]) < max(i for i, c in enumerate(calls) if c == "systemctl daemon-reload"), calls
    _untouched(h)


def test_the_wiping_install_removes_its_own_resolver_and_leaves_the_system_dnsmasq_alone(tmp_path):
    h = _server(tmp_path)
    r = _wipe(h, mark=True)
    assert r.returncode == 0, r.stdout + r.stderr
    calls = h.calls()
    assert all(c in calls for c in OWN), calls
    assert _dns(h) == [] and not [c for c in calls if "dnsmasq.service" in c], calls
    assert not (tmp_path / "etc" / "dnsmasq.installed").exists(), "отметку сервера больше никто не читает"


# ── отметка прежних выпусков ─────────────────────────────────────────────────

def test_no_one_reads_the_dnsmasq_mark_any_more():
    """Отметку «dnsmasq ставил продукт» не кладёт и не читает никто: системную службу продукт не ставит и не
    трогает ни на одной роли (снять её следы с 4.2.x — дело переноса)."""
    for path in ("install/awg-resolver-setup.sh", "install/routing-gw-setup.sh"):
        assert "dnsmasq.installed" not in (ROOT / path).read_text(encoding="utf-8"), path
    assert "dnsmasq.installed" not in _func(CLI, "cmd_post_uninstall")
    assert "dnsmasq.installed" not in _func(INSTALLER, "wipe_previous")
