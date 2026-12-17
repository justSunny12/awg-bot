"""Операция такта `tick` (её зовёт такт монитора; `gw/cfg/api.py`): откат прерванной транзакции аплинка
(`gw.host.uplink_recover`) и постановка присланного и не вставшего аплинка, когда стоящий мёртв.

Цена ошибки: агент перезапустился посреди транзакции аплинка — шлюз остаётся на непроверенном конфиге без выхода
наружу; живой аплинк переставляется тактом без нового документа или от одного мёртвого замера, от сбоя чтения
(`unknown`); попытка повторяется на каждом такте и дёргает аплинк раз в три минуты; мёртвый шлюз, чей первый аплинк не
встал, не встаёт никогда; неудача пишется событием шесть раз в час; «применено» уходит не тому документу.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.cfg import held
from awgbot.agent.gw.cfg.model import EMERGENCY_GAP_S, UPLINK_DEAD_S
from awgbot.agent.gw.host.model import Recovered, UplinkPut
from awgbot.agent.wire.gwchan import prints
from awgbot.proto.errors import ApiError

from ._make import (DEAD, EMERGENCY, MOVED_UPLINK, ROLLBACK_FAILED, ROLLED_BACK, UNKNOWN, UP_FAILED, Rig, document,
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


# ── постановка тактом ────────────────────────────────────────────────────────

def _held(rig: Rig, up=MOVED_UPLINK, gen: int = 9) -> None:
    """Документ `gen` прислал аплинк, который не встал (прежний на месте), — он в записи; дальше ставить можно."""
    rig.scene.up_put = UplinkPut(state="reverted", why="no_handshake")
    ack = rig.send(document(gen=gen, uplink=up))
    assert ack is not None and "uplink" in ack.failed and not ack.retry, ack
    rig.scene.up_put = UplinkPut(state="applied")


def _puts(rig: Rig) -> int:
    return len(rig.scene.calls("gwhost.uplink_put"))


def test_the_first_dead_reading_puts_nothing(rig):
    _held(rig)
    rig.scene.up_fact = DEAD
    rig.tick()
    assert _puts(rig) == 1, "постановка на первом же мёртвом замере"


def test_ten_minutes_of_observed_silence_put_the_held_uplink(rig):
    _held(rig, gen=9)
    rig.scene.up_fact = DEAD
    rig.tick()
    rig.tick(seconds=UPLINK_DEAD_S - 1)
    assert _puts(rig) == 1, "мёртв раньше десяти минут"
    rig.tick(seconds=1)
    assert _puts(rig) == 2
    call = rig.scene.calls("gwhost.uplink_put")[-1]
    assert prints.uplink_print(call["up"]) == prints.uplink_print(MOVED_UPLINK) and call["wait"] == 0
    [ev] = rig.events.of(EMERGENCY)
    assert ev.fields["same_device"] is True
    ack = rig.scene.acks()[-1]
    assert ack.applied == ("uplink",) and ack.gen == 9 and not ack.failed and ack.wait == {}, ack
    assert rig.held() is None
    rig.tick(seconds=EMERGENCY_GAP_S * 2)
    assert _puts(rig) == 2, "второй такт снова что-то сделал"


def test_a_live_uplink_is_never_put_by_the_tick(rig):
    _held(rig)
    for _ in range(6):
        rig.tick(seconds=UPLINK_DEAD_S)
    assert _puts(rig) == 1, "живой аплинк переставлен без нового документа"
    assert rig.held() is not None


def test_the_put_of_a_twin_device_says_the_key_is_another(rig):
    _held(rig, up=uplink(twin=True))
    rig.scene.up_fact = DEAD
    rig.tick()
    rig.tick(seconds=UPLINK_DEAD_S)
    [ev] = rig.events.of(EMERGENCY)
    assert ev.fields["same_device"] is False


def test_a_fresh_handshake_restarts_the_window(rig):
    _held(rig)
    rig.scene.up_fact = DEAD
    rig.tick()
    rig.scene.up_fact = uplink_fact()
    rig.tick(seconds=500)
    rig.scene.up_fact = DEAD
    rig.tick(seconds=200)
    assert _puts(rig) == 1, "окно не началось заново после живого замера"


def test_an_unknown_reading_neither_starts_nor_breaks_the_window(rig):
    _held(rig)
    rig.scene.up_fact = UNKNOWN
    rig.tick()
    rig.tick(seconds=UPLINK_DEAD_S * 2)
    assert _puts(rig) == 1, "сбой чтения засчитан как мёртвый аплинк"
    rig.scene.up_fact = DEAD
    rig.tick()
    rig.tick(seconds=300)
    rig.scene.up_fact = UNKNOWN
    rig.tick()
    rig.scene.up_fact = DEAD
    rig.tick(seconds=300)
    assert _puts(rig) == 2, "сбой чтения оборвал идущее окно"


def test_the_gap_counts_from_the_transaction_of_the_document(rig):
    """Документ поставил и не встал; аплинк уже мёртв десять минут — такт ждёт паузу от транзакции документа."""
    rig.scene.up_fact = DEAD
    rig.tick()
    rig.tick(seconds=UPLINK_DEAD_S)
    _held(rig)
    rig.tick(seconds=EMERGENCY_GAP_S - 10)
    assert _puts(rig) == 1, "такт поставил раньше паузы после транзакции документа"
    rig.tick(seconds=10)
    assert _puts(rig) == 2


def test_a_failed_put_keeps_the_value_waits_the_gap_and_is_told_once(rig):
    _held(rig)
    rig.scene.up_fact = DEAD
    rig.tick()
    rig.scene.up_put = UplinkPut(state="revert_failed", why="no_handshake", back_why="unit_restore")
    rig.tick(seconds=UPLINK_DEAD_S)
    assert _puts(rig) == 2 and rig.held() is not None
    rig.tick(seconds=EMERGENCY_GAP_S - 10)
    assert _puts(rig) == 2, "повтор раньше срока"
    rig.tick(seconds=10)
    rig.tick(seconds=EMERGENCY_GAP_S)
    assert _puts(rig) == 4
    assert [v for k, v in rig.events.kinds() if k == UP_FAILED] == ["revert_failed"], rig.events.kinds()
    rig.scene.up_put = UplinkPut(state="applied")
    rig.tick(seconds=EMERGENCY_GAP_S)
    assert len(rig.events.of(EMERGENCY)) == 1 and rig.held() is None


def test_a_new_server_value_is_told_again(rig):
    _held(rig)
    rig.scene.up_fact = DEAD
    rig.tick()
    rig.scene.up_put = UplinkPut(state="reverted", why="no_handshake")
    rig.tick(seconds=UPLINK_DEAD_S)
    rig.send(document(gen=10, uplink=uplink("wg3.example.org:43125")))
    rig.tick(seconds=EMERGENCY_GAP_S)
    assert len(rig.events.of(UP_FAILED)) == 2, rig.events.kinds()


def test_a_busy_plumbing_on_the_tick_is_silent_and_retried_on_the_next_tick(rig):
    _held(rig)
    rig.scene.up_fact = DEAD
    rig.tick()
    rig.scene.fail["gwhost.uplink_put"] = ApiError("busy", {"why": "applying"})
    rig.tick(seconds=UPLINK_DEAD_S)
    assert rig.events.of(EMERGENCY) == [] and rig.events.of(UP_FAILED) == []
    del rig.scene.fail["gwhost.uplink_put"]
    rig.tick(seconds=10)
    assert rig.events.of(EMERGENCY), "после занятой обвязки попытка ждёт срок повтора"


def test_a_standing_uplink_equal_to_the_held_value_is_answered_without_a_put(rig):
    _held(rig, gen=9)
    rig.scene.up = MOVED_UPLINK                       # встал иначе (руками, прогоном обвязки)
    rig.scene.up_fact = DEAD
    rig.tick()
    rig.tick(seconds=UPLINK_DEAD_S)
    assert _puts(rig) == 1 and rig.events.of(EMERGENCY) == []
    ack = rig.scene.acks()[-1]
    assert ack.applied == ("uplink",) and ack.gen == 9, ack
    assert rig.held() is None


def test_the_first_uplink_that_did_not_stand_is_put_fresh_by_the_tick(rig):
    """Шлюз, подключённый командой, без аплинка: тактом — тоже `fresh` (иначе имени интерфейса аплинка нет) и полный
    прогон обвязки после."""
    s = rig.scene
    s.up, s.phase = None, "linked"
    _held(rig)
    assert s.phase == "done", "первый документ не довёл сопряжение"
    s.up_fact = DEAD
    rig.tick()
    rig.tick(seconds=UPLINK_DEAD_S)
    call = s.calls("gwhost.uplink_put")[-1]
    assert call["fresh"] is True
    assert [a["why"] for a in s.calls("gwhost.reassert")] == ["first_uplink"], s.journal


def _put_then(rig: Rig, during) -> None:
    """Постановка тактом, во время которой `during(ctx)` меняет запись (пришёл документ)."""
    s = rig.scene

    def put(up, fresh=False, wait=20):
        during(rig.st.api._ctx)
        s.up = up
        return UplinkPut(state="applied")
    s.gwhost.reset("uplink_put")
    s._on(s.gwhost, "gwhost", "uplink_put", put)


def test_the_answer_goes_to_the_document_that_holds_the_value_now(rig):
    _held(rig, gen=9)
    rig.scene.up_fact = DEAD
    rig.tick()
    _put_then(rig, lambda ctx: held.put(ctx, MOVED_UPLINK, 12, "fedcba9876543210"))
    rig.tick(seconds=UPLINK_DEAD_S)
    ack = rig.scene.acks()[-1]
    assert (ack.gen, ack.hash, ack.applied) == (12, "fedcba9876543210", ("uplink",)), ack
    assert rig.held() is None


def test_another_value_held_meanwhile_is_neither_dropped_nor_answered(rig):
    _held(rig, gen=9)
    rig.scene.up_fact = DEAD
    rig.tick()
    other = uplink("wg3.example.org:43125")
    before = len(rig.scene.acks())
    _put_then(rig, lambda ctx: held.put(ctx, other, 12, "fedcba9876543210"))
    rig.tick(seconds=UPLINK_DEAD_S)
    assert rig.scene.acks()[before:] == [], "«применено» за документ с другим аплинком"
    got = rig.held()
    assert got is not None and got.up == other
    assert rig.events.of(EMERGENCY), "поставленное не названо"


def test_without_a_held_value_a_dead_uplink_changes_nothing(rig):
    rig.scene.up_fact = DEAD
    rig.tick()
    rig.tick(seconds=UPLINK_DEAD_S * 2)
    assert rig.scene.writes() == [] and rig.events.kinds() == []


def test_a_held_value_kept_over_a_restart_is_put_by_the_ticks_of_the_new_process(rig):
    _held(rig)
    rig.restart()
    rig.scene.up_fact = DEAD
    rig.tick()
    rig.tick(seconds=UPLINK_DEAD_S)
    assert _puts(rig) == 2 and rig.held() is None
