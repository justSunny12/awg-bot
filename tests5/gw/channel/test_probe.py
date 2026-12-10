"""Проба жизни сервера: сервер молчит в открытой обычной сессии дольше порога (со сдвигом) — шлюз шлёт `ping`;
любое слово сервера — ответ, порог тянется заново; ни слова за срок — сессия закрыта, переподключение первой
паузой. Сопряжение и передача копии пробой не меряются; новая сессия начинает счёт с нуля; линк, который лёг и
ожил при открытой сессии, её не рвёт.

Цена ошибки: после жёсткого отказа сервера шлюз часами считает себя на связи и не возвращается в канал (документ,
списки, обновления не ходят); проба без ответа рвёт живые сессии всех шлюзов; проба посреди сопряжения или
передачи копии рвёт их; ровный ритм проб — маячок на линке.
"""
from __future__ import annotations

from datetime import datetime

import pytest

from awgbot.agent.gw.channel import parts as parts_mod
from awgbot.agent.gw.channel.model import PONG_S, PROBE_QUIET_S, SESSION_PAUSES_S
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.wire import envelope
from awgbot.agent.wire.gwchan import relay
from tests5.wire.gwchan import _make as words

from ._make import WATCH, Ch, wait
from .test_relay import HEAD, _start


def _tick(ch: Ch) -> float | None:
    """Ход такта `watch`; ответ — через сколько секунд он попросил следующий (`None` — не просил)."""
    at = ch.st.tick(WATCH)
    if at is None:
        return None
    return (datetime.fromisoformat(at) - ch.clock.now()).total_seconds()


def _sent(ch: Ch) -> list[str]:
    """Виды слов шлюза, ушедших до этого момента."""
    return [m.kind for m in ch.mark()]


def _pinged(ch: Ch) -> None:
    assert ch.srv is not None
    assert ch.srv.take().kind == "ping", "проба не ушла"


def test_no_probe_before_the_quiet_threshold(ch):
    ch.open()
    assert _tick(ch) == PROBE_QUIET_S
    ch.advance(PROBE_QUIET_S - 1)
    assert _tick(ch) == 1
    assert "ping" not in _sent(ch)


def test_the_threshold_sends_a_ping_and_asks_for_the_answer_term(ch):
    ch.open()
    _tick(ch)
    ch.advance(PROBE_QUIET_S)
    assert _tick(ch) == PONG_S
    _pinged(ch)
    ch.advance(PONG_S - 1)
    assert _tick(ch) == 1, "срок ответа считается не от пробы"
    assert ch.api.state().online and not ch.srv.peer.closed


def test_a_pong_keeps_the_session_and_the_next_threshold_is_drawn_again(ch):
    srv = ch.open()
    _tick(ch)
    ch.advance(PROBE_QUIET_S)
    _tick(ch)
    _pinged(ch)
    ch.advance(10)
    srv.say("pong")
    assert srv.peer.wait_idle(), "шлюз не разобрал ответ"
    ch.advance(PONG_S)
    assert _tick(ch) == PROBE_QUIET_S - PONG_S, "порог после ответа — не от последнего слова сервера"
    assert len(ch.jitter.calls) == 2, "порог следующей пробы не вытянут заново"
    assert ch.api.state().online and not srv.peer.closed, "ответ на пробу не спас сессию"
    ch.advance(PROBE_QUIET_S - PONG_S)
    assert _tick(ch) == PONG_S
    _pinged(ch)


def test_any_word_of_the_server_answers_the_probe(ch):
    srv = ch.open()
    _tick(ch)
    ch.advance(PROBE_QUIET_S)
    _tick(ch)
    _pinged(ch)
    srv.role_again()
    assert srv.peer.wait_idle()
    ch.advance(PONG_S + 5)
    _tick(ch)
    assert ch.api.state().online and not srv.peer.closed, "слово сервера, кроме pong, не сочтено ответом"


def test_no_word_within_the_term_closes_the_session_and_redials_after_the_first_pause(ch):
    srv = ch.open()
    _tick(ch)
    ch.advance(PROBE_QUIET_S)
    _tick(ch)
    _pinged(ch)
    ch.advance(PONG_S)
    assert _tick(ch) is None
    assert srv.peer.wait_closed(), "сервер молчит на пробу, а сессия жива"
    assert wait(lambda: not ch.api.state().online)
    assert ch.waiter.wait_term(SESSION_PAUSES_S[0]), ch.waiter.asked
    ch.redial(SESSION_PAUSES_S[0])
    ch.open()


def test_a_word_before_the_ping_does_not_answer_it(ch):
    """Слово, пришедшее до пробы, — не ответ: отметка сравнивается с моментом пробы."""
    srv = ch.open()
    _tick(ch)
    ch.advance(PROBE_QUIET_S - 1)
    srv.role_again()
    assert srv.peer.wait_idle()
    ch.advance(PROBE_QUIET_S)
    _tick(ch)
    _pinged(ch)
    ch.advance(PONG_S)
    _tick(ch)
    assert srv.peer.wait_closed()


