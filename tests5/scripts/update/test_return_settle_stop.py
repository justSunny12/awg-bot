"""awg-bot.sh: доводка прерванного возврата из команды останавливает службы сама, держит сигналы
мимо до запуска частей и не называет доведённым чужой журнал (prev_return_settle,
prev_return_settle_first — install/lib/prevreturn.sh, install/lib/rollback.sh; ловушка второй половины —
install/lib/updpost.sh).

Команда-дверь, заставшая журнал возврата, до доводки останавливает бота, агента и службу хоста (из
запуска службы хоста их останавливает он сам, службу хоста — нет); после доводки запускает части, и до
конца запуска INT, TERM, HUP и PIPE её не обрывают. Журнал не этой установки — убран, ничего не тронуто, и
команда идёт обычным путём.

Цена ошибки: код и данные меняются под работающими агентом и ботом; Ctrl-C в окне запуска частей оставляет
службы стоять; `rollback` над чужим журналом отвечает «доведён», хотя ничего не возвращал. Скрипт настоящий
целиком; обрыв — `kill -9` подставной функцией, сигнал — `kill` самому себе из подставной функции.
"""
from __future__ import annotations

import re

import pytest

from tests5.kit.shell import LIB_DIR
from tests5.scripts.update.test_return_settle import _cut, _start
from tests5.scripts.update.test_update_prev_data import _Cross

pytestmark = pytest.mark.unit

# Вызовы systemctl, пока журнал лежит, — с пометкой «J »; каждое переименование — строкой mv
_TRACE = ('systemctl() { if [[ -f "$PREV_RETURN" ]]; then printf "J " >> "$CALLS"; fi; command systemctl "$@"; }\n'
          'mv() { printf "mv\\n" >> "$CALLS"; command mv "$@"; }')
# INT самому себе сразу за запуском агента, когда журнал уже снят
_INT_AT_AGENT = ('systemctl() { command systemctl "$@" || return; '
                 'if [[ "$*" == "start $AGENT_SERVICE" && ! -f "$PREV_RETURN" ]]; then kill -INT $$; fi; }')


def _hook(host, text: str) -> None:
    with (host.tmp / "hook.sh").open("a", encoding="utf-8") as f:
        f.write(text + "\n")


def _running(host) -> None:
    """Агент и бот работают: подставной systemctl снова отвечает active (их запустил человек)."""
    for f in host.tmp.glob(f"{host.calls.name}.down.*"):
        f.unlink()


def _lines(host) -> list[str]:
    return [ln for ln in host.calls.read_text(encoding="utf-8").splitlines() if ln]


def _journal(host) -> bool:
    return (host.rootdir / "prev-return").exists()


def _rollback_cut(tmp_path):
    """`rollback` убит сразу после записи журнала, до подмены кода."""
    host = _Cross(tmp_path).sealed()
    _cut(host, "restore_prev_code", "rollback", typed="rollback")
    return host


def _guard_cut(tmp_path):
    """Сторож убит сразу после записи журнала, до подмены кода."""
    host = _Cross(tmp_path)
    host.post_update()
    host.live()
    _cut(host, "restore_prev_code", "__update_guard")
    return host


def _stops_first(host) -> None:
    """Бот, агент, служба хоста — стоп при лежащем журнале и раньше первого переименования; агент и бот —
    вверх после снятия журнала."""
    lines = _lines(host)
    first_mv = lines.index("mv")
    at = [lines.index(f"J systemctl stop {u}") for u in ("awg-bot", "awg-agent", "awg-core")]
    assert at == sorted(at) and at[-1] < first_mv, lines
    for u in ("awg-agent", "awg-bot"):
        started = [ln for ln in lines if ln.endswith(f"systemctl start {u}")]
        assert started and not any(ln.startswith("J ") for ln in started), lines


def _said(file: str, after: str) -> str:
    """Неизменное начало строки, которую скрипт говорит сразу за кодом `after` (до первой подстановки)."""
    src = (LIB_DIR / file).read_text(encoding="utf-8")
    m = re.search(re.escape(after) + r'\s*(?:\|\|\s*)?(?:die|warn|ok)\s+"([^"$]+)', src)
    assert m, after
    return m.group(1)


# ── останов в доводке ───────────────────────────────────────────────────────

