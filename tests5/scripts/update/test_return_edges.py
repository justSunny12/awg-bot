"""awg-bot.sh: края журнала возврата (install/lib/prevreturn.sh) — снимок при живом
журнале, журнал более новой версии, занятый замок, отметка идущей команды, отказ
записи шага и прежний код, вставший не целиком.

Цена ошибки: снимок, убранный при живом журнале, — прежний код над данными новой
версии навсегда; журнал новой версии, выброшенный прежней, — то же; служба хоста,
стартовавшая над смесью версий; обновление без отметки работающего установщика;
подмена кода без строки шага — доводка приняла бы оборванное за чужое.
Скрипт настоящий целиком; обрыв — `kill -9` подставной функцией.
"""
from __future__ import annotations

import json

import pytest

from tests5.scripts.update.test_return_settle import _Net, _cut, _start
from tests5.scripts.update.test_return_no_gaps import _left
from tests5.scripts.update.test_rollback_host_files import _Host, _migrated
from tests5.scripts.update.test_update_prev_data import _Cross

pytestmark = pytest.mark.unit


def _hook(host, text: str) -> None:
    with (host.tmp / "hook.sh").open("a", encoding="utf-8") as f:
        f.write(text + "\n")


def _journal(host):
    return host.rootdir / "prev-return"


def _cut_rollback(host) -> None:
    _cut(host, "venv_rollback", "rollback", typed="rollback")
    assert host.whose() == "old" and host.snap.exists()


# ── снимок при живом журнале не убирает никто ───────────────────────────────

@pytest.mark.parametrize("cmd", ["rollback", "forget"])
def test_a_second_rollback_or_forget_settles_first_and_ends_there(tmp_path, cmd):
    host = _Net(tmp_path)
    host.post_update()                                 # снимок не зафиксирован: прежний код — в .prev-code
    host.live()
    _cut_rollback(host)
    r = host.run("rollback", typed="rollback") if cmd == "rollback" else host.run("rollback", "--forget", typed="forget")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not _journal(host).exists() and not host.snap.exists()
    assert host.state()["db"] == host.before["db"] and host.state()["etc"] == host.before["etc"]


def test_an_expired_snapshot_is_used_by_the_settle_before_it_could_go(tmp_path):
    host = _Cross(tmp_path).sealed()
    _cut_rollback(host)
    host.age(8)
    r = host.run("rollback", typed="rollback")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not _journal(host).exists() and host.state()["db"] == host.before["db"]


def test_the_sweep_leaves_the_snapshot_while_the_journal_lies(tmp_path):
    host = _Cross(tmp_path).sealed()
    _cut_rollback(host)
    host.age(8)
    r = host.run("__prev_data_sweep")
    assert r.stdout.strip() == "busy", r.stdout + r.stderr
    assert host.snap.exists() and _journal(host).exists()


# ── журнал более новой версии ───────────────────────────────────────────────

def test_a_journal_with_an_unknown_header_key_is_still_settled(tmp_path):
    host = _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")
    host.post_update()
    _cut(host, "prev_units_restore", "__update_guard")
    j = _journal(host)
    j.write_text("FUTURE=DUMMY\n" + j.read_text(encoding="utf-8"), encoding="utf-8")
    _start(host)
    assert not j.exists() and host.whose() == "old" and host.state()["unit"] == host.before["unit"]


# ── отметка идущей команды ──────────────────────────────────────────────────

def test_the_settle_inside_update_keeps_the_mark_of_that_update(tmp_path):
    host = _Cross(tmp_path)
    _cut(host, "ensure_host_autostart", "__post_update", "0", journal=False)
    host.live()
    _cut(host, "prev_host_put", "__update_guard", "--start", env={"AGENT_RC": "3"})
    assert "WHO=post" in _journal(host).read_text(encoding="utf-8")
    _hook(host, 'require_installed() { :; }\n'
                'locate_tgz() { if [[ -f "$UPDATE_RUNNING" ]]; then echo running-mark >> "$CALLS"; fi; }')
    host.calls.write_text("", encoding="utf-8")
    host.run("update")
    assert not _journal(host).exists()
    assert "running-mark" in host.log(), "доводка сняла отметку самой идущей команды"


