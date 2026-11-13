"""Сторож занятости терминала (`tools/rsvbusy.py`) при паре: пока агент после старта или потери связи
не получил состояние второй стороны (`rsv_peer_state.st_stale`), своя база может не знать, что
пользователи уже у второго сервера (разрез сети — резерв забрал их, пока связи не было). Сторож ждёт
это состояние не дольше 20 с, перечитывая базу агента раз в секунду; получил — решает по своей базе
и по нему (вторая сторона несёт моих пользователей — занят, как в отъезде); не получил — строкой в
stderr и дальше по своей базе. `--no-wait` не ждёт; без пары ждать нечего.

Часы ожидания — подменённые: «сон» сторожа двигает модельное время и может играть агента (записать
пришедший `st`).

Цена ошибки: `awg-bot rollback` или обновление проходят на сервере, чьих пользователей только что
забрал резерв, — откат возвращает базу, где они «дома», поверх живого переезда.
"""
from __future__ import annotations

import time

import pytest

from awgbot.common import config
from tests.integration import _reserve_common as rc

pytestmark = pytest.mark.integration


class _Clock:
    """Модельные часы сторожа: `sleep` двигает время; `on_sleep(n)` — что агент делает к n-му сну."""

    def __init__(self, on_sleep=None):
        self.t = 1000.0
        self.slept = 0
        self.on_sleep = on_sleep

    def now(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.slept += 1
        self.t += float(s)
        if self.on_sleep is not None:
            self.on_sleep(self.slept)


@pytest.fixture()
def paired(services, tmp_path, monkeypatch):
    """Сервер в паре с «Beta», дома; агент после потери связи `st` второй стороны ещё не получил."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    rc.pair_row(services)
    services.rsv_update("rsv_out", state="home", since="2026-11-13T10:00:00+03:00", at_ts=time.time() - 60)
    services.rsv_put("rsv_peer_state", {"name": "Beta", "version": "5.0.0", "inn": "idle", "st_stale": True,
                                        "at": "2026-11-13T09:00:00+03:00", "at_ts": time.time() - 3600})
    return services


def _run(monkeypatch, capsys, clock: _Clock, *args: str) -> tuple[int, str, str]:
    from tools import rsvbusy
    monkeypatch.setattr(rsvbusy, "_sleep", clock.sleep, raising=False)
    monkeypatch.setattr(rsvbusy, "_now", clock.now, raising=False)
    code = rsvbusy.main(["откат", "--kind", *args])
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def _st_arrives(svc, inn: str):
    """Агент принял `st` второй стороны к третьему сну сторожа."""
    def act(n: int) -> None:
        if n == 3:
            svc.rsv_update("rsv_peer_state", st_stale=False, inn=inn, at=svc.rsv_get("rsv_out").get("since"),
                           at_ts=time.time())
    return act


def test_the_guard_waits_for_the_peer_state_and_sees_the_users_taken_meanwhile(paired, monkeypatch, capsys):
    from tools import rsvbusy
    clock = _Clock(_st_arrives(paired, "serving"))
    code, out, err = _run(monkeypatch, capsys, clock)
    assert (code, out) == (3, "away\n" + rsvbusy.AWAY_WORDS["away"].format(name="Beta") + "\n"), (code, out, err)
    assert clock.slept == 3 and err == "", (clock.slept, err)


def test_a_peer_state_without_my_users_leaves_the_server_free(paired, monkeypatch, capsys):
    clock = _Clock(_st_arrives(paired, "idle"))
    assert _run(monkeypatch, capsys, clock) == (0, "", "")
    assert clock.slept == 3


def test_no_peer_state_in_20_s_goes_on_by_own_data_with_a_line(paired, monkeypatch, capsys):
    from tools import rsvbusy
    clock = _Clock()
    code, out, err = _run(monkeypatch, capsys, clock)
    assert (code, out) == (0, ""), (code, out)
    assert err == rsvbusy.PEER_WAIT_WORDS.format(s=20) + "\n", err
    assert clock.slept == 20 and clock.t - 1000.0 <= 21, (clock.slept, clock.t)


def test_no_peer_state_in_20_s_still_refuses_by_own_data(paired, monkeypatch, capsys):
    from tools import rsvbusy
    paired.rsv_update("rsv_out", state="away")
    code, out, err = _run(monkeypatch, capsys, _Clock())
    assert (code, out) == (3, "away\n" + rsvbusy.AWAY_WORDS["away"].format(name="Beta") + "\n"), (code, out)
    assert err == rsvbusy.PEER_WAIT_WORDS.format(s=20) + "\n", err


def test_no_wait_does_not_wait(paired, monkeypatch, capsys):
    clock = _Clock()
    assert _run(monkeypatch, capsys, clock, "--no-wait") == (0, "", "")
    assert clock.slept == 0


def test_a_received_peer_state_needs_no_wait(paired, monkeypatch, capsys):
    paired.rsv_update("rsv_peer_state", st_stale=False)
    clock = _Clock()
    assert _run(monkeypatch, capsys, clock) == (0, "", "")
    assert clock.slept == 0


def test_without_a_pair_there_is_nothing_to_wait_for(paired, monkeypatch, capsys):
    """Пары нет (сервер без пары; шлюз — пары у него не бывает), а запись прошлой пары говорит «не
    получено» — ждать некого."""
    paired.db.reserve_peer_delete()
    clock = _Clock()
    assert _run(monkeypatch, capsys, clock) == (0, "", "")
    assert clock.slept == 0


def test_serving_said_before_my_home_is_not_my_users(paired, monkeypatch, capsys):
    """Слово `serving` второй стороны старше моего перехода домой — это прошлый эпизод, не отъезд."""
    paired.rsv_update("rsv_peer_state", st_stale=False, inn="serving", at_ts=time.time() - 3600)
    assert _run(monkeypatch, capsys, _Clock()) == (0, "", "")


def test_waiting_for_a_merge_is_not_my_users_at_the_peer(paired, monkeypatch, capsys):
    """После «вернуть без резерва» ждётся слияние: `serving` второй стороны — его остаток, а не отъезд
    (сторож занят ожиданием правок — своим видом причины, как прежде)."""
    paired.rsv_update("rsv_out", await_merge=True)
    paired.rsv_update("rsv_peer_state", st_stale=False, inn="serving", at_ts=time.time())
    code, out, _err = _run(monkeypatch, capsys, _Clock())
    assert (code, out.splitlines()[0]) == (3, "wait"), (code, out)
