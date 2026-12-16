"""Снос прошлой установки вместе с данными (`wipe_previous` установщика) гасит и удаляет в каталоге AWG только
конфиги продукта. Перечень и каталог отдаёт команда сносимой установки (`awg-bot.sh __awg_own`: каталог из
настроек, конфиги — правилом возврата на прежнюю версию); чужой конфиг рядом остаётся вместе со своим юнитом и
называется строкой, каталог удаляется, только если опустел. Каталог в настройках не по форме или команда не
ответила — каталог AWG не трогается вовсе.

Цена ошибки: туннель администратора с ключом в том же каталоге — переустановка с удалением данных гасит его
интерфейс и стирает конфиг, у администратора пропадает доступ, о котором продукт не знал.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import core_funcs, core_globals, etc_globals, flat, put_core_env, sh_func
from tests5.scripts._parts import CLI, INSTALLER, _func, _Host, _rooted

pytestmark = pytest.mark.unit

KEY = "DUMMY"
OWN = ("awg0", "awglink1")
PSK = "wireguard_psk.key"           # общий ключ сервера: его кладёт awg-server-init.sh в тот же каталог


def _awg(h: _Host) -> Path:
    d = h.root / "etc" / "amnezia" / "amneziawg"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _conf(d: Path, name: str) -> Path:
    p = d / f"{name}.conf"
    p.write_text(f"[Interface]\nPrivateKey = {KEY}\n", encoding="utf-8")
    return p


def _bot(d: Path | None, names: tuple[str, ...] = OWN, rc: int = 0, ipv: int = 1) -> str:
    """Подставная команда установки: на __awg_own — каталог и перечень либо код отказа; на __iface_prev_out —
    отметка в журнале и код `ipv` (по умолчанию 1 — как у установки без команды)."""
    head = (f'[ "$1" = __iface_prev_out ] && {{ _j() {{ echo "$*" >> "$CALLS"; }}; _j "awg-bot $1"; '
            f'echo "IPV-OUT rc={ipv}"; exit {ipv}; }}\n')
    if rc:
        return head + f"exit {rc}\n"
    lines = "".join(f"echo {n}\n" for n in names)
    return head + f'[ "$1" = __awg_own ] || exit 1\necho "{d}"\n{lines}exit 0\n'


def _run(h: _Host, bot: str | None) -> subprocess.CompletedProcess:
    inst = h.tmp / "inst"
    (inst / "install").mkdir(parents=True, exist_ok=True)
    if bot is not None:
        p = inst / "awg-bot.sh"
        p.write_text("#!/bin/sh\n" + bot, encoding="utf-8")
        p.chmod(0o755)
    put_core_env(h.tmp / "etc", "main")
    # rm удаляет по-настоящему, но только под каталогом теста: пустоту каталога AWG судит настоящий rmdir
    real_rm = (f'rm() {{ _j "rm $*"; local a; for a in "$@"; do case "$a" in -*) ;; '
               f'"{h.tmp}"/*) command rm -rf "$a" ;; esac; done; }}')
    # скрипт обвязки — с именем линка в журнале: откат линка зовётся с LINK_IF
    link_sh = 'sh() { _j "sh LINK_IF=${LINK_IF-} $*"; }'
    prog = "\n".join(["set -uo pipefail", h.stubs(), real_rm, link_sh,
                      f'INSTALL_DIR="{inst}"; ETC_DIR="{h.tmp / "etc"}"; DATA_DIR="{h.tmp / "data"}"',
                      f'SELF_LINK="{h.tmp / "link"}"',
                      _func(INSTALLER, "installed_role"), _func(INSTALLER, "awg_dir_ok"),
                      _rooted(_func(INSTALLER, "wipe_previous")), "wipe_previous"])
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                          env={"PATH": "/usr/bin:/bin", "CALLS": str(h.log)})


def _left_line(out: str) -> list[str]:
    return [ln for ln in out.splitlines() if "оставлены:" in ln]


def test_the_own_interfaces_go_and_the_foreign_config_stays_with_its_unit_and_is_named(tmp_path):
    h = _Host(tmp_path)
    d = _awg(h)
    for n in OWN:
        _conf(d, n)
    (d / "awg0.conf.prev").write_text("DUMMY\n", encoding="utf-8")
    foreign = _conf(d, "admin0")
    before = foreign.read_bytes()
    r = _run(h, _bot(d))
    assert r.returncode == 0, r.stdout + r.stderr
    calls = h.calls()
    for n in OWN:
        assert f"systemctl disable --now awg-quick@{n}" in calls and f"awg-quick down {n}" in calls, calls
        assert not (d / f"{n}.conf").exists()
    assert not (d / "awg0.conf.prev").exists(), "хвост конфига продукта остался"
    assert not [c for c in calls if "admin0" in c], calls
    assert foreign.read_bytes() == before
    assert not [c for c in calls if c.startswith("rm -rf") and "amneziawg" in c], calls
    line = _left_line(r.stdout)
    assert len(line) == 1 and "admin0" in line[0] and KEY not in line[0], r.stdout


def test_the_directory_goes_when_only_own_configs_were_in_it(tmp_path):
    h = _Host(tmp_path)
    d = _awg(h)
    for n in OWN:
        _conf(d, n)
    (d / PSK).write_text("DUMMY\n", encoding="utf-8")
    r = _run(h, _bot(d))
    assert r.returncode == 0, r.stdout + r.stderr
    assert not d.exists(), "опустевший каталог AWG остался"
    assert _left_line(r.stdout) == [], r.stdout


def test_the_directory_with_a_foreign_file_stays(tmp_path):
    h = _Host(tmp_path)
    d = _awg(h)
    _conf(d, "awg0")
    (d / "notes.txt").write_text("DUMMY\n", encoding="utf-8")
    r = _run(h, _bot(d, ("awg0",)))
    assert r.returncode == 0, r.stdout + r.stderr
    assert d.is_dir() and (d / "notes.txt").exists()


@pytest.mark.parametrize("bot", [_bot(None, rc=65), _bot(None, rc=1), None],
                         ids=["dir-not-by-form", "command-refused", "no-command"])
def test_without_the_list_the_awg_directory_is_left_alone(tmp_path, bot):
    h = _Host(tmp_path)
    d = _awg(h)
    for n in (*OWN, "admin0"):
        _conf(d, n)
    r = _run(h, bot)
    assert r.returncode == 0, r.stdout + r.stderr
    calls = h.calls()
    assert not [c for c in calls if "awg-quick" in c or "amneziawg" in c], calls
    assert sorted(p.name for p in d.iterdir()) == ["admin0.conf", "awg0.conf", "awglink1.conf"]
    assert any("awg-quick@<имя>" in ln for ln in r.stdout.splitlines()), r.stdout
    # снос остального идёт как шёл
    assert "nft delete table inet awg_bot_guard" in calls, calls


def test_the_directory_from_the_command_must_be_by_form(tmp_path):
    h = _Host(tmp_path)
    d = _awg(h)
    _conf(d, "awg0")
    r = _run(h, '[ "$1" = __awg_own ] || exit 1\necho "relative/dir"\necho awg0\n')
    assert r.returncode == 0, r.stdout + r.stderr
    assert not [c for c in h.calls() if "awg-quick" in c], h.calls()
    assert (d / "awg0.conf").exists()


LINK_SCRIPT = "/usr/local/sbin/routing-link-setup.sh"


def test_the_links_are_rolled_back_in_the_directory_the_installation_names(tmp_path):
    h = _Host(tmp_path)
    d = h.root / "srv" / "awgconf"                  # не путь по умолчанию
    d.mkdir(parents=True)
    _conf(d, "awg0"); _conf(d, "awglink1")
    _conf(_awg(h), "awglink7")                       # в каталоге по умолчанию — не её линк
    h.put(LINK_SCRIPT, "exit 0\n", exe=True)
    r = _run(h, _bot(d))
    assert r.returncode == 0, r.stdout + r.stderr
    links = [c for c in h.calls() if c.startswith("sh LINK_IF=awglink")]
    assert links == [f"sh LINK_IF=awglink1 {LINK_SCRIPT} --rollback"], h.calls()
    assert (_awg(h) / "awglink7.conf").exists()


def test_without_the_directory_no_link_is_rolled_back(tmp_path):
    h = _Host(tmp_path)
    _conf(_awg(h), "awglink1")
    h.put(LINK_SCRIPT, "exit 0\n", exe=True)
    r = _run(h, _bot(None, rc=1))
    assert r.returncode == 0, r.stdout + r.stderr
    assert not [c for c in h.calls() if LINK_SCRIPT in c and "--rollback" in c], h.calls()


# ── команда установки: каталог и перечень ─────────────────────────────────────

def _own(tmp: Path, awg_dir: str | None) -> subprocess.CompletedProcess:
    src = flat()
    etc = tmp / "etc"
    keys = {"AWG_CORE_AWG_DIR": awg_dir} if awg_dir is not None else {}
    put_core_env(etc, "server", **keys)
    prog = "\n".join(["set -uo pipefail", core_globals(tmp), etc_globals(tmp, etc=etc),
                      f'UNIT_PATH="{tmp}/systemd/awg-bot.service"', 'IFACE_FIXED_UNITS="awg-link-gw.service"',
                      core_funcs(src),
                      *(sh_func(src, n) for n in ("prev_data_dir_ok", "prev_data_awg_dir", "iface_conf_names",
                                                  "prev_own_is", "prev_own_list", "cmd_awg_own")),
                      "cmd_awg_own"])
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                          env={"PATH": "/usr/bin:/bin"})


def test_the_command_names_the_directory_from_the_settings_and_the_own_configs_only(tmp_path):
    d = tmp_path / "awgconf"
    d.mkdir()
    for n in ("awg0", "awglink1", "admin0"):
        _conf(d, n)
    models = tmp_path / "var" / "lib" / "awg-core" / "iface"
    models.mkdir(parents=True)
    (models / "awg0.json").write_text("{}", encoding="utf-8")
    r = _own(tmp_path, str(d))
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.splitlines() == [str(d), "awg0", "awglink1"]


def test_the_command_refuses_a_directory_not_by_form(tmp_path):
    r = _own(tmp_path, "/etc")
    assert r.returncode == 65 and r.stdout == "", r.stdout + r.stderr


def test_the_shared_server_key_goes_with_the_own_configs_and_the_foreign_config_stays(tmp_path):
    """Ключ — файл продукта: остался бы — следующая чистая установка взяла бы прежний секрет."""
    h = _Host(tmp_path)
    d = _awg(h)
    _conf(d, "awg0")
    (d / PSK).write_text("DUMMY\n", encoding="utf-8")
    foreign = _conf(d, "admin0")
    r = _run(h, _bot(d, ("awg0",)))
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (d / PSK).exists() and sorted(p.name for p in d.iterdir()) == ["admin0.conf"]
    assert foreign.read_text(encoding="utf-8") == f"[Interface]\nPrivateKey = {KEY}\n"


def test_without_the_directory_the_shared_server_key_stays(tmp_path):
    h = _Host(tmp_path)
    d = _awg(h)
    _conf(d, "awg0")
    (d / PSK).write_text("DUMMY\n", encoding="utf-8")
    r = _run(h, _bot(None, rc=65))
    assert r.returncode == 0, r.stdout + r.stderr
    assert (d / PSK).exists() and (d / "awg0.conf").exists()


# ── каталог из ответа: то же правило формы, что у возврата ───────────────────

DIRS = ("/etc", "/etc/x", "/root", "/root/awg", "/usr/lib/awg", "/lib/awg", "/boot/awg", "/dev/shm",
        "/etc/amnezia/amneziawg", "/etc/wireguard", "/etc/wireguard/x", "/srv/awg", "/opt/awg", "relative",
        "/srv/../etc", "/srv/a b")


def _ok(src: str, func: str, path: str) -> int:
    prog = "\n".join([sh_func(src, func), f'{func} "$1"'])
    return subprocess.run(["bash", "-c", prog, "x", path], capture_output=True, timeout=30,
                          env={"PATH": "/usr/bin:/bin"}).returncode


@pytest.mark.parametrize("path", DIRS)
def test_the_installer_judges_the_directory_as_the_return_does(path):
    assert _ok(INSTALLER, "awg_dir_ok", path) == _ok(flat(), "prev_data_dir_ok", path)


@pytest.mark.parametrize("path", ["/etc", "/root", "/usr/lib/awg"])
def test_a_system_directory_in_the_answer_is_not_touched(tmp_path, path):
    h = _Host(tmp_path)
    r = _run(h, f'[ "$1" = __awg_own ] || exit 1\necho "{path}"\necho awg0\n')
    assert r.returncode == 0, r.stdout + r.stderr
    touched = [c for c in h.calls()
               if "awg-quick" in c or any(f"{path}/{f}" in c for f in ("awg0.conf", PSK, ".strip", "awglink"))]
    assert not touched, h.calls()
    assert any("awg-quick@<имя>" in ln for ln in r.stdout.splitlines()), r.stdout


# ── прежние конфиги интерфейсов: выносит команда установки ───────────────────

IPV = "/var/lib/awg-core/iface-prev"


def test_the_previous_configs_are_moved_out_by_the_installation_before_its_state_goes(tmp_path):
    h = _Host(tmp_path)
    h.put(f"{IPV}/awg0.conf", "DUMMY\n")
    r = _run(h, _bot(_awg(h), ipv=0))
    assert r.returncode == 0, r.stdout + r.stderr
    calls = h.calls()
    assert calls.index("awg-bot __iface_prev_out") < calls.index("rm -rf /var/lib/awg-core"), calls
    assert "IPV-OUT rc=0" in r.stdout, r.stdout


@pytest.mark.parametrize("ipv", [3, 1], ids=["not-all-moved", "no-verb"])
def test_previous_configs_not_moved_out_stay_and_the_rest_of_the_state_goes(tmp_path, ipv):
    h = _Host(tmp_path)
    h.put(f"{IPV}/awg0.conf", "DUMMY\n")
    h.put(f"{IPV}/awg0.json", "{}")                 # запись приёма: новой установке — ложный «принят»
    h.put("/var/lib/awg-core/lists/drop.txt", "DUMMY\n")
    r = _run(h, _bot(_awg(h), ipv=ipv))
    assert not (h.root / IPV.lstrip("/") / "awg0.json").exists()
    # вывод сборки без глагола (справка) посреди сноса не печатается, свой отказ — печатается
    assert ("IPV-OUT" in r.stdout) == (ipv == 3), r.stdout
    assert r.returncode == 0, r.stdout + r.stderr
    calls = h.calls()
    assert "rm -rf /var/lib/awg-core" not in calls and not [c for c in calls if "rm -rf" in c and "iface-prev" in c]
    assert (h.root / IPV.lstrip("/") / "awg0.conf").exists() and "rm -rf /var/lib/awg-core/lists" in calls, calls
    assert len([ln for ln in r.stdout.splitlines() if "iface-prev" in ln]) == 1, r.stdout


def test_without_previous_configs_a_silent_command_changes_nothing(tmp_path):
    h = _Host(tmp_path)
    h.put("/var/lib/awg-core/lists/drop.txt", "DUMMY\n")
    r = _run(h, _bot(_awg(h), ipv=1))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "rm -rf /var/lib/awg-core" in h.calls() and "iface-prev" not in r.stdout, r.stdout


# ── скрытые глаголы скрипта ─────────────────────────────────────────────────

@pytest.mark.parametrize("verb, func", [("__awg_own", "cmd_awg_own"), ("__iface_prev_out", "cmd_iface_prev_out")])
def test_the_installer_verbs_are_verbs_of_the_script(verb, func):
    assert re.search(rf"^\s*{verb}\)\s+{func}\s*;;", CLI, re.M)


# ── интерфейс сервера из настроек — свой и без модели ────────────────────────

def _own_settings(tmp: Path, role: str, iface: str, wrap: str = "") -> subprocess.CompletedProcess:
    d = tmp / "awgconf"
    d.mkdir()
    for n in ("awg0", "admin0"):
        _conf(d, n)
    src = flat()
    etc = tmp / "etc"
    put_core_env(etc, role, AWG_CORE_AWG_DIR=str(d))
    (etc / "agent").mkdir()
    (etc / "agent" / "network.yaml").write_text(f'awg:\n  interface: "{iface}"\n', encoding="utf-8")
    prog = "\n".join(["set -uo pipefail", core_globals(tmp), etc_globals(tmp, etc=etc),
                      f'UNIT_PATH="{tmp}/systemd/awg-bot.service"', 'IFACE_FIXED_UNITS="awg-link-gw.service"',
                      'part_read() { [[ -f "$1" ]] && cat -- "$1"; }', core_funcs(src),
                      *(sh_func(src, n) for n in ("prev_data_dir_ok", "prev_data_awg_dir", "iface_conf_names",
                                                  "prev_own_is", "prev_own_list", "install_role", "yaml_get_in",
                                                  "cmd_awg_own")),
                      wrap, "cmd_awg_own"])
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                          env={"PATH": "/usr/bin:/bin"})


def test_the_server_interface_from_the_settings_is_own_without_a_model(tmp_path):
    r = _own_settings(tmp_path, "server", "awg0")
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.splitlines()[1:] == ["awg0"]


@pytest.mark.parametrize("role, iface", [("gateway", "awg0"), ("server", "awg9")])
def test_the_settings_interface_counts_only_on_a_server_and_only_by_its_name(tmp_path, role, iface):
    r = _own_settings(tmp_path, role, iface)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.splitlines()[1:] == []


def test_the_settings_are_read_once_for_the_whole_list(tmp_path):
    """Перечень своих конфигов читает интерфейс сервера из настроек один раз, а не на каждое имя в каталоге."""
    reads = tmp_path / "reads"
    wrap = ('eval "$(declare -f yaml_get_in | sed \'1s/^yaml_get_in/_yaml_get_in_orig/\')"\n'
            f'yaml_get_in() {{ printf "x\\n" >> "{reads}"; _yaml_get_in_orig "$@"; }}')
    r = _own_settings(tmp_path, "server", "awg0", wrap=wrap)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.splitlines()[1:] == ["awg0"]
    assert reads.read_text().count("x") == 1, reads.read_text()


def test_a_previous_config_only_under_its_temporary_name_stays_too(tmp_path):
    """Перенос принятого файла на своё имя не дошёл: файл администратора лежит под временным именем — снос его не
    стирает, временная запись приёма уходит вместе с записями."""
    h = _Host(tmp_path)
    h.put(f"{IPV}/awg0.conf.next", "DUMMY\n")
    h.put(f"{IPV}/awg0.json.next", "{}")
    h.put("/var/lib/awg-core/lists/drop.txt", "DUMMY\n")
    r = _run(h, _bot(_awg(h), ipv=3))
    assert r.returncode == 0, r.stdout + r.stderr
    calls = h.calls()
    assert "rm -rf /var/lib/awg-core" not in calls, calls
    assert (h.root / IPV.lstrip("/") / "awg0.conf.next").exists()
    assert not (h.root / IPV.lstrip("/") / "awg0.json.next").exists()