# ── отказ записи шага; прежний код встал не целиком ──────────────────────────

def test_a_step_line_that_does_not_land_stops_the_swap_with_nothing_moved(tmp_path):
    host = _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")
    host.post_update()
    code = host.state()["code"]
    _hook(host, 'prev_return_step() { if [[ "$*" == "step out" ]]; then return 1; fi; '
                '[[ "${PR_ON:-0}" == 1 ]] || return 0; printf "%s\\n" "$*" >> "$PREV_RETURN"; }')
    host.calls.write_text("", encoding="utf-8")
    host.run("__update_guard")
    assert host.whose() == "new" and host.state()["code"] == code, "подмена пошла без строки шага"
    assert not (host.inst / ".drop-code").exists() and (host.inst / ".prev-code" / "awg-bot.sh").exists()
    assert not _journal(host).exists()


def test_a_first_pass_whose_code_does_not_land_ends_its_path_with_a_partial_mark(tmp_path):
    host = _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")
    _hook(host, 'ensure_host_autostart() { die "DUMMY step failed"; }\n'
                'mv() { if [[ "${2:-}" == "$INSTALL_DIR/.prev-code/awgbot" ]]; then return 1; fi; command mv "$@"; }')
    r = host.run("__post_update", "0")
    assert r.returncode != 0, r.stdout + r.stderr
    mark = host.data / "update-aborted"
    assert mark.exists() and json.loads(mark.read_text(encoding="utf-8")) == {"variant": "partial"}
    assert not _journal(host).exists() and not (host.rootdir / "update-post").exists()


# ── rollback: исход первого прохода; снятие установки при живом журнале ─────

def _step_fails(host, step: str) -> None:
    _hook(host, f'prev_return_step() {{ if [[ "$*" == "{step}"* ]]; then return 1; fi; '
                '[[ "${PR_ON:-0}" == 1 ]] || return 0; printf "%s\\n" "$*" >> "$PREV_RETURN"; }')


def test_a_rollback_whose_old_code_did_not_land_says_so_and_fails(tmp_path):
    host = _Cross(tmp_path).sealed()
    _step_fails(host, "step out")
    r = host.run("rollback", typed="rollback")
    assert r.returncode != 0, r.stdout + r.stderr
    assert host.whose() == "new" and host.snap.exists() and not _journal(host).exists()
    assert not [ln for ln in r.stdout.splitlines() if "готово" in ln], r.stdout


def test_a_data_step_line_that_does_not_land_does_not_fail_the_rollback(tmp_path):
    host = _Cross(tmp_path).sealed()
    _step_fails(host, "step data")
    r = host.run("rollback", typed="rollback")
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.state()["db"] == host.before["db"] and not _journal(host).exists() and not host.snap.exists()


def test_uninstall_settles_a_return_cut_between_two_renames_and_leaves_nothing_aside(tmp_path):
    host = _Host(tmp_path).updated()
    _migrated(host)
    # первый каталог целиком, который уходит в сторону, — свой экземпляр резолвера пользователей
    adm = host.d["USERS_DNS_DIR"]
    (tmp_path / "kill-once").write_text("", encoding="utf-8")
    _hook(host, f'mv() {{ if [[ "${{@: -1}}" == *.prev-data-out && -e "{tmp_path}/kill-once" ]]; then '
                f'rm -f "{tmp_path}/kill-once"; command mv "$@"; kill -KILL $$; fi; command mv "$@"; }}')
    host.rollback()
    assert not adm.exists() and (adm.parent / f".{adm.name}.prev-data-out").is_dir(), "обрыв не там, где нужно"
    # снятие установки: «да» — только на первый вопрос; хвост снятия идёт копией скрипта и частей рядом с ним
    _hook(host, 'confirm() { [[ "$1" == "Точно снять awg-bot?" ]]; }; userdel() { :; }; install_gate() { update_lock -n; }')
    (tmp_path / "install" / "lib").mkdir(parents=True, exist_ok=True)
    (tmp_path / "install" / "lib" / "DUMMY.sh").write_text(":\n", encoding="utf-8")
    host.run("uninstall")
    assert not _journal(host).exists() and _left(host) == [], _left(host)
    assert adm.is_dir() and not (adm.parent / f".{adm.name}.prev-data-out").exists()
