"""dnsmasq при снятии установки (awg-bot.sh `cmd_post_uninstall`, установщик
`wipe_previous`). Сервер: свой экземпляр резолвера (`awgbot-dns`, каталог
/etc/awgbot-dns) снимается целиком вместе с обвязкой; системная служба dnsmasq
не трогается и не возвращается. Шлюз: поставил продукт (отметка) и чужих настроек
в dnsmasq нет — служба выключается и снимается с автозагрузки; чужие настройки
есть — служба не трогается, строка называет файл; обвязку оставили — dnsmasq ей
нужен, не трогается вовсе. Шлюз: отметка была всегда, без неё
dnsmasq чужой — без вопроса; скрипт обвязки по отметке выключил бы dnsmasq и
при чужих настройках, поэтому отметка уходит до него, а решает общий шаг.

Хвост гоняется bash'ем из настоящего скрипта во временном корне (обвязка
test_reserve_uninstall): rm, systemctl, sh — журналы.

Цена ошибки: пакет, поставленный продуктом, после снятия остаётся с
умолчаниями — слушает порт 53 на всех адресах хоста или падает на каждой
загрузке, упираясь в системный резолвер (так было на стенде); выключенный
чужой dnsmasq — сломанная чужая служба; отметка, прочитанная после удаления
/etc/awg-bot, — никогда не найдена.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import SCRIPT, core_globals
from tests5.scripts._parts import CLI, INSTALLER, _func, _Host, _rooted

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
DISABLE = "systemctl disable --now dnsmasq"
RESTART = "systemctl try-restart dnsmasq"
OFF = "OK dnsmasq выключен и снят с автозагрузки: его ставил awg-bot, других настроек в нём нет"


def _confirm(*, binding: bool = True, stop: bool = False, wipe_mark: Path | None = None) -> str:
    """Ответы человека: снять обвязку роли, выключить dnsmasq без отметки; удаление
    каталога настроек — «да» и настоящим rm отметки (как сделал бы хвост)."""
    etc = f'/bin/rm -f "{wipe_mark}"; return 0' if wipe_mark else "return 1"
    return ('confirm() { case "$1" in '
            f'*"Снять её"*) return {0 if binding else 1} ;; '
            f'*"Остановить dnsmasq"*) return {0 if stop else 1} ;; '
            f'*"секреты + конфиг"*) {etc} ;; '
            '*) return 1 ;; esac; }')


def _post(h: _Host, role: str, *, extra: str = "", **answers) -> subprocess.CompletedProcess:
    prog = "\n".join(["set -uo pipefail", h.stubs(), core_globals("$R"),
                      f'DATA_DIR="{h.tmp}/data"; ETC_DIR="{h.tmp}/etc-awg-bot"',
                      f'SELF_PATH="{h.tmp}/self"', f"AWG_ROLE={role}", "unset AWG_ZONE_SCRIPT",
                      _rooted(_func(CLI, "cmd_post_uninstall")), _confirm(**answers), extra, "cmd_post_uninstall"])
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

def test_a_gateway_without_its_script_copy_still_turns_its_dnsmasq_off(tmp_path):
    """Копии скрипта обвязки нет: отметка ушла бы вместе с /etc/awg-gw, а dnsmasq
    остался бы включённым."""
    h = _Host(tmp_path)
    h.put("/etc/awg-gw/dnsmasq.installed")
    r = _post(h, "gateway")
    assert r.returncode == 0, r.stdout + r.stderr
    assert _dns(h) == [DISABLE] and OFF in r.stdout, r.stdout


def test_a_gateway_hides_the_mark_from_its_script_and_keeps_a_foreign_dnsmasq(tmp_path):
    h = _Host(tmp_path)
    h.put("/etc/awg-gw/dnsmasq.installed")
    h.put("/usr/local/sbin/routing-gw-setup.sh", "exit 0\n", exe=True)
    h.put("/etc/dnsmasq.d/awg-gw-base.conf", "listen-address=127.0.0.1\n")
    h.put("/etc/dnsmasq.d/omv.conf", "interface=eth0\n")
    r = _post(h, "gateway")
    calls = h.calls()
    assert calls.index("rm -f /etc/awg-gw/dnsmasq.installed") \
        < calls.index("sh /usr/local/sbin/routing-gw-setup.sh --rollback"), calls
    assert _dns(h) == [], "скрипт обвязки сам перечитывает dnsmasq; выключать чужой нельзя"
    assert f"LOG dnsmasq оставлен включённым: в нём есть настройки не от awg-bot ({h.root}/etc/dnsmasq.d/omv.conf)" \
        in r.stdout, r.stdout


def test_a_gateway_dnsmasq_without_a_mark_was_there_before_and_stays(tmp_path):
    h = _Host(tmp_path)
    h.put("/etc/awg-gw/gateway.status", "DUMMY\n")
    r = _post(h, "gateway", stop=True)
    assert _dns(h) == [] and not _said(r), r.stdout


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


def test_the_wiping_install_removes_its_own_resolver_and_leaves_the_system_dnsmasq_alone(tmp_path):
    h = _server(tmp_path)
    r = _wipe(h, mark=True)
    assert r.returncode == 0, r.stdout + r.stderr
    calls = h.calls()
    assert all(c in calls for c in OWN), calls
    assert _dns(h) == [] and not [c for c in calls if "dnsmasq.service" in c], calls
    assert not (tmp_path / "etc" / "dnsmasq.installed").exists(), "отметку сервера больше никто не читает"


# ── отметка: где её ищут снятие и установщик ─────────────────────────────────

def test_the_mark_paths_agree():
    """Отметку «dnsmasq ставил продукт» ведёт только шлюз; сервер системную службу не ставит и не трогает — ни
    скрипт резолвера, ни снятие, ни установщик её отметки не ищут."""
    resolver = (ROOT / "install" / "awg-resolver-setup.sh").read_text(encoding="utf-8")
    assert "dnsmasq.installed" not in resolver
    etc = re.search(r'^ETC_DIR="([^"]+)"', SCRIPT.read_text(encoding="utf-8"), re.M)
    assert etc
    assert re.search(r'^ETC_DIR="' + re.escape(etc.group(1)) + '"', INSTALLER, re.M)
    gw = (ROOT / "install" / "routing-gw-setup.sh").read_text(encoding="utf-8")
    # обвязка шлюза метку больше не кладёт (свой экземпляр резолвера); снятие ищет прежнюю
    assert "dnsmasq.installed" not in gw and re.search(r'^GW_ETC="/etc/awg-gw"', gw, re.M)
    tail = _func(CLI, "cmd_post_uninstall")
    assert '"$ETC_DIR/dnsmasq.installed"' not in tail and "/etc/awg-gw/dnsmasq.installed" in tail
    assert "dnsmasq.installed" not in _func(INSTALLER, "wipe_previous")
