"""`awg-bot restore`: сторож пары — последняя черта со своим кодом, и отметка работающего
установщика снимается при любом исходе.

- Сторож резерва (tools/rsvbusy) перед остановкой службы отказывает через `restore_die`:
  причина — в маркер отказа для бота (код `reserve_busy`) и человеку у терминала,
  служба не останавливается; свободная пара восстановлению не мешает.
- Замок установки пишет pid процесса в `update-running`; восстановление снимает эту
  отметку по завершении — и удачном, и отказе до или после остановки, — но только свою
  (по pid): чужую отметку (замок держит другой установщик) не трогает.

Цена ошибки: голый `die` сторожа давал в маркер «операция прервана (код 1)» — человек в
чате не узнавал, что мешает пара; оставленный pid после перезагрузки или оборота счётчика
доставался живому процессу, и обновление с восстановлением отказывали «уже идёт
обновление» до конца жизни чужого процесса.
"""
from __future__ import annotations

import json
import subprocess

import pytest

from awgbot.agent.backups import _restore
from tests.botscript import flat
from tests.unit.test_cli_script import _extract_func
from tests.unit.test_restore_safety import OLD, Host, prelude, run

pytestmark = pytest.mark.unit

GUARD = ("reserve_busy_guard",)


@pytest.fixture(scope="module")
def script() -> str:
    return flat()


def _rsvbusy(rc: int) -> tuple[str, ...]:
    """Подставной сторож резерва: занят (3) — вид причины при --kind и сама причина."""
    if rc != 3:
        return (f"    tools.rsvbusy) return {rc} ;;",)
    return ('    tools.rsvbusy) [[ "${2:-}" == "--kind" ]] && echo guest; echo "DUMMY-why"; return 3 ;;',)


def _marker(h: Host) -> dict:
    return json.loads((h.data / _restore.RESTORE_FAILED).read_text(encoding="utf-8"))


def test_a_busy_pair_refuses_with_its_code_and_the_service_keeps_running(script, tmp_path):
    h = Host(tmp_path)
    r = run(script, h, "--yes", str(h.src), funcs=GUARD, extra=_rsvbusy(3))
    assert r.returncode != 0
    marker = _marker(h)
    assert marker["code"] == "reserve_busy", marker
    assert "DUMMY-why" in marker["failed"] and marker["failed"] in r.stderr, (marker, r.stderr)
    calls = h.calls()
    assert "systemctl stop awg-bot" not in calls and "systemctl restart awg-bot" in calls, calls
    assert not any(c.startswith("py tools.restore_merge --copy") for c in calls)
    assert h.live() == OLD and h.leftovers() == []


def test_a_busy_pair_tells_the_terminal_why(script, tmp_path):
    h = Host(tmp_path)
    r = run(script, h, str(h.src), funcs=GUARD, extra=_rsvbusy(3))
    assert r.returncode != 0 and "DUMMY-why" in r.stderr, r.stderr
    assert not (h.data / _restore.RESTORE_FAILED).exists()
    assert "systemctl stop awg-bot" not in h.calls()


@pytest.mark.parametrize("rc", [0, 1], ids=["free", "tool-failed"])
def test_a_free_pair_or_an_unknown_answer_lets_the_restore_go(script, tmp_path, rc):
    h = Host(tmp_path)
    r = run(script, h, "--yes", str(h.src), funcs=GUARD, extra=_rsvbusy(rc))
    assert r.returncode == 0, r.stderr
    calls = h.calls()
    guard = next(i for i, c in enumerate(calls) if c.startswith("py tools.rsvbusy"))
    assert guard < calls.index("systemctl stop awg-bot")


# ── отметка работающего установщика ──────────────────────────────────────────

@pytest.mark.parametrize("kw", [{}, {"merge_fails": True}, {"mv_fail_at": 3}, {"blocks_fail": True}],
                         ids=["done", "merge", "swap", "blocks"])
def test_the_restore_takes_its_install_mark_away_whatever_the_outcome(script, tmp_path, kw):
    h = Host(tmp_path)
    run(script, h, "--yes", str(h.src), **kw)
    assert not (h.data / "update-running").exists(), "pid завершённого восстановления остался отметкой установки"


def test_a_refusal_before_the_stop_takes_the_mark_away_too(script, tmp_path):
    h = Host(tmp_path)
    run(script, h, "--yes", str(h.src), funcs=GUARD, extra=_rsvbusy(3))
    assert not (h.data / "update-running").exists()


def test_the_mark_is_gone_before_the_service_is_brought_back_after_a_refusal(script, tmp_path):
    """Отказ после остановки: служба поднимается уже без отметки — новый процесс бота не
    видит идущей установки, которой нет."""
    h = Host(tmp_path)
    seen = tmp_path / "seen"
    spy = (f'systemctl() {{ case "$1" in is-active) [[ "$SVC_UP" -eq 1 ]]; return ;; start|restart) SVC_UP=1; '
           f'[[ -e "$DATA_DIR/update-running" ]] && echo "$1" >> "{seen}" ;; stop) SVC_UP=0 ;; esac; '
           f'echo "systemctl $*" >> "{h.log}"; }}')
    prog = "\n".join(prelude(script, h, merge_fails=True) + [spy, 'cmd_restore "$@"'])
    from tests.conftest import tmp_env
    r = subprocess.run(["bash", "-c", prog, "x", "--yes", str(h.src)], capture_output=True, text=True, timeout=30,
                       env=tmp_env(h.tmp))
    assert r.returncode != 0 and "systemctl start awg-bot" in h.calls(), r.stderr
    assert not seen.exists(), seen.read_text(encoding="utf-8")


def _exit_with(script: str, h: Host, mark: str) -> subprocess.CompletedProcess:
    funcs = "\n".join(_extract_func(script, f) for f in ("json_str", "restore_die", "restore_fail_marker",
                                                         "restore_mark_clear", "restore_exit"))
    stubs = "\n".join(f"{n}() {{ :; }}" for n in ("restore_unstage", "restore_code_back", "restore_kernel_back",
                                                  "restore_prune_mark", "systemctl"))
    prog = (f'DATA_DIR="{h.data}"; RESTORE_YES=0; RESTORE_FAIL=""; RESTORE_PHASE=stopped\n'
            'RESTORE_TMP=""; RESTORE_PENDING=""; RESTORE_PLAN_FILE=""\n'
            'die() { exit 1; }\n'
            f'{funcs}\n{stubs}\n'
            f'echo {mark} > "$DATA_DIR/update-running"\n'
            'trap restore_exit EXIT\nexit 1\n')
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=10)


def test_its_own_mark_goes_and_a_foreign_one_stays(script, tmp_path):
    h = Host(tmp_path / "own")
    _exit_with(script, h, "$$")
    assert not (h.data / "update-running").exists()
    h2 = Host(tmp_path / "foreign")
    _exit_with(script, h2, "$(( $$ + 1 ))")
    assert (h2.data / "update-running").exists(), "снята отметка установщика, который ещё работает"
