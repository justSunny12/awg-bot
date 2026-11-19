"""Операция такта `tick` (её зовёт такт монитора; `gw/cfg/api.py`): откат прерванной транзакции аплинка
(`gw.host.uplink_recover`), аварийное правило аплинка, снятие вопросов, потерявших смысл.

Цена ошибки: агент перезапустился посреди транзакции аплинка — шлюз остаётся на непроверенном конфиге без выхода
наружу; аплинк заменён без человека от одного мёртвого замера или от сбоя чтения (`unknown`); аварийная попытка
повторяется на каждом такте и дёргает аплинк раз в три минуты; «оставить своё» человека переписано аварийным правилом.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.cfg.model import EMERGENCY_GAP_S, UPLINK_DEAD_S
from awgbot.agent.gw.host.model import Recovered, UplinkPut
from awgbot.agent.wire.gwchan import prints
from awgbot.proto.errors import ApiError

from ._make import (DEAD, EMERGENCY, MOVED_UPLINK, ROLLBACK_FAILED, ROLLED_BACK, UNKNOWN, Rig, document, note_codes,
                    refusal, uplink, uplink_fact)


# ── прерванная транзакция аплинка ────────────────────────────────────────────

def test_every_tick_asks_the_host_to_finish_an_interrupted_uplink_transaction(rig):
    rig.tick()
    assert rig.scene.calls("gwhost.uplink_recover") == [{}], rig.scene.journal


@pytest.mark.parametrize("rec,kind,variant", [
    (Recovered(ok=True, interrupted=True), ROLLED_BACK, "interrupted"),
    (Recovered(ok=True, interrupted=False), ROLLED_BACK, "deferred"),
    (Recovered(ok=False, interrupted=True, back_detail="DUMMY"), ROLLBACK_FAILED, "interrupted"),
    (Recovered(ok=False, interrupted=False, back_detail="DUMMY"), ROLLBACK_FAILED, "deferred"),
])
def test_a_finished_rollback_is_told_once_by_its_outcome(rig, rec, kind, variant):
    rig.scene.recovered = rec
    rig.tick()
    rig.scene.recovered = None
    rig.tick()
    assert rig.events.kinds() == [(kind, variant)], rig.events.kinds()


def test_no_journal_means_no_word(rig):
    rig.scene.recovered = None
    rig.tick()
    assert rig.events.kinds() == []


def test_an_unavailable_host_on_the_tick_is_silent_and_retried(rig):
    """«Не узнать» — не «отката нет и не было»: ни события, ни падения такта; следующий такт спрашивает снова."""
    rig.scene.fail["gwhost.uplink_recover"] = refusal("link.gw_uplink_end")
    rig.tick()
    del rig.scene.fail["gwhost.uplink_recover"]
    rig.scene.recovered = Recovered(ok=True, interrupted=True)
    rig.tick()
    assert rig.events.kinds() == [(ROLLED_BACK, "interrupted")]
    assert len(rig.scene.calls("gwhost.uplink_recover")) == 2


# ── аварийное правило ────────────────────────────────────────────────────────

def _asked(rig: Rig, up=MOVED_UPLINK, gen: int = 9) -> None:
    ack = rig.send(document(gen=gen, uplink=up))
    assert ack is not None and "uplink" in ack.wait, ack


def test_the_first_dead_reading_is_not_an_emergency(rig):
    _asked(rig)
    rig.scene.up_fact = DEAD
    rig.tick()
    assert rig.scene.calls("gwhost.uplink_put") == [], "аварийно на первом же мёртвом замере"


def test_ten_minutes_of_observed_silence_put_the_waiting_uplink_without_asking(rig):
    _asked(rig, gen=9)
    rig.scene.up_fact = DEAD
    rig.tick()
    rig.tick(seconds=UPLINK_DEAD_S - 1)
    assert rig.scene.calls("gwhost.uplink_put") == [], "мёртв раньше десяти минут"
    rig.tick(seconds=1)
    [call] = rig.scene.calls("gwhost.uplink_put")
    assert prints.uplink_print(call["up"]) == prints.uplink_print(MOVED_UPLINK)
    [ev] = rig.events.of(EMERGENCY)
    assert ev.fields["same_device"] is True
    ack = rig.scene.acks()[-1]
    assert "uplink" in ack.applied and ack.gen == 9 and ack.wait == {}, ack
    assert rig.asker().pending() == []
    rig.tick(seconds=60)
    assert len(rig.scene.calls("gwhost.uplink_put")) == 1, "второй такт снова что-то сделал"


def test_the_emergency_of_a_twin_device_says_the_key_is_another(rig):
    twin = uplink(twin=True)
    _asked(rig, up=twin)
    rig.scene.up_fact = DEAD
    rig.tick()
    rig.tick(seconds=UPLINK_DEAD_S)
    [ev] = rig.events.of(EMERGENCY)
    assert ev.fields["same_device"] is False


def test_a_fresh_handshake_restarts_the_window(rig):
    _asked(rig)
    rig.scene.up_fact = DEAD
    rig.tick()
    rig.scene.up_fact = uplink_fact()
    rig.tick(seconds=500)
    rig.scene.up_fact = DEAD
    rig.tick(seconds=200)
    assert rig.scene.calls("gwhost.uplink_put") == [], "окно не началось заново после живого замера"


def test_an_unknown_reading_neither_starts_nor_breaks_the_window(rig):
    _asked(rig)
    rig.scene.up_fact = UNKNOWN
    rig.tick()
    rig.tick(seconds=UPLINK_DEAD_S * 2)
    assert rig.scene.calls("gwhost.uplink_put") == [], "сбой чтения засчитан как мёртвый аплинк"
    rig.scene.up_fact = DEAD
    rig.tick()
    rig.tick(seconds=300)
    rig.scene.up_fact = UNKNOWN
    rig.tick()
    rig.scene.up_fact = DEAD
    rig.tick(seconds=300)
    assert len(rig.scene.calls("gwhost.uplink_put")) == 1, "сбой чтения оборвал идущее окно"


def test_a_failed_emergency_keeps_the_question_and_waits_the_gap(rig):
    _asked(rig)
    rig.scene.up_fact = DEAD
    rig.tick()
    rig.scene.up_put = UplinkPut(state="reverted", why="DUMMY")
    rig.tick(seconds=UPLINK_DEAD_S)
    assert len(rig.scene.calls("gwhost.uplink_put")) == 1
    assert [q.section for q in rig.asker().pending()] == ["uplink"], "неудачная попытка сняла вопрос"
    rig.tick(seconds=EMERGENCY_GAP_S - 10)
    assert len(rig.scene.calls("gwhost.uplink_put")) == 1, "повтор аварийной попытки раньше срока"
    rig.scene.up_put = UplinkPut(state="applied")
    rig.tick(seconds=10)
    assert len(rig.scene.calls("gwhost.uplink_put")) == 2
    assert len(rig.events.of(EMERGENCY)) == 1


def test_a_busy_plumbing_on_the_tick_is_silent_and_retried_on_the_next_tick(rig):
    _asked(rig)
    rig.scene.up_fact = DEAD
    rig.tick()
    rig.scene.fail["gwhost.uplink_put"] = ApiError("busy", {"why": "applying"})
    rig.tick(seconds=UPLINK_DEAD_S)
    assert rig.events.kinds() == [], rig.events.kinds()
    del rig.scene.fail["gwhost.uplink_put"]
    rig.tick(seconds=10)
    assert rig.events.of(EMERGENCY), "после занятой обвязки попытка ждёт срок повтора"


def test_a_declined_value_is_never_put_even_when_the_uplink_is_dead(rig):
    _asked(rig)
    rig.answer("uplink", prints.uplink_print(MOVED_UPLINK), False)
    rig.scene.up_fact = DEAD
    rig.tick()
    rig.tick(seconds=UPLINK_DEAD_S * 3)
    assert rig.scene.calls("gwhost.uplink_put") == []
    assert rig.events.of(EMERGENCY) == []


def test_without_a_question_a_dead_uplink_changes_nothing(rig):
    rig.scene.up_fact = DEAD
    rig.tick()
    rig.tick(seconds=UPLINK_DEAD_S * 2)
    assert rig.scene.writes() == [] and rig.events.kinds() == []


def test_the_dead_window_runs_on_ticks_before_any_question_and_a_late_document_is_put_at_once(rig):
    """Окно «аплинк мёртв» отсчитывают такты и без вопроса: финал переезда уронил аплинк, документ приехал через
    десять минут наблюдаемой тишины — конфиг этого шлюза ставится сразу, без вопроса, с пояснением итога."""
    rig.scene.up_fact = DEAD
    rig.tick()
    rig.tick(seconds=UPLINK_DEAD_S)
    ack = rig.send(document(gen=4, uplink=MOVED_UPLINK))
    assert len(rig.scene.calls("gwhost.uplink_put")) == 1, "мёртвый десять минут аплинк — вопрос вместо постановки"
    assert rig.scene.asked() == [] and ack is not None and "uplink" in ack.applied, ack
    [ev] = rig.events.of("evt_gateway_cfg_applied")
    assert note_codes(ev.fields) == ["uplink_emergency_same"], ev.fields


def test_a_document_inside_the_dead_window_asks_and_the_tick_finishes_it(rig):
    """Окно ещё не набежало, когда приехал документ, — вопрос; такт по истечении окна ставит аварийно."""
    rig.scene.up_fact = DEAD
    rig.tick()
    _asked(rig)
    rig.tick(seconds=UPLINK_DEAD_S)
    assert len(rig.scene.calls("gwhost.uplink_put")) == 1
    assert rig.events.of(EMERGENCY)


def test_a_question_kept_over_a_restart_is_still_finished_by_the_emergency_rule(rig):
    """Вопрос висит после перезапуска, и аварийное правило доводит его тактами нового процесса."""
    _asked(rig)
    rig.restart()
    rig.scene.up_fact = DEAD
    rig.tick()
    rig.tick(seconds=UPLINK_DEAD_S)
    assert len(rig.scene.calls("gwhost.uplink_put")) == 1
