"""Сценарий восстановления под сигналом остановки (`systemctl stop` юнита, обрыв сеанса) на каждой фазе.

Свойства: сигнал до точки невозврата — живое на месте (то, что уже заменено, вернулось из `.restore-old`),
маркер отказа `aborted`, служба хоста, агент и бот подняты, каталог копии убран, итог для терминала —
отказ; сигнал после точки невозврата — восстановление состоялось: маркер итога, части подняты, итог — удача.
Сигнал шлёт себе сам сценарий из подставной программы нужной фазы — ровно один раз за прогон.
"""
from __future__ import annotations

import pytest

from tests5.scripts.restore._stand import AGENT, BOT, CONF_NEW, CONF_OLD, CORE, UNIT, Stand

pytestmark = pytest.mark.unit

# сигнал — первому вызову; повтор (ловушка зовёт те же программы при откате) идёт как обычно
_HIT = 'hit() { [[ -e "$T/hit" ]] && return 0; touch "$T/hit"; kill -"$SIG" $$; }'

# фаза → подмена программы, на которой сценарий получает сигнал
_BEFORE = {
    "замок установки": "update_lock() { hit; }",
    "раскладка рядом": "iface_conf_changed() { hit; }",
    "остановка службы хоста": 'core_stop() { hit; systemctl stop "$CORE_SERVICE"; }',
    "середина замены": ('mv() { [[ "${@: -1}" == */display.yaml ]] && hit; command mv "$@"; }'),
    "запрет закрытым": 'cli_tool() { J "cli_tool $*"; hit; }',
    "запись журнала": 'restore_swap() { hit; }',
}


@pytest.fixture()
def st(tmp_path):
    return Stand(tmp_path)


def _run(st: Stand, sig: str, at: str):
    return st.run(extra="\n".join([f'SIG="{sig}"', _HIT, at]))


@pytest.mark.parametrize("sig", ["TERM", "HUP"])
@pytest.mark.parametrize("phase", list(_BEFORE))
def test_a_signal_before_the_point_of_no_return_leaves_the_live_and_raises_the_parts(st, phase, sig):
    r = _run(st, sig, _BEFORE[phase])
    assert (st.t / "hit").exists(), f"сигнал не дошёл до фазы «{phase}»: {st.calls}"
    assert r.returncode != 0
    assert (st.data / "bot.db").read_bytes() == b"DUMMY live db"
    assert (st.data / "bot.db-wal").read_bytes() == b"DUMMY live wal"
    assert (st.data / "bot.db-shm").read_bytes() == b"DUMMY live shm"
    assert (st.agent_conf / "network.yaml").read_text() == "DUMMY: live\n"
    assert (st.bot_conf / "display.yaml").read_text() == "DUMMY: live\n"
    assert (st.awg / "awg0.conf").read_text() == CONF_OLD
    assert (st.core_state / "iface/awg0.json").exists(), "модель интерфейса снята, а замены не было"
    assert st.leftovers() == [], st.leftovers()
    failed = st.marker("restore-failed.json")
    assert failed is not None and failed["code"] == "aborted", failed
    assert st.marker("restore-done.json") is None
    for unit in (CORE, AGENT, BOT):
        assert (st.t / "active" / unit).exists(), f"{unit} не поднят: {st.calls}"
    assert not st.work.exists(), "каталог копии службы хоста остался"
    assert (st.core_state / "restore-result").read_text() == f"{UNIT} aborted\n"


@pytest.mark.parametrize("sig", ["TERM", "HUP"])
def test_a_signal_after_the_point_of_no_return_keeps_the_restore_and_reports_it(st, sig):
    _run(st, sig, 'awg() { J "awg $*"; hit; }')
    assert (st.t / "hit").exists(), st.calls
    assert (st.data / "bot.db").read_bytes() == b"DUMMY merged db"
    assert (st.awg / "awg0.conf").read_text() == CONF_NEW
    assert st.marker("restore-done.json") is not None and st.marker("restore-failed.json") is None
    for unit in (CORE, AGENT, BOT):
        assert (st.t / "active" / unit).exists(), f"{unit} не поднят: {st.calls}"
    assert st.leftovers() == [] and not st.work.exists()
    assert (st.core_state / "restore-result").read_text() == f"{UNIT} ok\n"
