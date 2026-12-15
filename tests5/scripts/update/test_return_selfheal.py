"""awg-bot.sh: возврат на прежнюю версию, оборванный в любой момент, доводит сам хост — исполнителем
рядом с журналом (install/lib/prevreturn.sh, блок передачи в awg-bot.sh, restore_prev_code в
install/lib/updpost.sh).

До журнала возврата путь возврата кладёт рядом с ним копию работающего скрипта с частями install/lib
(`prev-return.run`); пока журнал лежит, любую команду исполняет эта копия — блок передачи стоит до
чтения частей. Скрипт в каталоге установки при подмене кода не уходит: в `.drop-code` — его копия,
прежний ложится поверх одним переименованием. Каталог исполнителя без журнала убирает конец запуска
службы хоста.

Цена ошибки: возврат, оборванный посреди подмены кода, оставляет хост без скрипта или со скриптом без
его частей — служба хоста не стартует, доводить нечем, поднять хост может только знающий устройство
возврата. Обе версии — настоящий скрипт с частями в своём каталоге, запуск — по пути юнита; обрыв —
`kill -9` подставной функцией.
"""
from __future__ import annotations

import subprocess

import pytest

from tests5.kit.shell import LIB_DIR, core_value, lib_beside, put_core_env, unflat
from tests5.scripts.update.test_return_settle import _cut, _no_wait_start, _same, _settled, _start
from tests5.scripts.update.test_rollback_update_state import RUNNING, _host, _live_new_database
from tests5.scripts.update.test_update_guard import _exe
from tests5.scripts.update.test_update_prev_data import _Cross

pytestmark = pytest.mark.unit

# что restore_prev_code не уносит из каталога установки и не приносит из прежнего кода
_KEEP = {"venv", ".venvs", ".prev-code", ".hold-code", ".prev-data", ".release", ".drop-code"}


def _real(host):
    """Обе версии — настоящий скрипт обвязки с частями install/lib в своём каталоге; запуск — по пути юнита."""
    raw = unflat(host.script.read_text(encoding="utf-8"))
    host.code = {}
    for root, tag in ((host.inst, "new"), (host.inst / ".prev-code", "old")):
        text = f"{raw}# {tag}\n"
        _exe(root / "awg-bot.sh", text)
        lib_beside(root / "awg-bot.sh")
        host.code[tag] = text.encode()
    host.before = host.state(host.inst / ".prev-code", host.env_old)
    host.script = host.inst / "awg-bot.sh"
    return host


