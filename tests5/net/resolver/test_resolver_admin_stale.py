"""Резолвер администратора: ждущее слово, переставшее быть правдой, снимается с нити на переходе; порог «со второго
такта» и немедленный отбой — прежние.

Цена ошибки: тревога, не дошедшая, пока резолвер молчал, приходит, когда он уже отвечает, и следом — отбой;
ждущий отбой приходит посреди вернувшегося молчания.
"""
from __future__ import annotations

from awgbot.agent.kernel.events import Row
from awgbot.agent.resolver.model import ADMIN_DEFAULT
from awgbot.proto import events_load
from awgbot.proto.eventq import To
from tests5.kit import FakeHost
from tests5.kit.clock import T0

from . import _make

TICK = "resolver.watch"
DOWN, BACK = "evt_dns_admin_resolver_down", "evt_dns_admin_resolver_restored"


def _stand(tmp_path):
    host = FakeHost().answer("dns.admin_state", _make.admin_dns())
    return _make.resolver_stand(tmp_path, host=host, net=_make.FakeDns())


def _words(st):
    return [k for k, _ in st.events.kinds() if k in (DOWN, BACK)]


def _gone(st) -> int:
    thread = events_load.thread_key(DOWN)
    return sum(1 for t, _ in st.events.withdrawn if t == thread)


def _armed(st) -> None:
    row = Row(seq=1, eid=1, at=T0.isoformat(timespec="seconds"), kind=DOWN, variant="", to=To("admin"),
              urgency="normal", fields={"address": ADMIN_DEFAULT})
    st.built.acks["resolver.admin_alert_armed"].run(row)


def test_the_alarm_from_the_second_tick_and_the_recovery_at_once(tmp_path):
    st = _stand(tmp_path)
    st.tick(TICK)
    assert _words(st) == [], "тревога с первого такта"
    st.tick(TICK)
    assert _words(st) == [DOWN]
    _armed(st)
    st.events.clear()
    st.net.up.add(ADMIN_DEFAULT)
    st.tick(TICK)
    assert _words(st) == [BACK], "отбой не с первого ответа"


def test_an_undelivered_alarm_is_taken_off_when_it_answers(tmp_path):
    st = _stand(tmp_path)
    st.tick(TICK)
    st.tick(TICK)
    st.events.clear()
    st.net.up.add(ADMIN_DEFAULT)
    st.tick(TICK)
    assert _gone(st) == 1 and _words(st) == [], "ждущая тревога не снята или сказан отбой"
    st.tick(TICK)
    assert _gone(st) == 1 and _words(st) == [], "снято повторно или отбой после снятия"


def test_a_waiting_recovery_is_taken_off_when_it_goes_silent_again(tmp_path):
    st = _stand(tmp_path)
    st.tick(TICK)
    st.tick(TICK)
    _armed(st)
    st.net.up.add(ADMIN_DEFAULT)
    st.tick(TICK)
    st.events.clear()
    st.net.up.discard(ADMIN_DEFAULT)
    st.tick(TICK)
    assert _gone(st) == 1 and _words(st) == [], "ждущий отбой не снят или тревога сказана снова"
    st.tick(TICK)
    assert _gone(st) == 1 and _words(st) == [], "снято повторно или сказанная тревога повторилась"
    st.net.up.add(ADMIN_DEFAULT)
    st.tick(TICK)
    assert _words(st) == [BACK], "после ответа нет отбоя: «сказано» потеряно"


def test_a_busy_write_on_the_withdrawal_keeps_the_edge_for_the_next_tick(tmp_path):
    """Снятие на краю разовое: отказало (замок записи занят) — отметка края не записана, следующий такт снимает."""
    from awgbot.agent.kernel.errors import WriteBusy
    st = _stand(tmp_path)
    st.tick(TICK)
    st.tick(TICK)
    st.events.clear()
    st.net.up.add(ADMIN_DEFAULT)
    real = st.events.withdraw

    def busy(thread, to=None):
        raise WriteBusy()
    st.events.withdraw = busy
    try:
        st.tick(TICK)
    except WriteBusy:
        pass
    st.events.withdraw = real
    st.tick(TICK)
    assert _gone(st) == 1, "после отказа снятия край потерян — ждущая тревога дойдёт при норме"
    assert _words(st) == []
