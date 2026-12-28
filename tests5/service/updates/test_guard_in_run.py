"""Сторож вернул прежнюю версию сервера посреди хода: говорит одно сообщение — итог хода, с причиной и строкой о потере.
Отдельное событие — только когда итога не дождаться.

Цена ошибки: об одном возврате человек читает дважды и ищет второй сбой; либо ход не продолжился, событие подавлено — и о
том, что сервер на прежней версии, не говорит никто.
"""
from __future__ import annotations

import contextlib

import pytest

from awgbot.agent.updates._fleet import order
from awgbot.agent.updates._fleet.common import BACK_GRACE_S, GW_STEP_MAX_S
from awgbot.agent.updates._host.marks import Marks as HostMarks
from awgbot.agent.updates.store import RUN, Store

from ._make import NEWER, VERSION, Gw, rider, upd_ack

JOB = "updates.fleet"
ROLLED = "evt_softwareUpdate_rolled_back"
PROGRESS = "evt_softwareUpdate_fleet_progress"
MARK = "update-rolled-back"


def _guarded(make, *gws: int):
    """Ход обновил шлюзы `gws` и сервер, новый сервер не вышел на связь, сторож вернул прежний; процесс прежней версии
    прошёл шаги старта."""
    u = make(*(Gw(n, version=NEWER) for n in gws))
    store = Store(u.st.kernel)
    for n in gws:
        store.gw_put(n, {"id": f"c{n}", "run": "r1", "target": "v" + NEWER, "prev": "v" + VERSION, "state": "done", "step": "",
                         "error": "", "why": "fleet", "hold": True, "at": u.st.clock.moment()})
    store.put_dict(RUN, {"id": "r1", "tag": "v" + NEWER, "prev": "v" + VERSION, "state": "running",
                         "steps": [*(["gw", n, "v" + NEWER] for n in gws), ["main", "v" + NEWER]],
                         "undo": len(gws) + 1, "failed_on": "", "reason": "", "revert_failed": []})
    u.p.marks.rolled(version=NEWER, prev=VERSION)
    u.restart()
    u.st.start(after_listen=False)
    return u


def _finals(u) -> list:
    return [e for e in u.st.events.of(PROGRESS) if e.variant in ("rolled_back", "rollback_failed")]


@pytest.mark.parametrize("gws", [(1,), ()], ids=["gateway", "server-only"])
def test_the_result_of_the_run_is_the_only_word_about_the_guard(make, gws):
    u = _guarded(make, *gws)
    assert u.p.marks.has(MARK), "метка ушла раньше итога хода"
    u.st.tick(JOB)
    for slot, body in u.p.fleet.words("upd_revert"):
        assert _finals(u) == [] and u.p.marks.has(MARK)
        upd_ack(u.st, slot, body, "reverted", version=VERSION)
        u.st.tick(JOB)
    [said] = _finals(u)
    assert said.variant == "rolled_back" and said.fields["reason"] == "server_silent" and said.fields["restored"] is True
    assert u.st.events.of(ROLLED) == [] and not u.p.marks.has(MARK), "о возврате сказано и событием — или скажут позже"
    u.restart()
    u.st.start(after_listen=False)
    u.st.tick(JOB)
    assert u.st.events.of(ROLLED) == []


def test_a_restart_in_the_middle_of_the_rollback_still_leaves_it_to_the_result(make):
    u = _guarded(make, 1)
    u.restart()
    u.st.start(after_listen=False)
    assert u.st.events.of(ROLLED) == [] and u.p.marks.has(MARK)


@pytest.mark.parametrize("left", [{}, {"state": "rolled_back"}, {"id": "r2"}], ids=["gone", "ended-unsaid", "another"])
def test_without_the_result_of_the_run_the_event_is_told(make, left):
    """Хода не стало, процесс оборвался между записью итога и его словом, ход уже другой."""
    u = _guarded(make, 1)
    store = Store(u.st.kernel)
    store.put_dict(RUN, {**store.get_dict(RUN), **left} if left else {})
    u.restart()
    u.st.start(after_listen=False)
    [said] = u.st.events.of(ROLLED)
    assert (said.fields["version"], said.fields["prev"]) == (NEWER, VERSION)
    assert u.p.marks.has(MARK), "метка снята до доставки события"


def test_a_run_that_does_not_move_does_not_hold_the_event_for_ever(make):
    """Такт падает на разборе хода: итога не будет — по истечении всех сроков отката событие уходит тем же упавшим тактом."""
    u = _guarded(make, 1)

    def broken(*_: object) -> None:
        raise RuntimeError("DUMMY")
    u.monkeypatch.setattr(order, "tick", broken)
    limit = (GW_STEP_MAX_S + BACK_GRACE_S) * 2           # осталось откатить один шаг и дождаться переподключения

    def tick() -> int:
        rider(u.st).opened(1, NEWER)                     # приветствие будит такт делом
        with contextlib.suppress(RuntimeError):
            u.st.tick(JOB)
        return len(u.st.events.of(ROLLED))
    u.st.clock.shift(seconds=limit - 1)
    assert tick() == 0
    u.st.clock.shift(seconds=2)
    assert tick() == 1, "о возврате сервера не сказал никто"


def test_an_unwritten_mark_tells_at_once(make, monkeypatch):
    """Не запомнить, что скажет итог хода, — сказать сейчас: лучше дважды, чем ни разу."""
    monkeypatch.setattr(HostMarks, "rolled_put", lambda self, mark: False)
    u = _guarded(make, 1)
    assert len(u.st.events.of(ROLLED)) == 1 and u.api.run().state == "rolling_back"