def test_a_rollback_finding_the_journal_stops_the_running_parts_before_it_settles(tmp_path):
    host = _rollback_cut(tmp_path)
    _running(host)
    _hook(host, _TRACE)
    host.calls.write_text("", encoding="utf-8")
    r = host.run("rollback", typed="rollback")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not _journal(host) and host.whose() == "old" and not host.snap.exists()
    _stops_first(host)


def test_an_update_finding_the_journal_stops_the_parts_settles_and_goes_on_to_its_own_refusal(tmp_path):
    host = _guard_cut(tmp_path)
    _running(host)
    _hook(host, _TRACE)
    host.calls.write_text("", encoding="utf-8")
    r = host.run("update")
    assert r.returncode == 1, r.stdout + r.stderr          # архива нет — обычный отказ после доводки
    assert not _journal(host) and host.whose() == "old"
    _stops_first(host)


def test_the_service_start_settle_does_not_stop_the_service_itself(tmp_path):
    host = _guard_cut(tmp_path)
    _running(host)
    _start(host)
    log = host.log()
    assert not _journal(host) and host.whose() == "old"
    assert "systemctl stop awg-core" not in log, log
    assert "systemctl stop awg-agent" in log, log           # части останавливает сам запуск службы хоста


def test_a_failing_parts_check_under_set_e_does_not_break_the_settle(tmp_path):
    host = _guard_cut(tmp_path)
    _running(host)
    _hook(host, "parts_down() { return 1; }\nparts_owners() { return 1; }")
    host.calls.write_text("", encoding="utf-8")
    r = host.run("update")
    assert r.returncode == 1, r.stdout + r.stderr
    assert not _journal(host) and host.whose() == "old"
    log = host.log()
    assert "systemctl start awg-agent" in log and "systemctl start awg-bot" in log, log


# ── сигналы до запуска частей ───────────────────────────────────────────────

def test_an_interrupt_while_the_parts_start_after_the_settle_does_not_leave_them_down(tmp_path):
    host = _guard_cut(tmp_path)
    _hook(host, _INT_AT_AGENT)
    host.calls.write_text("", encoding="utf-8")
    r = host.run("update")
    assert r.returncode == 1, r.stdout + r.stderr
    log = host.log()
    assert "systemctl start awg-agent" in log and "systemctl start awg-bot" in log, log
    assert not _journal(host)


def test_an_interrupt_after_the_settle_stops_the_update_as_usual(tmp_path):
    host = _guard_cut(tmp_path)
    _hook(host, "jobs_probe() { kill -INT $$; }")
    r = host.run("update")
    assert r.returncode == -2, r.stdout + r.stderr
    assert not _journal(host) and host.whose() == "old"


def test_an_interrupt_while_the_failed_second_half_starts_the_parts_does_not_leave_them_down(tmp_path):
    host = _Cross(tmp_path)
    _hook(host, "ensure_host_autostart() { return 1; }\n" + _INT_AT_AGENT)
    host.calls.write_text("", encoding="utf-8")
    r = host.run("__post_update", "0")
    assert r.returncode not in (0, -2), r.stdout + r.stderr
    log = host.log()
    assert "systemctl start awg-agent" in log and "systemctl start awg-bot" in log, log
    assert not _journal(host) and host.whose() == "old"


# ── чужой журнал ────────────────────────────────────────────────────────────

def _foreign(tmp_path):
    host = _Cross(tmp_path)
    (host.rootdir / "prev-return").write_text("DUMMY not a journal\n", encoding="utf-8")
    host.calls.write_text("", encoding="utf-8")
    return host


@pytest.mark.parametrize("args, gone", [
    ((), '[[ -f "$PREV_DATA/meta" ]] \\\n'),
    (("--forget",), '[[ -d "$PREV_DATA" ]] '),
], ids=["rollback", "forget"])
def test_a_journal_of_another_install_is_not_reported_as_settled(tmp_path, args, gone):
    host = _foreign(tmp_path)
    r = host.run("rollback", *args, typed="rollback")
    out = r.stdout + r.stderr
    assert r.returncode == 1, out
    assert not _journal(host)
    dropped = _said("prevreturn.sh", "prev_return_load && return 0\n    prev_return_gone\n")
    nothing = _said("rollback.sh", gone)
    assert dropped in out and nothing in out and out.index(dropped) < out.index(nothing), out
    assert _said("rollback.sh", "if prev_return_settle_first; then\n") not in out, out
    assert not any(" stop " in f" {ln} " for ln in host.log()), host.log()
