"""Восстановление и юнит бота; вход слияния, убитый TERM.

Свойства: выключенный юнит бота (адаптер Telegram выключен) после любого исхода — удачи, отказа входа, сигнала
до точки невозврата, доводки по журналу после KILL и на загрузке — остаётся не запущенным, включённый —
запущен; вход слияния идёт юнитом oneshot, и вход, убитый TERM, — отказ `aborted` с причиной «сигнал», а не
«слияние не оставило базы».

Цена ошибки: бот без токена после восстановления крутится по кругу Restart=; сигнал входа выдан за ошибку
слияния, и человек ищет порчу копии.
"""
from __future__ import annotations

import re

import pytest

from tests5.scripts.restore._stand import BOT, Stand

pytestmark = pytest.mark.unit

_ONCE = '_once() { [[ -e "$T/hit" ]] && return 1; touch "$T/hit"; }'
_MID_SWAP = 'mv() { [[ "${@: -1}" == */display.yaml ]] && _once && kill -KILL $$; command mv "$@"; }'
_TERM_ON_CORE = 'core_stop() { _once && kill -TERM $$; systemctl stop "$CORE_SERVICE"; }'
_BOT_START = re.compile(rf"^systemctl start (--no-block )?{BOT}$")


@pytest.fixture()
def st(tmp_path):
    return Stand(tmp_path)


def _bot(st: Stand, on: bool) -> None:
    if not on:
        (st.t / "disabled").mkdir(exist_ok=True)
        (st.t / "disabled" / BOT).touch()
        (st.t / "active" / BOT).unlink()


def _success(st: Stand) -> None:
    assert st.run().returncode == 0
    assert st.marker("restore-done.json") is not None


def _refused(st: Stand) -> None:
    st.entry_refuses("prepare")
    assert st.run().returncode == 1
    assert st.marker("restore-failed.json")["code"] == "prepare"


def _signal(st: Stand) -> None:
    st.run(extra="\n".join([_ONCE, _TERM_ON_CORE]))
    assert (st.t / "hit").exists() and st.marker("restore-failed.json")["code"] == "aborted"


def _settled(call: str):
    def go(st: Stand) -> None:
        r = st.run(extra="\n".join([_ONCE, _MID_SWAP]))
        assert r.returncode == -9 and st.journal.exists(), r.stdout + r.stderr
        st.run(call=call)
        assert not st.journal.exists()
    return go


OUTCOMES = {"success": _success, "refused": _refused, "signal": _signal,
            "settle": _settled("cmd_restore_settle"), "boot": _settled("restore_settle_start")}


@pytest.mark.parametrize("on", [False, True], ids=["disabled", "enabled"])
@pytest.mark.parametrize("outcome", list(OUTCOMES))
def test_the_bot_unit_is_started_only_when_it_is_enabled(st, outcome, on):
    _bot(st, on)
    OUTCOMES[outcome](st)
    started = [c for c in st.calls if _BOT_START.match(c)]
    assert bool(started) is on, st.calls
    assert (st.t / "active" / BOT).exists() is on


def test_an_entry_killed_by_term_is_aborted_by_the_signal_not_a_merge_without_a_base(st):
    # systemd: у простой службы смерть от TERM — чистый выход (systemd-run --wait отдаёт 0), у oneshot — 255
    model = "\n".join([
        'eval "$(declare -f systemd-run | sed \'1s/^systemd-run/sd_real/\')"',
        'systemd-run() { local rc=0 a; sd_real "$@" || rc=$?; [[ $rc -eq 143 ]] || return $rc; '
        'for a in "$@"; do [[ "$a" == --service-type=oneshot ]] && return 255; done; return 0; }',
    ])
    st._entry('kill -TERM $$\nexit 0\n')
    assert st.run(extra=model).returncode == 1
    failed = st.marker("restore-failed.json")
    assert failed is not None and failed["code"] == "aborted" and failed["detail"] == "signal", failed
    assert (st.data / "bot.db").read_bytes() == b"DUMMY live db" and st.leftovers() == []
