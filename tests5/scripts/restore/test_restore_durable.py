"""Восстановление, переживающее обрыв питания: сброс на диск, данные довершения у журнала, возврат на загрузке.

Свойства: журнал и подготовленные `.restore-new` сброшены на диск до первого переименования (конфиг, который
root кладёт рядом, — сразу, как лёг), строка каждого шага — до переименований её цели, точка невозврата —
после всех переименований и до уборки дублей; итог слияния и состояние интерфейсов до замены лежат у журнала,
и доводка после точки невозврата при пустом `/tmp` пишет маркер итога и сводит интерфейсы; возврат на загрузке
сводит интерфейсы к вернувшимся конфигам, возврат из остановки юнита — нет (интерфейсы на новых ещё не
поднимались); итог доводки из ExecStopPost= пишется, только если журнал разобран ею самой; вход, убитый
сигналом (`systemd-run --wait` отдаёт 255), — отказ `aborted` с причиной «сигнал».
"""
from __future__ import annotations

import shutil

import pytest

from tests5.scripts.restore._stand import AGENT, BOT, CONF_NEW, CONF_OLD, UNIT, Stand

pytestmark = pytest.mark.unit

_ONCE = '_once() { [[ -e "$T/hit" ]] && return 1; touch "$T/hit"; }'
_REAL = 'eval "$(declare -f {0} | sed \'1s/^{0}/{0}_real/\')"'
_MID_SWAP = 'mv() { [[ "${@: -1}" == */display.yaml ]] && _once && kill -KILL $$; command mv "$@"; }'
_ON_DONE = "\n".join([_REAL.format("agent_mark_put"),
                      'agent_mark_put() { [[ "$1" == *restore-done.json ]] && _once && kill -KILL $$; '
                      'agent_mark_put_real "$@"; }'])


@pytest.fixture()
def st(tmp_path):
    return Stand(tmp_path)


def _killed(st: Stand, at: str) -> None:
    r = st.run(extra="\n".join([_ONCE, at]))
    assert r.returncode == -9 and st.journal.exists(), r.stdout + r.stderr


def _syncs(st: Stand) -> list[tuple[int, str]]:
    return [(i, c) for i, c in enumerate(st.calls) if c.startswith("sync[")]


def test_the_journal_and_the_prepared_files_reach_the_disk_before_each_rename(st):
    assert st.run().returncode == 0
    syncs = _syncs(st)
    journal = f"sync[-- {st.journal}] step "
    swap = next(i for i, c in syncs if c.startswith("sync[] swap "))
    staged = next(i for i, c in syncs if c.startswith(f"sync[-- {st.awg}/awg0.conf.restore-new]"))
    moves = [i for i, c in enumerate(st.calls) if c.startswith("runuser ") and " mv -f -- " in c]
    assert staged < swap < min(moves), st.calls
    steps = [int(c[len(journal):]) for _, c in syncs if c.startswith(journal)]
    assert len(steps) >= 5 and steps == list(range(len(steps))), steps
    for m in moves:
        last = [c for i, c in syncs if i < m][-1]
        assert last.startswith(journal), f"переименование {st.calls[m]} — без сброшенной строки шага: {last}"
    tail = [c for i, c in syncs if i > max(moves)]
    assert tail[:2] == [f"sync[] step {steps[-1]}", "sync[] done"], tail
    done = next(i for i, c in syncs if c == "sync[] done")
    drops = [i for i, c in enumerate(st.calls) if " rm -f -- " in c and c.endswith(".restore-old")]
    assert drops and min(drops) > done, st.calls


@pytest.mark.parametrize("call", ["cmd_restore_settle", "restore_settle_start"])
def test_completion_after_the_point_of_no_return_does_not_need_tmp(st, call):
    _killed(st, _ON_DONE)
    assert (st.keep / "restore-merge.json").exists() and (st.keep / "now/meta").exists()
    assert (st.keep.stat().st_mode & 0o777) == 0o700
    shutil.rmtree(st.tmp)                            # обрыв питания: /tmp пуст
    st.tmp.mkdir()
    st.run(call=call)
    done = st.marker("restore-done.json")
    assert done is not None and done["created_at"] == "2026-11-01T12:00:00+00:00", done
    assert st.marker("restore-failed.json") is None
    assert [c for c in st.calls if c.startswith("awg syncconf awg0")], "интерфейс с новым конфигом не сведён"
    assert (st.awg / "awg0.conf").read_text() == CONF_NEW
    assert not st.journal.exists() and not st.keep.exists() and st.leftovers() == []


def test_a_rollback_at_boot_settles_the_interfaces_on_the_returned_configs(st):
    _killed(st, _MID_SWAP)
    assert (st.awg / "awg0.conf").read_text() == CONF_NEW, "конфиг интерфейса не успел смениться до обрыва"
    shutil.rmtree(st.work)
    st.run(call="restore_settle_start")
    assert (st.awg / "awg0.conf").read_text() == CONF_OLD
    assert [c for c in st.calls if c.startswith("awg syncconf awg0")], "интерфейс остался на конфиге из копии"
    assert st.marker("restore-failed.json")["code"] == "aborted"
    for unit in (AGENT, BOT):
        assert (st.t / "active" / unit).exists(), st.calls
    assert not st.journal.exists() and not st.keep.exists() and st.leftovers() == []


def test_a_rollback_after_a_stopped_unit_leaves_the_interfaces_alone(st):
    _killed(st, _MID_SWAP)
    st.run(call="cmd_restore_settle")
    assert (st.awg / "awg0.conf").read_text() == CONF_OLD
    assert not [c for c in st.calls if c.startswith("awg ")], st.calls
    assert not st.keep.exists()


@pytest.mark.parametrize("extra", [
    'update_lock() { rm -f "$RESTORE_SWAP"; }',               # сценарий довёл и убрал журнал, пока ждали замка
    'restore_journal_load() { return 1; }',                    # журнал не разобран
], ids=["gone-under-the-lock", "not-loaded"])
def test_the_settle_result_is_written_only_for_a_journal_it_settled(st, extra):
    st.journal.write_text(f"work {st.work}\nawg {st.awg}\n")
    result = st.core_state / "restore-result"
    result.write_text(f"{UNIT} merge\n")
    st.run(extra=extra, call="cmd_restore_settle")
    assert result.read_text() == f"{UNIT} merge\n"


def test_an_entry_killed_by_a_signal_is_aborted_with_the_signal_as_the_reason(st):
    st.entry_refuses("decrypt", rc=255)
    assert st.run().returncode == 1
    failed = st.marker("restore-failed.json")
    assert failed is not None and failed["code"] == "aborted" and failed["detail"] == "signal", failed
    assert (st.data / "bot.db").read_bytes() == b"DUMMY live db" and not st.keep.exists()
