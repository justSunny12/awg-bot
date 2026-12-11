"""awg-bot.sh: слова о пути назад — по роли.

У шлюза своей команды возврата нет: строки, которые он печатает о пути назад, называют
сервер AWG, а не `awg-bot rollback`; понижение поверх шлюза отказывает с путём «снять
установку и поставить набором с сервера». Сервер перед словом `rollback` и при `--forget`
говорит, что будет со шлюзами.

Цена ошибки: на шлюзе — совет набрать команду, которая отказывает, в самый плохой день.
"""
from __future__ import annotations

import subprocess

import pytest

from tests5.kit.shell import flat, sh_func, tmp_env
from tests5.scripts.update.test_rollback_host_state import _Net
from tests5.scripts.update.test_update_floor import FUNCS, _release

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("gateway", [True, False], ids=["gateway", "server"])
def test_the_words_of_the_way_back_follow_the_role(gateway):
    prog = "\n".join([f"is_gateway_role() {{ return {0 if gateway else 1}; }}", sh_func(flat(), "prev_back_words"),
                      'prev_back_words "DUMMY — awg-bot rollback"'])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=10, env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stderr
    if gateway:
        assert "awg-bot rollback" not in r.stdout and "сервер" in r.stdout, r.stdout
    else:
        assert r.stdout == "DUMMY — awg-bot rollback"


def _update(tmp_path, gateway: bool) -> subprocess.CompletedProcess:
    inst = tmp_path / "opt"; (inst / "awgbot" / "core").mkdir(parents=True)
    (inst / "awgbot" / "core" / "compat.py").write_text('COMPAT_FLOOR = "3.4.0"\n', encoding="utf-8")
    tgz = tmp_path / "awg-bot.tgz"
    _release(tgz, "3.3.1")
    script = flat()
    prog = "\n".join([
        f'INSTALL_DIR="{inst}"; DATA_DIR="{tmp_path}/data"; SERVICE=awg-bot; AGENT_SERVICE=awg-agent; AWG_UPDATE_KEEP=1',
        f'SELF_DIR="{tmp_path}"; PREV_DATA="{tmp_path}/none"',
        'log() { echo "LOG $*"; }; die() { echo "DIE $*" >&2; exit 1; }; warn() { echo "WARN $*" >&2; }',
        "require_root() { :; }; require_installed() { :; }; ensure_python() { :; }; chown() { :; }",
        "update_lock() { :; }; update_mark_clear() { :; }; jobs_probe() { :; }; systemctl() { :; }",
        f"is_gateway_role() {{ return {0 if gateway else 1}; }}",
        *(sh_func(script, f) for f in FUNCS),
        f'cmd_update "{tgz}"',
    ])
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30, env=tmp_env(tmp_path))


def test_a_downgrade_over_a_gateway_names_the_reinstall_and_not_the_rollback(tmp_path):
    r = _update(tmp_path, gateway=True)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "awg-bot rollback" not in r.stderr and "uninstall" in r.stderr, r.stderr


def test_a_downgrade_over_a_server_still_names_the_rollback(tmp_path):
    r = _update(tmp_path, gateway=False)
    assert r.returncode == 1 and "awg-bot rollback" in r.stderr and "uninstall" not in r.stderr, r.stderr


def test_the_server_says_the_gateways_follow_before_the_word_rollback(tmp_path):
    host = _Net(tmp_path).updated()
    host.live()
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    out = r.stdout + r.stderr
    assert "шлюзы" in out, out


def test_the_server_says_the_gateways_drop_their_snapshots_at_forget(tmp_path):
    host = _Net(tmp_path).updated()
    r = host.run("rollback", "--forget", typed="forget")
    assert r.returncode == 0 and not host.snap.exists(), r.stdout + r.stderr
    assert "шлюзы" in r.stdout + r.stderr, r.stdout + r.stderr


def _no_gateways(host) -> None:
    for f in host.root.glob("gw-awglink*"):
        f.unlink()


def test_a_server_without_gateways_says_nothing_of_them_before_the_word_rollback(tmp_path):
    host = _Net(tmp_path).updated()
    host.live()
    _no_gateways(host)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "шлюз" not in r.stdout + r.stderr, r.stdout + r.stderr


def test_a_server_without_gateways_says_nothing_of_them_at_forget(tmp_path):
    host = _Net(tmp_path).updated()
    _no_gateways(host)
    r = host.run("rollback", "--forget", typed="forget")
    assert r.returncode == 0 and not host.snap.exists(), r.stdout + r.stderr
    assert "шлюз" not in r.stdout + r.stderr, r.stdout + r.stderr
