"""dnsmasq при снятии установки (awg-bot.sh `cmd_post_uninstall`, установщик
`wipe_previous`) и отметка «пакет dnsmasq поставил awg-bot» там, где продукт
его ставит (install/awg-resolver-setup.sh).

Правило: поставил продукт (отметка) и чужих настроек в dnsmasq нет — служба
выключается и снимается с автозагрузки; чужие настройки есть — служба не
трогается, строка называет файл; отметки нет (сервер поставлен прежними
версиями) — вопрос человеку, по умолчанию «оставить»; обвязку роли оставили —
dnsmasq ей нужен, не трогается вовсе. Шлюз: отметка была всегда, без неё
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
from tests5.scripts.install import test_resolver_script as _resolver

host = _resolver.host                      # фикстура скрипта резолвера — под своим именем в этом модуле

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


def _server(tmp: Path, *, mark: bool) -> _Host:
    """Сервер с резолвером пользователей; в /etc/dnsmasq.d — только своё, файлы
    дистрибутива без настроек и копия пакета."""
    h = _Host(tmp)
    h.put("/etc/dnsmasq.d/awgbot-resolver.conf", "listen-address=192.0.2.1\n")
    h.put("/etc/dnsmasq.d/awgbot-routing.conf", "nftset=/example.org/4#inet#awg_bot_route#ru4\n")
    h.put("/etc/dnsmasq.d/README", "# files in this directory are read by dnsmasq\n\n")
    h.put("/etc/dnsmasq.d/local.conf.dpkg-dist", "server=203.0.113.53\n")
    h.put("/etc/dnsmasq.conf", "# Configuration file for dnsmasq.\n#port=5353\n")
    if mark:
        (tmp / "etc-awg-bot").mkdir(exist_ok=True)
        (tmp / "etc-awg-bot" / "dnsmasq.installed").write_text("", encoding="utf-8")
    return h


# ── сервер ───────────────────────────────────────────────────────────────────

def test_a_dnsmasq_the_product_installed_is_turned_off_when_nothing_else_configures_it(tmp_path):
    h = _server(tmp_path, mark=True)
    r = _post(h, "server")
    assert r.returncode == 0, r.stdout + r.stderr
    assert _dns(h) == [DISABLE], f"перезапуск с умолчаниями перед выключением оставил бы службу упавшей: {_dns(h)}"
    assert OFF in r.stdout, r.stdout


def test_the_mark_is_read_before_the_settings_dir_is_removed(tmp_path):
    mark = tmp_path / "etc-awg-bot" / "dnsmasq.installed"
    h = _server(tmp_path, mark=True)
    _post(h, "server", wipe_mark=mark)
    assert not mark.exists(), "предусловие: отметку снял вопрос об удалении /etc/awg-bot"
    assert _dns(h) == [DISABLE], _dns(h)


@pytest.mark.parametrize("where", ["/etc/dnsmasq.d/local.conf", "/etc/dnsmasq.conf"], ids=["conf-dir", "main"])
def test_foreign_settings_keep_dnsmasq_running_and_say_so(tmp_path, where):
    h = _server(tmp_path, mark=True)
    h.put(where, "# admin\nserver=/corp.example.org/192.0.2.53\n")
    r = _post(h, "server")
    assert r.returncode == 0, r.stdout + r.stderr
    assert _dns(h) == [RESTART], "чужая служба выключена или не перечитала настройки без наших файлов"
    assert f"LOG dnsmasq оставлен включённым: в нём есть настройки не от awg-bot ({h.root}{where})" in r.stdout, r.stdout


def test_without_a_mark_the_human_is_asked_and_no_keeps_it(tmp_path):
    h = _server(tmp_path, mark=False)
    r = _post(h, "server", stop=False)
    assert r.returncode == 0, r.stdout + r.stderr
    assert ("WARN dnsmasq остаётся включённым с настройками по умолчанию: на загрузке он займёт порт 53 на всех "
            "адресах хоста или упадёт, если порт занят системным резолвером. Ставил ли его awg-bot, неизвестно: "
            "прежние версии этого не записывали") in r.stdout, r.stdout
    assert DISABLE not in _dns(h) and RESTART in _dns(h), _dns(h)
    assert "LOG dnsmasq оставлен включённым. Выключить вручную: systemctl disable --now dnsmasq" in r.stdout


def test_without_a_mark_yes_turns_it_off(tmp_path):
    h = _server(tmp_path, mark=False)
    r = _post(h, "server", stop=True)
    assert DISABLE in _dns(h) and RESTART not in _dns(h), _dns(h)
    assert "OK dnsmasq выключен и снят с автозагрузки" in r.stdout


def test_without_a_mark_a_stopped_disabled_dnsmasq_is_not_asked_about(tmp_path):
    h = _server(tmp_path, mark=False)
    quiet = 'systemctl() { _j "systemctl $*"; case "$1" in is-enabled|is-active) return 1 ;; esac; return 0; }'
    r = _post(h, "server", stop=True, extra=quiet)
    assert "Ставил ли его awg-bot" not in r.stdout and DISABLE not in _dns(h), r.stdout


def test_a_kept_binding_leaves_dnsmasq_alone(tmp_path):
    """Обвязку РФ-доступа оставили — резолвер пользователей на dnsmasq работает дальше."""
    h = _server(tmp_path, mark=True)
    r = _post(h, "server", binding=False)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _dns(h) == [] and not _said(r), r.stdout


def test_without_a_binding_the_mark_alone_turns_it_off(tmp_path):
    """Обвязки уже нет (сняли раньше), а пакет продукта остался включённым."""
    h = _Host(tmp_path)
    (tmp_path / "etc-awg-bot").mkdir()
    (tmp_path / "etc-awg-bot" / "dnsmasq.installed").write_text("", encoding="utf-8")
    r = _post(h, "server")
    assert _dns(h) == [DISABLE] and OFF in r.stdout, r.stdout


def test_without_a_binding_and_a_mark_dnsmasq_is_not_ours_to_touch(tmp_path):
    h = _Host(tmp_path)
    r = _post(h, "server", stop=True)
    assert _dns(h) == [] and not _said(r), r.stdout


DROPIN = "/etc/systemd/system/dnsmasq.service.d"


def test_the_emptied_unit_drop_in_dir_is_removed(tmp_path):
    h = _server(tmp_path, mark=True)
    (h.root / DROPIN.lstrip("/")).mkdir(parents=True)        # своё дополнение уже снято
    r = _post(h, "server")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (h.root / DROPIN.lstrip("/")).exists(), "пустой каталог дополнений остался"
    assert (h.root / "etc" / "systemd" / "system").is_dir(), "снят больше, чем каталог дополнений"


def test_a_drop_in_dir_with_foreign_files_stays(tmp_path):
    h = _server(tmp_path, mark=True)
    foreign = h.put(f"{DROPIN}/override.conf", "[Service]\nNice=5\n")
    r = _post(h, "server")
    assert r.returncode == 0, r.stdout + r.stderr
    assert foreign.read_text(encoding="utf-8") == "[Service]\nNice=5\n"
    assert f"rm -f /etc/dnsmasq.d/awgbot-resolver.conf {DROPIN}/awgbot-resolver.conf" in h.calls(), h.calls()


def test_a_kept_binding_keeps_the_drop_in_dir(tmp_path):
    h = _server(tmp_path, mark=True)
    (h.root / DROPIN.lstrip("/")).mkdir(parents=True)
    _post(h, "server", binding=False)
    assert (h.root / DROPIN.lstrip("/")).is_dir()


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


def test_the_wiping_install_turns_off_its_dnsmasq_and_carries_the_mark_over(tmp_path):
    h = _Host(tmp_path)
    r = _wipe(h, mark=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert DISABLE in _dns(h) and RESTART not in _dns(h), _dns(h)
    assert (tmp_path / "etc" / "dnsmasq.installed").is_file(), "новая установка забыла, что пакет ставил продукт"
    assert not (tmp_path / "etc" / "conf").exists(), "предусловие: каталог настроек снесён"


def test_the_wiping_install_leaves_a_foreign_or_unmarked_dnsmasq_running(tmp_path):
    h = _Host(tmp_path)
    h.put("/etc/dnsmasq.d/local.conf", "server=192.0.2.53\n")
    _wipe(h, mark=True)
    assert _dns(h) == [RESTART], _dns(h)
    (tmp_path / "b").mkdir()
    h2 = _Host(tmp_path / "b")
    _wipe(h2, mark=False)
    assert _dns(h2) == [RESTART] and not (tmp_path / "b" / "etc" / "dnsmasq.installed").exists()


# ── отметка там, где продукт ставит пакет ────────────────────────────────────

def test_the_resolver_marks_the_package_it_installed(host):
    r = host.run("install", "10.8.1.1")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (host.dir / "etc-awg-bot" / "dnsmasq.installed").is_file()


def test_the_resolver_does_not_mark_a_package_that_was_there(host):
    (host.dir / "units").write_text("dnsmasq.service enabled\n", encoding="utf-8")
    assert host.run("install", "10.8.1.1").returncode == 0
    assert host.run("plan", "10.8.1.1").returncode == 0
    assert not (host.dir / "etc-awg-bot").exists(), "чужой dnsmasq получил отметку продукта"


def test_the_mark_paths_agree():
    """Скрипт резолвера пишет туда, где снятие и установщик её ищут."""
    resolver = (ROOT / "install" / "awg-resolver-setup.sh").read_text(encoding="utf-8")
    m = re.search(r'^DNSMASQ_MARK="\$\{DNSMASQ_MARK:-([^}]+)\}"', resolver, re.M)
    etc = re.search(r'^ETC_DIR="([^"]+)"', SCRIPT.read_text(encoding="utf-8"), re.M)
    assert m and etc and m.group(1) == etc.group(1) + "/dnsmasq.installed"
    assert re.search(r'^ETC_DIR="' + re.escape(etc.group(1)) + '"', INSTALLER, re.M)
    gw = (ROOT / "install" / "routing-gw-setup.sh").read_text(encoding="utf-8")
    assert 'DNSMASQ_MARK="$GW_ETC/dnsmasq.installed"' in gw and re.search(r'^GW_ETC="/etc/awg-gw"', gw, re.M)
    tail = _func(CLI, "cmd_post_uninstall")
    assert '"$ETC_DIR/dnsmasq.installed"' in tail and "/etc/awg-gw/dnsmasq.installed" in tail
    assert '"$ETC_DIR/dnsmasq.installed"' in _func(INSTALLER, "wipe_previous")
