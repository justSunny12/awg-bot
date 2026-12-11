"""awg-bot.sh: порт SSH в вернувшемся из снимка `firewall.env` шлюза — по факту (ph_gw_ssh_port в
install/lib/prevgw.sh, зовёт prev_host_put в install/lib/prevetc.sh; порты — sshd_ports_fact в install/lib/prevhost.sh).

Порт на шлюзе задаёт тот, кто ведёт sshd, а не продукт. Сменили его после обновления — файл на момент
снимка несёт прежний: строка порта заменяется тем, что sshd слушает сейчас (несколько — наименьший),
до любого запуска обвязки; совпал, не узнан, нет файла или строки — файл как был.

Цена ошибки: обвязка встаёт по прежнему порту — вход с сервера по линку закрыт, а при фильтре снаружи
настоящий порт открыт всем, до первой сверки прежней версии. Скрипт настоящий целиком; systemctl, ss и
скрипт обвязки прежнего кода — подставные с журналом вызовов.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests5.kit.shell import ROOT, host_path
from tests5.scripts.update.test_rollback_gw_files import _GwFiles
from tests5.scripts.update.test_rollback_host_state import _Net
from tests5.scripts.update.test_update_boot_iface_starting import GW
from tests5.scripts.update.test_update_guard import _exe

pytestmark = pytest.mark.unit


def _fw(port: str) -> str:
    return ("# DUMMY head of the local firewall settings\n"
            'ADMIN_IPS_EXTRA="198.51.100.7"\n'
            f"SSH_PORT={port}\n"
            'SSH_FILTER="1"\n'
            "SSH_ALLOW='203.0.113.0/24 192.0.2.9'\n")


def _host(tmp_path: Path, port: str | None, *, file: bool = True, text: str | None = None,
          mode: int | None = None) -> _GwFiles:
    """Шлюз со снимком, где в firewall.env строка порта `port` (None — строки нет, file=False — файла
    нет); после обновления обвязка прогнана заново (каталог вернётся другим). systemctl в журнал пишет
    строку порта в файле на момент каждого запуска обвязки."""
    host = _GwFiles(tmp_path)
    fw = host.gwetc / "firewall.env"
    if not file:
        fw.unlink()
    elif port is None:
        fw.write_text('ADMIN_IPS_EXTRA="198.51.100.7"\nSSH_FILTER="0"\n', encoding="utf-8")
    else:
        fw.write_text(_fw(port) if text is None else text, encoding="utf-8")
    if mode is not None:
        fw.chmod(mode)
    host.fw_was = fw.read_bytes() if fw.exists() else None  # type: ignore[attr-defined]
    host.updated()
    (host.gwetc / "last-run").write_text("DUMMY newer run\n", encoding="utf-8")
    real = host.bin / "systemctl.real"
    (host.bin / "systemctl").rename(real)
    # SSHD_DOWN=1 — ни служба sshd, ни её сокет не запущены
    _exe(host.bin / "systemctl",
         '#!/bin/sh\ncase "$*" in "is-active --quiet ssh.service"|"is-active --quiet ssh.socket") '
         '[ "${SSHD_DOWN:-0}" = 1 ] && exit 3 ;; esac\n'
         f'case "$*" in *"start {GW}") echo "port at $*: $(grep "^SSH_PORT=" "{fw}" 2>/dev/null | tail -n 1)" '
         f'>> "$CALLS" ;; esac\nexec "{real}" "$@"\n')
    return host


def _snap_fw(host: _GwFiles) -> bytes | None:
    """firewall.env на момент снимка (снимок после возврата уходит)."""
    return host.fw_was  # type: ignore[attr-defined]


def _now_fw(host: _GwFiles) -> bytes | None:
    f = host.gwetc / "firewall.env"
    return f.read_bytes() if f.exists() else None


def _runs(host: _GwFiles) -> list[str]:
    return [ln for ln in host.calls.read_text(encoding="utf-8").splitlines() if ln.startswith("port at ")]


def _said(stderr: str, *ports: int) -> list[str]:
    """Строки, где названы все порты (числами целиком)."""
    return [ln for ln in stderr.splitlines() if all(re.search(rf"(?<!\d){p}(?!\d)", ln) for p in ports)]


def test_a_port_changed_after_the_update_is_written_before_the_plumbing_restarts(tmp_path):
    host = _host(tmp_path, '"22"')
    host.sshd_listens(2222)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    # ровно строка порта — в форме, которую пишет core; прочие строки — как в снимке
    assert host.gwetc.joinpath("firewall.env").read_text(encoding="utf-8") == _fw('"2222"')
    assert _runs(host) == [f'port at restart {GW}: SSH_PORT="2222"'], host.log()
    assert len(_said(r.stderr, 2222, 22)) == 1, r.stderr


def test_a_plumbing_started_by_the_link_config_return_already_sees_the_port_of_the_fact(tmp_path):
    host = _host(tmp_path, '"22"')
    host.rekeyed()
    host.sshd_listens(2222)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert _runs(host) == [f'port at start {GW}: SSH_PORT="2222"'], host.log()


@pytest.mark.parametrize("snapped", ['"2222"', "2222", "'2222'"])
def test_the_same_port_leaves_the_file_byte_for_byte(tmp_path, snapped):
    host = _host(tmp_path, snapped)
    host.sshd_listens(2222)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert _now_fw(host) == _snap_fw(host) == _fw(snapped).encode()
    assert not _said(r.stderr, 2222), r.stderr


def test_several_ports_write_the_smallest_and_name_them_all(tmp_path):
    host = _host(tmp_path, '"2200"')
    host.sshd_listens(2222, 22)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.gwetc.joinpath("firewall.env").read_text(encoding="utf-8") == _fw('"22"')
    assert len(_said(r.stderr, 22, 2222, 2200)) == 1, r.stderr


def test_a_snapshot_port_among_several_leaves_the_file(tmp_path):
    host = _host(tmp_path, '"2222"')
    host.sshd_listens(22, 2222)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert _now_fw(host) == _snap_fw(host) and not _said(r.stderr, 2222), r.stderr


def test_an_unknown_port_leaves_the_file_and_is_told(tmp_path):
    host = _host(tmp_path, '"2200"')
    r = host.rollback(env={"SS_RC": "1"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert _now_fw(host) == _snap_fw(host) == _fw('"2200"').encode()
    assert _runs(host) == [f'port at restart {GW}: SSH_PORT="2200"'], host.log()
    assert len(_said(r.stderr, 2200)) == 1, r.stderr


@pytest.mark.parametrize("snapped", ["x22", '""'])
def test_a_port_out_of_shape_is_taken_as_the_plumbing_takes_it(tmp_path, snapped):
    """Скрипт обвязки берёт не-число как 22: sshd на 22 — совпало, на 2222 — строка заменена."""
    host = _host(tmp_path, snapped)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert _now_fw(host) == _snap_fw(host)
    host = _host(tmp_path / "other", snapped)
    host.sshd_listens(2222)
    r = host.rollback()
    assert host.gwetc.joinpath("firewall.env").read_text(encoding="utf-8") == _fw('"2222"')


def test_no_file_is_not_created(tmp_path):
    host = _host(tmp_path, None, file=False)
    host.sshd_listens(2222)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert _now_fw(host) is None
    assert not _said(r.stderr, 2222), r.stderr


def test_a_file_without_the_port_line_is_left_as_is(tmp_path):
    host = _host(tmp_path, None)
    host.sshd_listens(2222)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert _now_fw(host) == _snap_fw(host) is not None
    assert not _said(r.stderr, 2222), r.stderr


def test_a_plumbing_dir_that_did_not_come_back_different_is_not_touched(tmp_path):
    """Каталог тот же, что в снимке: файл — нынешний, его ведёт нынешняя версия."""
    host = _GwFiles(tmp_path)
    (host.gwetc / "firewall.env").write_text(_fw('"22"'), encoding="utf-8")
    host.updated()
    host.sshd_listens(2222)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert (host.gwetc / "firewall.env").read_text(encoding="utf-8") == _fw('"22"')
    assert not _said(r.stderr, 2222), r.stderr


def test_the_server_path_is_unchanged(tmp_path):
    """На сервере файла шлюза нет в перечне: лежащий по тому же пути не трогается."""
    gwetc = Path(host_path(tmp_path, "GW_ETC_DIR"))
    host = _Net(tmp_path)
    gwetc.mkdir(parents=True, exist_ok=True)
    (gwetc / "firewall.env").write_text(_fw('"22"'), encoding="utf-8")
    host.updated()
    host.sshd_listens(2222)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert (gwetc / "firewall.env").read_text(encoding="utf-8") == _fw('"22"')


# ── «адреса потеряны» — по списку адресов, не по порту ──────────────────────

def _addresses_lost_said(stderr: str) -> bool:
    """Сказано ли о потерянном списке адресов (строку берём из скрипта, не цитируем)."""
    src = (ROOT / "install/lib/prevetc.sh").read_text(encoding="utf-8")
    m = re.search(r'PH_GW_FW" == "1".*?warn "([^"]+?) — ', src, re.S)
    assert m, "строки о списке адресов в prev_host_apply нет"
    return m.group(1) in stderr


@pytest.mark.parametrize("port, allow, said", [
    ('"2222"', "'203.0.113.0/24 192.0.2.9'", False),
    ('"2222"', "'203.0.113.0/24'", True),
    ('"22"', "'203.0.113.0/24'", True),
], ids=["only-the-port", "addresses-and-port", "only-addresses"])
def test_only_a_changed_port_does_not_tell_of_lost_addresses(tmp_path, port, allow, said):
    host = _host(tmp_path, '"22"')
    (host.gwetc / "firewall.env").write_text(
        _fw(port).replace("SSH_ALLOW='203.0.113.0/24 192.0.2.9'", f"SSH_ALLOW={allow}"), encoding="utf-8")
    host.sshd_listens(int(port.strip('"')))
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.gwetc.joinpath("firewall.env").read_text(encoding="utf-8") == _fw(port)
    assert _addresses_lost_said(r.stderr) is said, r.stderr


# ── доводка ──────────────────────────────────────────────────────────────────

def _src_line(kind: str, start: str) -> str:
    """Начало строки для человека из скрипта (не цитируем): `kind "start…` до первого «$» или конца."""
    src = (ROOT / "install/lib/prevgw.sh").read_text(encoding="utf-8")
    m = re.search(rf'{kind} "({re.escape(start)}[^"$]*)', src)
    assert m, start
    return m.group(1)


def test_a_changed_name_resolve_alone_does_not_tell_of_lost_addresses(tmp_path):
    host = _host(tmp_path, '"22"', text=_fw('"22"') + 'SSH_ALLOW_RESOLVED="192.0.2.10"\n')
    (host.gwetc / "firewall.env").write_text(_fw('"22"') + 'SSH_ALLOW_RESOLVED="192.0.2.11"\n', encoding="utf-8")
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert _now_fw(host) == _snap_fw(host)
    assert not _addresses_lost_said(r.stderr), r.stderr


@pytest.mark.parametrize("down", [True, False], ids=["sshd-not-running", "sshd-running-port-unknown"])
def test_sshd_not_running_is_a_journal_line_and_an_unknown_port_a_warning(tmp_path, down):
    host = _host(tmp_path, '"2200"')
    r = host.rollback(env={"SS_RC": "1", "SSHD_DOWN": "1" if down else "0"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert _now_fw(host) == _snap_fw(host)
    assert (_src_line("log", "sshd не запущен") in r.stdout) is down, r.stdout
    assert len(_said(r.stderr, 2200)) == (0 if down else 1), r.stderr


@pytest.mark.parametrize("ports", [(2222,), (2222, 2200)], ids=["one-port", "several-ports"])
def test_a_failed_write_leaves_the_file_and_names_the_ports(tmp_path, ports):
    import shutil
    host = _host(tmp_path, '"22"')
    host.sshd_listens(*ports)
    real = shutil.which("cp")
    _exe(host.bin / "cp", f'#!/bin/sh\ncase "$*" in *.firewall.env.port-fact*) exit 1 ;; esac\nexec "{real}" "$@"\n')
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert _now_fw(host) == _snap_fw(host) and not (host.gwetc / ".firewall.env.port-fact").exists()
    said = _said(r.stderr, 22, *ports)
    assert len(said) == 1, r.stderr
    # один порт — без «наименьшего» перечня: строка называет его один раз
    assert said[0].count(str(min(ports))) == (1 if len(ports) == 1 else 2), said


def test_the_written_file_keeps_its_mode_and_every_port_line(tmp_path):
    text = _fw('"22"') + 'SSH_PORT="2200"\n'
    host = _host(tmp_path, '"22"', text=text, mode=0o600)
    host.sshd_listens(2222)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    fw = host.gwetc / "firewall.env"
    assert fw.read_text(encoding="utf-8") == _fw('"2222"') + 'SSH_PORT="2222"\n'
    assert fw.stat().st_mode & 0o777 == 0o600


_CUT_PORT = 'ph_gw_ssh_port() { kill -9 $$; }\n'


def test_a_cut_before_the_port_is_written_writes_it_in_the_settle_and_restarts_with_it(tmp_path):
    """Возврат убит сразу после замены каталога обвязки, до сверки порта; следующая команда доводит."""
    host = _host(tmp_path, '"22"')
    host.sshd_listens(2222)
    hook = host.tmp / "hook.sh"
    was = hook.read_text(encoding="utf-8")
    hook.write_text(was + _CUT_PORT, encoding="utf-8")
    r = host.rollback()
    assert r.returncode == -9, r.stdout + r.stderr
    assert (host.gwetc / "firewall.env").read_text(encoding="utf-8") == _fw('"22"')
    hook.write_text(was, encoding="utf-8")
    host.calls.write_text("", encoding="utf-8")
    r = host.settle()
    assert r.returncode == 0 and not (host.rootdir / "prev-return").exists(), r.stdout + r.stderr
    assert (host.gwetc / "firewall.env").read_text(encoding="utf-8") == _fw('"2222"')
    # доводит запуск службы хоста: прогон обвязки — в очередь, не дожидаясь
    assert _runs(host) == [f'port at --no-block restart {GW}: SSH_PORT="2222"'], host.log()