def test_the_threshold_takes_the_shift_of_the_build(ch):
    ch.jitter.value = 0.6
    ch.open()
    assert _tick(ch) == PROBE_QUIET_S * 0.6
    assert (0.6, 1.4) in ch.jitter.calls
    ch.advance(PROBE_QUIET_S * 0.6)
    assert _tick(ch) == PONG_S
    _pinged(ch)


def test_a_join_session_is_not_probed(ch):
    eph = envelope.b64u(b"\x03" * 32)
    ch.scene.part("gw.join", ["join_eph", "join_ok"], port=9123,
                  hello={"join": "0123456789abcdef", "eph": eph, "host": "gw-host"})
    srv = ch.accept()
    srv.hello()
    srv.join_eph(envelope.b64u(b"\x04" * 32))
    assert wait(lambda: ch.api.state().joining)
    for _ in range(3):
        ch.advance(PROBE_QUIET_S)
        assert _tick(ch) is None
    assert ch.api.send("link_ack", words.body("link_ack")) is True
    assert srv.take().kind == "link_ack", "проба ушла в сессию сопряжения"
    assert not srv.peer.closed


def test_a_relay_in_progress_is_not_probed(ch, tmp_path):
    srv = ch.open()
    _tick(ch)
    _, t = _start(ch, tmp_path, "p.enc", HEAD + b"\x5a" * relay.PART)
    _, parts = srv.relay_parts()
    for _ in range(2):
        ch.advance(PROBE_QUIET_S)
        assert _tick(ch) is None
    assert "ping" not in _sent(ch), "проба ушла посреди передачи копии"
    srv.say("rst_done", {"id": parts[0]["id"], "ok": True})
    assert t.done()
    assert srv.peer.wait_idle()
    assert _tick(ch) == PROBE_QUIET_S, "после передачи проба не вернулась"


def test_a_new_session_counts_the_quiet_from_zero(ch):
    srv = ch.open()
    _tick(ch)
    ch.advance(PROBE_QUIET_S - 50)
    _tick(ch)
    srv.peer.close()
    assert wait(lambda: not ch.api.state().online)
    ch.redial(SESSION_PAUSES_S[0])
    ch.open()
    assert _tick(ch) == PROBE_QUIET_S, "новая сессия унаследовала тишину прежней"
    assert len(ch.jitter.calls) >= 3, "порог новой сессии не вытянут заново"


def test_the_tick_asks_for_the_nearest_of_its_moments(ch):
    """Конфиг линка пропал (досчитать до `LINK_GONE_S`) и проба — такт просит ближайший момент."""
    ch.open()
    ch.scene.conf = None
    assert _tick(ch) == PROBE_QUIET_S


def test_a_link_down_and_up_under_an_open_session_keeps_it(ch):
    srv = ch.open()
    ch.scene.alive = False
    _tick(ch)
    ch.scene.alive = True
    ch.st.commit_of("gw.host")
    ch.st.sched.run_woken()
    assert "ping" not in _sent(ch)
    assert ch.api.state().online and not srv.peer.closed and ch.net.count() == 1, ch.net.dials


def test_no_session_no_probe(ch):
    ch.net.refuse(1)
    ch.run()
    assert ch.net.wait_dials(1)
    ch.advance(PROBE_QUIET_S * 2)
    assert _tick(ch) is None


def test_the_pong_is_a_word_of_the_channel_itself(ch):
    """Часть, назвавшая `pong`, — ошибка сборки: ответ на пробу разбирает канал."""
    part = ch.scene.part("gw.x", ["pong"])
    with pytest.raises(AssemblyError):
        parts_mod.table((part,))



def test_an_open_session_wakes_the_watch_without_a_plumbing_commit(ch):
    """Первый шаг пробы не ждёт коммита `gw.host`: такт монитора, который его даёт, бывает раз в сутки."""
    st = ch.st
    st.tick(WATCH)
    assert WATCH not in st.sched.woken()
    ch.open()
    assert wait(lambda: WATCH in st.sched.woken()), "открытие сессии не разбудило такт пробы"


def test_the_end_of_a_relay_wakes_the_watch(ch, tmp_path):
    srv = ch.open()
    _, t = _start(ch, tmp_path, "w.enc", HEAD + b"\x5a" * relay.PART)
    _, parts = srv.relay_parts()
    st = ch.st
    assert wait(lambda: WATCH in st.sched.woken())        # побудка открытия сессии
    st.tick(WATCH)
    assert WATCH not in st.sched.woken()
    srv.say("rst_done", {"id": parts[0]["id"], "ok": True})
    assert t.done()
    assert WATCH in st.sched.woken(), "конец передачи не вернул пробу в счёт"
