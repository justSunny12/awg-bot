"""Отметки шагов основы между загрузками хоста и между переездами.

Срок шага переезда и возврата (`rsv_out.deadline`) — на монотонных часах, их начало — загрузка ядра.
Срок, записанный до перезагрузки, вышел: рядом с ним лежит признак загрузки (`deadline_boot`), и
другой признак — срок прошёл, как бы близко ни лежали числа. Отметка прежнего вида без признака
читается по одним часам, как прежде. Память «срок шага замечен» (ожидание свежего `st` резерва) —
только этого переезда.

Цена ошибки: основа перезагрузилась в первый час аптайма на шаге возврата — повтор `back_req` ждёт до
часа вместо пяти минут, гость остановлен, бот молчит обеим сторонам; переезд висит на шаге, срок
которого по часам новой загрузки ещё не наступил.
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.move import outbound
from awgbot.util import timeutil

from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_move import sent

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv


@pytest.fixture()
def boot(monkeypatch):
    """Признак загрузки хоста — подменяемый: `boot["id"]`."""
    from awgbot.infra import bootid
    cur = {"id": "boot-a"}
    monkeypatch.setattr(bootid, "read_boot_id", lambda path=bootid.BOOT_ID_PATH: cur["id"])
    return cur


def _back_req(w) -> None:
    """Возврат на шаге back_req; резерв отдаёт моих (releasing), реплика не пришла."""
    w.svc.reserve_set_out("returning", kind="button", return_why="button", return_started_at=timeutil.now_iso(),
                          step="back_req")
    w.svc._out_step("back_req", outbound.RELEASED_WAIT_S)
    rm.st_in(w.svc, **{"in": "releasing"})


def _ticks(w, seconds: float) -> list[tuple]:
    acts: list[tuple] = []
    end = w.clock.t + seconds
    while w.clock.t < end:
        acts += w.svc._tick_returning(w.svc.rsv_get("rsv_out"))
        w.clock.advance(3)
    return acts


def test_a_step_deadline_carries_the_boot_it_was_set_in(mv, boot):
    mv.svc._out_step("back_req", outbound.RELEASED_WAIT_S)
    out = mv.svc.rsv_get("rsv_out")
    assert out.get("deadline_boot") == "boot-a" and float(out["deadline"]) > mv.clock.t, out


def test_after_a_reboot_early_in_the_uptime_back_req_is_asked_again_at_once(mv, boot):
    """Шаг начат через ~17 мин после загрузки, хост перезагрузился, агент встал через минуту: по
    часам срок ещё впереди (в пределах часа), по признаку загрузки — прошёл."""
    mv.clock.t = 1000.0
    _back_req(mv)
    boot["id"] = "boot-b"
    mv.clock.t = 60.0
    acts = mv.svc._tick_returning(mv.svc.rsv_get("rsv_out"))
    assert sent(acts) == ["back_req"], f"после перезагрузки back_req ждёт срока прежней загрузки: {acts}"
    assert mv.svc.rsv_get("rsv_out").get("deadline_boot") == "boot-b", "новый срок — не на часах новой загрузки"


def test_on_the_same_boot_back_req_waits_for_its_term(mv, boot):
    """Контроль: та же загрузка — повтор только по сроку шага."""
    _back_req(mv)
    assert sent(_ticks(mv, outbound.RELEASED_WAIT_S - 10)) == []
    assert sent(_ticks(mv, 20)) == ["back_req"]


def test_a_deadline_without_the_boot_mark_is_read_by_the_clock_alone(mv, boot):
    """Отметка прежнего вида (без признака загрузки): по одним часам, как прежде."""
    _back_req(mv)
    mv.svc.rsv_update("rsv_out", deadline_boot=None)
    boot["id"] = "boot-b"
    assert sent(_ticks(mv, outbound.RELEASED_WAIT_S - 10)) == []
    assert sent(_ticks(mv, 20)) == ["back_req"]


def test_after_a_reboot_a_move_step_does_not_hang_on_the_term_of_the_old_boot(mv, boot):
    """Переезд на шаге pkg, перезагрузка: шаг срывается первым же тактом, а не по часам новой загрузки."""
    mv.clock.t = 1000.0
    rm.to_step(mv.svc, "pkg", wait=outbound.PKG_WAIT_S)
    boot["id"] = "boot-b"
    mv.clock.t = 30.0
    mv.svc.reserve_out_tick()
    assert mv.svc.reserve_out() == "home", f"переезд висит на шаге прежней загрузки: {mv.svc.rsv_get('rsv_out')}"


# ── память «срок шага замечен» — только этого переезда ──────────────────────

def test_the_seen_step_terms_of_a_previous_move_do_not_reach_the_next(mv):
    svc = mv.svc
    svc.__dict__["_leave_exp_seen"] = {"up|2026-11-01T10:00:00+03:00": 1.0}
    svc.reserve_move_start()
    assert svc.reserve_out() == "leaving"
    assert not svc.__dict__.get("_leave_exp_seen"), "память сроков прошлого переезда пережила новый"
