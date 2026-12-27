"""Слова и коды сценария восстановления и доводка прерванного на старте службы хоста.

Свойства: отказ входа слияния — его журнал в журнале юнита сценария, затем причина словами по коду (те же, что в
чате; `merge` с разошедшимся планом — отдельной фразой), сырого кода в словах нет; служба хоста не запустилась после
замены — прежнее из дублей, код `swap`, части подняты; копии нет в каталоге службы хоста — `copy_lost`; конфиг
интерфейса из копии без живого двойника кладётся, не поднимается, и человеку сказано, как поднять (линк слота —
нет: его поднимает агент); журнал замены, оборванной вместе с хостом, доводится из ExecStartPre= службы хоста
(`__update_guard --start`): прежнее байт в байт, маркер отказа, служба хоста не останавливается и не
запускается изнутри своего старта, части — без ожидания; замок занят — доводка не идёт.
"""
from __future__ import annotations

import json

import pytest

from awgbot.render.restore import restore_why
from tests5.scripts.restore._stand import (AGENT, BOT, CONF_NEW, CONF_OLD, COPY, CORE, Stand, archive,
                                           merge_doc)

pytestmark = pytest.mark.unit

_ONCE = '_once() { [[ -e "$T/hit" ]] && return 1; touch "$T/hit"; }'
_MID_SWAP = 'mv() { [[ "${@: -1}" == */display.yaml ]] && _once && kill -KILL $$; command mv "$@"; }'


@pytest.fixture()
def st(tmp_path):
    return Stand(tmp_path)


def _live(st: Stand) -> dict:
    return {p: p.read_bytes() for p in (st.data / "bot.db", st.data / "bot.db-wal", st.agent_conf / "network.yaml",
                                        st.bot_conf / "display.yaml", st.awg / "awg0.conf",
                                        st.core_state / "iface/awg0.json")}


def _up(st: Stand) -> None:
    for unit in (CORE, AGENT, BOT):
        assert (st.t / "active" / unit).exists(), f"{unit} не поднят: {st.calls}"
    assert not st.journal.exists() and st.leftovers() == [], st.leftovers()


@pytest.mark.parametrize("code, detail", [("merge", "plan changed"), ("merge", "settings agent/network.yaml"), ("decrypt", "DUMMY why")])
def test_the_refusal_of_the_entry_is_told_in_words_after_its_log(st, code, detail):
    st._entry(f'''echo "INFO DUMMY entry log" >&2
echo '{{"code": "{code}", "detail": "{detail}"}}' >&2
exit 1
''')
    r = st.run()
    assert r.returncode == 1, r.stdout + r.stderr
    words = restore_why(code, detail)
    assert words != restore_why("") and f"DIE {words}" in r.stderr, r.stderr
    assert r.stderr.index("INFO DUMMY entry log") < r.stderr.index("DIE "), "журнал входа не перед отказом"
    assert f"({code})" not in r.stderr
    assert st.marker("restore-failed.json")["code"] == code
    if code == "merge":
        assert restore_why(code, detail) != restore_why(code), "разошедшийся план сказан как любой отказ слияния"


def test_the_host_service_not_starting_after_the_swap_returns_the_old_with_its_own_code(st):
    before = _live(st)
    r = st.run(extra="\n".join([_ONCE, f'restore_core_start() {{ _once && return 1; systemctl start {CORE}; }}']))
    assert r.returncode == 1, r.stdout + r.stderr
    assert _live(st) == before
    assert st.marker("restore-failed.json")["code"] == "swap" and st.marker("restore-done.json") is None
    _up(st)


def test_a_copy_gone_from_the_folder_of_the_host_service_is_copy_lost(st):
    (st.work / COPY).unlink()
    r = st.run()
    assert r.returncode == 1
    assert st.marker("restore-failed.json")["code"] == "copy_lost"
    assert not [c for c in st.calls if c.startswith("systemctl stop")], "части остановлены без копии"


def test_a_copy_interface_without_a_live_twin_is_laid_not_raised_and_told(st):
    members = {"awg/awg0.conf": CONF_NEW.encode(), "awg/awg7.conf": CONF_OLD.encode(),
               "awg/awglink2.conf": CONF_OLD.encode()}
    st.entry_ok(members)
    merge = {**merge_doc(), "slots": [{"slot": 2, "case": "restored", "name": "DUMMY", "label": "", "link_if": "awglink2"}]}
    (st.t / "entry.tar").write_bytes(archive({**members, "restore-merge.json": json.dumps(merge).encode()}))
    r = st.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert (st.awg / "awg7.conf").read_text() == CONF_OLD and (st.awg / "awglink2.conf").read_text() == CONF_OLD
    assert not [c for c in st.calls if c.startswith("systemctl") and ("awg7" in c or "awglink2" in c)], st.calls
    told = [line for line in r.stderr.splitlines() if line.startswith("WARN") and "systemctl enable --now" in line]
    assert len(told) == 1 and "awg-quick@awg7" in told[0], told
    _up(st)


def _cut_by_power(st: Stand) -> None:
    r = st.run(extra="\n".join([_ONCE, _MID_SWAP]))
    assert r.returncode == -9 and st.journal.exists(), r.stdout + r.stderr
    for unit in (CORE, AGENT, BOT):                  # хост загрузился заново: не работает ничего
        (st.t / "active" / unit).unlink(missing_ok=True)
    (st.t / "log").unlink()


def test_a_swap_cut_with_the_host_is_settled_at_the_start_of_the_host_service(st):
    before = _live(st)
    _cut_by_power(st)
    r = st.run(call="restore_settle_start")
    assert r.returncode == 0, r.stdout + r.stderr
    assert _live(st) == before
    failed = st.marker("restore-failed.json")
    assert failed is not None and failed["code"] == "aborted" and st.marker("restore-done.json") is None
    assert not [c for c in st.calls if c in (f"systemctl stop {CORE}", f"systemctl start {CORE}")], st.calls
    assert f"systemctl start --no-block {AGENT}" in st.calls and f"systemctl start --no-block {BOT}" in st.calls
    assert not st.journal.exists() and not st.work.exists() and st.leftovers() == [], st.leftovers()


def test_with_the_lock_taken_the_start_of_the_host_service_leaves_the_journal(st):
    _cut_by_power(st)
    r = st.run(lock_busy=True, call="restore_settle_start")
    assert r.returncode == 0 and st.calls == [], st.calls
    assert st.journal.exists() and st.marker("restore-failed.json") is None


def test_without_a_journal_the_start_of_the_host_service_touches_nothing(st):
    r = st.run(call="restore_settle_start")
    assert r.returncode == 0 and st.calls == [], st.calls