def _line(tmp_path):
    return _real(_Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0"))


def _guarded(tmp_path, snap: bool):
    """Сторож вот-вот вернёт прежнюю версию: со снимком данных (переход через линию) или без."""
    host = _real(_Cross(tmp_path)) if snap else _line(tmp_path)
    host.post_update()
    if snap:
        host.live()
    return host


def _killed(host, hook: str, *args: str, **kw) -> None:
    path = host.tmp / "hook.sh"
    was = path.read_text(encoding="utf-8")
    path.write_text(was + hook + "\n", encoding="utf-8")
    r = host.run(*args, **kw)
    path.write_text(was, encoding="utf-8")
    assert r.returncode == -9, r.stdout + r.stderr


def _run_dir(host):
    return host.rootdir / "prev-return.run"


def _journal(host) -> bool:
    return (host.rootdir / "prev-return").exists()


def _engine(host, tag: str = "new") -> None:
    """Исполнитель — скрипт версии `tag` и все части install/lib, байт в байт; каталоги 0700, файлы 0600."""
    run = _run_dir(host)
    assert (run / "awg-bot.sh").read_bytes() == host.code[tag]
    lib = run / "install" / "lib"
    assert {p.name: p.read_bytes() for p in lib.glob("*.sh")} == {p.name: p.read_bytes() for p in LIB_DIR.glob("*.sh")}
    for d in (run, run / "install", lib):
        assert d.stat().st_mode & 0o777 == 0o700, d
    for f in [run / "awg-bot.sh", *lib.glob("*.sh")]:
        assert f.stat().st_mode & 0o777 == 0o600, f


def _no_engine(host) -> None:
    assert not _run_dir(host).exists() and not (host.rootdir / "prev-return.run.part").exists()


# ── С1: исполнитель ложится раньше журнала ───────────────────────────────────

_AFTER_JOURNAL = 'mv() { command mv "$@" || return; if [[ "${3:-}" == "$PREV_RETURN" ]]; then kill -9 $$; fi; }'


def _by_guard(tmp_path):
    return _guarded(tmp_path, snap=True), ("__update_guard",), {}


def _by_rollback(tmp_path):
    return _real(_Cross(tmp_path)).sealed(), ("rollback",), {"typed": "rollback"}


def _by_second_half(tmp_path):
    host = _real(_Cross(tmp_path))
    _cut(host, "ensure_host_autostart", "__post_update", "0", journal=False)
    host.live()
    return host, ("__update_guard", "--start"), {"env": {"AGENT_RC": "3"}}


def _by_set_revert(tmp_path):
    host = _real(_host(tmp_path, run=RUNNING))
    host.post_update(hold=True)
    host.mark(host.new)
    host.guard("--alive")
    _live_new_database(host, {**RUNNING, "state": "rolling_back", "failed_on": 1, "reason": {"why": "gw_no_answer"}})
    return host, ("__update_revert",), {}


@pytest.mark.parametrize("arrange", [_by_guard, _by_rollback, _by_second_half, _by_set_revert],
                         ids=["guard", "rollback", "second-half", "set-revert"])
def test_every_return_path_lays_the_engine_before_the_journal(tmp_path, arrange):
    host, args, kw = arrange(tmp_path)
    _killed(host, _AFTER_JOURNAL, *args, **kw)
    assert _journal(host)
    _engine(host)
    _start(host)
    assert not _journal(host) and host.whose() == "old"
    _no_engine(host)


def test_a_cut_between_the_engine_and_the_journal_touches_nothing(tmp_path):
    host = _guarded(tmp_path, snap=True)
    before = host.state()
    _killed(host, 'mv() { command mv "$@" || return; if [[ "${3:-}" == "$PREV_RETURN_RUN" ]]; then kill -9 $$; fi; }',
            "__update_guard")
    assert _run_dir(host).is_dir() and not _journal(host)
    assert host.state() == before and host.whose() == "new" and host.snap.exists()
    _start(host)
    _no_engine(host)
    assert host.state() == before and host.whose() == "new"


def test_a_return_to_the_end_leaves_neither_journal_nor_engine(tmp_path):
    host = _guarded(tmp_path, snap=True)
    host.guard()
    assert host.whose() == "old" and not _journal(host)
    _no_engine(host)


def test_an_engine_that_did_not_lay_cancels_the_journal_and_the_return_goes_on(tmp_path):
    host = _guarded(tmp_path, snap=False)
    put = host.tmp / "journal-put"
    hook = ('cp() { if [[ "${2:-}" == "$PREV_RETURN_RUN.part/"* ]]; then return 1; fi; command cp "$@"; }\n'
            f'mv() {{ if [[ "${{3:-}}" == "$PREV_RETURN" ]]; then : > "{put}"; fi; command mv "$@"; }}')
    path = host.tmp / "hook.sh"
    path.write_text(path.read_text(encoding="utf-8") + hook + "\n", encoding="utf-8")
    r = host.run("__update_guard")
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"({host.rootdir / 'prev-return'})" in r.stdout + r.stderr, "отказ журнала не назван"
    assert not put.exists(), "журнал лёг без исполнителя"
    _no_engine(host)
    assert host.whose() == "old" and host.state()["code"] == host.before["code"]


# ── С2, С3: скрипт на месте всегда, исполнение — копии рядом с журналом ──────

_OUT_SRC, _OUT_DST = '"$INSTALL_DIR"/*', '"$INSTALL_DIR/.drop-code/"'
_IN_SRC, _IN_DST = '"$INSTALL_DIR/.prev-code"/*', '"$INSTALL_DIR/"'
# точки окна подмены по порядку; до прихода прежнего скрипта по пути юнита лежит нынешний
POINTS = ("others_last", "install_out", "script_copy", "out_step", "script_in", "install_in", "rest_mid", "code_step")
_NEW_THERE = {"others_last", "install_out", "script_copy", "out_step"}


def _counted(cmd: str, src: str, dst: str, nth: int, *, after: bool = True) -> str:
    """`cmd` с источником `src` и целью `dst` (шаблоны bash) на `nth`-м вызове убивает процесс — после
    своего дела или вместо него."""
    act = f'command {cmd} "$@"; kill -9 $$' if after else "kill -9 $$"
    return (f'_cut_k=0\n{cmd}() {{\n'
            f'  if [[ "${{2:-}}" == {src} && "${{3:-}}" == {dst} ]]; then\n'
            f'    _cut_k=$((_cut_k + 1)); if [[ "$_cut_k" -eq {nth} ]]; then {act}; fi\n'
            f'  fi\n  command {cmd} "$@"\n}}')


def _point(host, name: str) -> str:
    out = len([p for p in host.inst.iterdir() if p.name not in _KEEP | {"install", "awg-bot.sh"}])
    rest = len([p for p in (host.inst / ".prev-code").iterdir() if p.name not in _KEEP | {"install", "awg-bot.sh"}])
    assert out >= 1 and rest >= 2, (out, rest)
    return {
        "others_last": _counted("mv", _OUT_SRC, _OUT_DST, out),
        "install_out": _counted("mv", _OUT_SRC, _OUT_DST, out + 1),
        "script_copy": _counted("cp", '"$INSTALL_DIR/awg-bot.sh"', _OUT_DST, 1),
        "out_step": _counted("mv", _IN_SRC, _IN_DST, 1, after=False),
        "script_in": _counted("mv", _IN_SRC, _IN_DST, 1),
        "install_in": _counted("mv", _IN_SRC, _IN_DST, 2),
        "rest_mid": _counted("mv", _IN_SRC, _IN_DST, 2 + (rest + 1) // 2),
        "code_step": _counted("mv", _IN_SRC, _IN_DST, 2 + rest),
    }[name]


def _cut_at(host, name: str) -> None:
    _killed(host, _point(host, name), "__update_guard")
    assert _journal(host)
    script = host.inst / "awg-bot.sh"
    assert script.read_bytes() == host.code["new" if name in _NEW_THERE else "old"], "по пути юнита не тот скрипт"
    steps = (host.rootdir / "prev-return").read_text(encoding="utf-8").splitlines()
    assert ("step out" in steps) == (name not in {"others_last", "install_out", "script_copy"}), steps
    assert "step code" not in steps, steps


@pytest.mark.parametrize("snap", [True, False], ids=["snapshot", "code-only"])
@pytest.mark.parametrize("name", POINTS)
def test_a_cut_anywhere_in_the_code_swap_is_settled_by_the_unit_path_start(tmp_path, name, snap):
    host = _guarded(tmp_path, snap)
    _cut_at(host, name)
    _start(host)
    if snap:
        _same(host)
    assert host.state()["code"] == host.before["code"] and host.whose() == "old"
    _settled(host)
    _no_engine(host)
    _no_wait_start(host)


@pytest.mark.parametrize("name", ["install_in", "rest_mid", "code_step"])
def test_the_parts_on_the_place_are_not_what_settles(tmp_path, name):
    host = _guarded(tmp_path, snap=True)
    _cut_at(host, name)
    for part in (host.inst / "install" / "lib").glob("*.sh"):
        part.write_text("exit 98\n" + part.read_text(encoding="utf-8"), encoding="utf-8")
    _start(host)
    assert not _journal(host) and host.whose() == "old"
    _no_engine(host)


def test_a_server_rollback_in_the_swap_settles_through_the_engine(tmp_path):
    host = _guarded(tmp_path, snap=True)
    _cut_at(host, "install_out")
    r = host.run("rollback", typed="rollback")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not _journal(host) and not host.snap.exists() and host.whose() == "old"


def test_a_gateway_rollback_in_the_swap_refuses_and_the_start_settles(tmp_path):
    host = _guarded(tmp_path, snap=False)
    put_core_env(host.etc, "gateway")
    _cut_at(host, "install_out")
    r = host.run("rollback", typed="rollback")
    assert r.returncode != 0 and core_value("GW_FLEET_ONLY") in r.stderr, r.stdout + r.stderr
    assert _journal(host)
    _engine(host)
    _start(host)
    assert not _journal(host) and host.whose() == "old"
    _no_engine(host)


def test_a_lone_engine_is_never_run(tmp_path):
    host = _line(tmp_path)
    host.post_update()
    lib = _run_dir(host) / "install" / "lib"
    lib.mkdir(parents=True)
    (_run_dir(host) / "awg-bot.sh").write_text("echo DUMMY-POISON; exit 99\n", encoding="utf-8")
    r = host.run("status")
    assert r.returncode != 99 and "DUMMY-POISON" not in r.stdout + r.stderr, r.stdout + r.stderr
    r = _start(host)
    assert "DUMMY-POISON" not in r.stdout + r.stderr
    _no_engine(host)


def test_an_update_in_the_swap_settles_and_the_engine_stays_to_the_end_of_it(tmp_path):
    host = _guarded(tmp_path, snap=True)
    _cut_at(host, "install_out")
    r = host.run("update")
    assert r.returncode != 0, r.stdout + r.stderr          # архива нет — отказ после доводки
    assert not _journal(host) and host.whose() == "old"
    _engine(host)                                            # исполнитель свой каталог не убирает
    _start(host)
    _no_engine(host)


def test_the_engine_run_directly_settles_itself_without_handing_over(tmp_path):
    host = _guarded(tmp_path, snap=True)
    _cut_at(host, "install_out")
    host.script = _run_dir(host) / "awg-bot.sh"
    try:
        r = host.run("__update_guard", "--start")
    except subprocess.TimeoutExpired:
        pytest.fail("исполнитель отдаёт исполнение сам себе")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not _journal(host) and host.whose() == "old"


# ── С4: каталог исполнителя без журнала убирает конец запуска ─────────────────

def _busy_lock(host) -> None:
    _exe(host.bin / "flock", '#!/bin/sh\necho "flock $*" >> "$CALLS"\nexit 1\n')


def test_a_busy_lock_leaves_a_lone_engine_for_the_next_start(tmp_path):
    host = _guarded(tmp_path, snap=True)
    _killed(host, 'mv() { command mv "$@" || return; if [[ "${3:-}" == "$PREV_RETURN_RUN" ]]; then kill -9 $$; fi; }',
            "__update_guard")
    _busy_lock(host)
    _start(host)
    assert _run_dir(host).is_dir() and not _journal(host)


def test_a_busy_lock_leaves_the_journal_and_its_engine(tmp_path):
    host = _guarded(tmp_path, snap=True)
    _cut_at(host, "install_out")
    _busy_lock(host)
    host.calls.write_text("", encoding="utf-8")
    assert host.run("__update_guard", "--start").returncode != 0
    assert "flock -w 30 9" in host.log(), "доводка не ждала замка"
    assert _journal(host)
    _engine(host)


def test_the_start_keeps_the_engine_of_a_journal_laid_meanwhile(tmp_path):
    host = _line(tmp_path)
    host.post_update()
    _run_dir(host).mkdir()
    (_run_dir(host) / "awg-bot.sh").write_text("# DUMMY engine\n", encoding="utf-8")
    path = host.tmp / "hook.sh"
    path.write_text(path.read_text(encoding="utf-8") + 'parts_paused_left() { echo DUMMY > "$PREV_RETURN"; }\n',
                    encoding="utf-8")                   # чужой путь возврата записал журнал, пока шёл запуск
    _start(host)
    assert _journal(host) and (_run_dir(host) / "awg-bot.sh").exists()
