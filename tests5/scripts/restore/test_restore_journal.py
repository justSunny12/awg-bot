"""Журнал замены и возврат по нему: сценарий, оборванный KILL (ловушка не исполняется), доводит
`awg-bot restore --settle` из ExecStopPost= юнита; сигнал, который ловушка ловит, доводит она сама тем же путём.

Свойства: обрыв посреди замены — прежнее на месте байт в байт, служба хоста остановлена перед возвратом, части
подняты, маркер отказа `aborted`, журнал и каталог копии убраны, итог — отказ; обрыв после точки невозврата до
маркера итога — маркер, интерфейсы и части доделаны, итог — удача; обрыв между входом и раскладкой — файлы, которые
вход положил, убраны, юнит входа остановлен; без журнала возврат ничего не трогает.
"""
from __future__ import annotations

import shutil

import pytest

from tests5.scripts.restore._stand import AGENT, BOT, CONF_NEW, CONF_OLD, CORE, UNIT, Stand

pytestmark = pytest.mark.unit

_ONCE = '_once() { [[ -e "$T/hit" ]] && return 1; touch "$T/hit"; }'
_REAL = 'eval "$(declare -f {0} | sed \'1s/^{0}/{0}_real/\')"'


@pytest.fixture()
def st(tmp_path):
    return Stand(tmp_path)


def _hit(st: Stand, sig: str, at: str):
    """Сигнал в нужной точке; KILL — ловушки нет: следом — возврат по журналу, как из ExecStopPost=."""
    r = st.run(extra="\n".join([_ONCE, at.replace("SIG", sig)]))
    assert (st.t / "hit").exists(), st.calls
    if sig == "KILL":
        assert r.returncode == -9 and st.journal.exists(), r.stdout + r.stderr
        st.run(call="cmd_restore_settle")
    return r


def _up(st: Stand) -> None:
    for unit in (CORE, AGENT, BOT):
        assert (st.t / "active" / unit).exists(), f"{unit} не поднят: {st.calls}"
    assert not st.journal.exists() and not st.work.exists() and st.leftovers() == [], st.leftovers()


_MID_SWAP = 'mv() { [[ "${@: -1}" == */display.yaml ]] && _once && kill -SIG $$; command mv "$@"; }'


def test_a_kill_mid_swap_is_returned_by_the_journal_byte_for_byte(st):
    before = {p: p.read_bytes() for p in (st.data / "bot.db", st.data / "bot.db-wal", st.data / "bot.db-shm",
                                          st.agent_conf / "network.yaml", st.bot_conf / "display.yaml",
                                          st.awg / "awg0.conf", st.core_state / "iface/awg0.json")}
    _hit(st, "KILL", _MID_SWAP)
    assert {p: p.read_bytes() for p in before} == before
    assert not (st.data / "restore-ui.json").exists()
    failed = st.marker("restore-failed.json")
    assert failed is not None and failed["code"] == "aborted" and st.marker("restore-done.json") is None
    settle = len(st.calls) - st.calls[::-1].index(f"systemctl stop {CORE}") - 1
    back = next(i for i, c in enumerate(st.calls) if "display.yaml.restore-old" in c and c.endswith("/display.yaml"))
    assert settle < back, "возврат шёл, не остановив службу хоста"
    assert (st.core_state / "restore-result").read_text() == f"{UNIT} aborted\n"
    _up(st)


@pytest.mark.parametrize("sig", ["TERM", "KILL"])
def test_an_interruption_on_the_done_marker_completes_the_restore(st, sig):
    at = "\n".join([_REAL.format("agent_mark_put"),
                    'agent_mark_put() { [[ "$1" == *restore-done.json ]] && _once && kill -SIG $$; agent_mark_put_real "$@"; }'])
    _hit(st, sig, at)
    assert (st.data / "bot.db").read_bytes() == b"DUMMY merged db" and (st.awg / "awg0.conf").read_text() == CONF_NEW
    assert st.marker("restore-done.json") is not None and st.marker("restore-failed.json") is None
    assert [c for c in st.calls if c.startswith("awg syncconf awg0")], "интерфейс с новым конфигом не сведён"
    assert (st.core_state / "restore-result").read_text() == f"{UNIT} ok\n"
    _up(st)


def test_a_kill_after_the_marker_settles_the_interfaces_once_more(st):
    _hit(st, "KILL", "\n".join([_REAL.format("iface_units_settle"),
                                'iface_units_settle() { _once && kill -SIG $$; iface_units_settle_real "$@"; }']))
    assert st.marker("restore-done.json") is not None
    assert [c for c in st.calls if c.startswith("awg syncconf awg0")]
    _up(st)


def test_a_kill_between_the_entry_and_the_layout_removes_what_the_entry_laid(st):
    _hit(st, "KILL", 'restore_unpack() { _once && kill -SIG $$; }')
    assert f"systemctl stop awg-bot-restore-entry" in st.calls
    assert (st.data / "bot.db").read_bytes() == b"DUMMY live db" and (st.awg / "awg0.conf").read_text() == CONF_OLD
    assert st.marker("restore-failed.json")["code"] == "aborted"
    _up(st)


def test_without_a_journal_the_settle_touches_nothing(st):
    r = st.run(call="cmd_restore_settle")
    assert r.returncode == 0 and st.calls == [], st.calls
    assert st.work.exists() and st.marker("restore-failed.json") is None


def test_a_leftover_journal_is_settled_before_the_next_restore(st):
    st.run(extra="\n".join([_ONCE, _MID_SWAP.replace("SIG", "KILL")]))
    assert st.journal.exists()
    shutil.rmtree(st.work)                           # каталог копии убрал ExecStopPost= прерванного юнита
    st2 = Stand(st.t)                                # тот же хост: копия приготовлена заново
    r = st2.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert (st.data / "bot.db").read_bytes() == b"DUMMY merged db" and st.marker("restore-done.json") is not None
    _up(st2)
