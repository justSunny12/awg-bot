"""Одна попытка на документ и такт, который не действует вслепую: повтор документа, чья транзакция аплинка шла;
ключи признания, не вставшие поверх записи; стоящее, не прочитанное тактом; порядок ответа такта.

Цена ошибки: сервер шлёт документ целиком при расхождении любого раздела — повтор того же документа ставил бы аплинк
второй раз, и рабочий аплинк гас бы на минуту пробы снова; без `unreverted` в повторе сервер стёр бы из карточки
«прежний не вернулся»; такт ставил бы значение, от которого сервер уже отказался; при сбое чтения стоящего такт счёл бы
аплинка нет и поставил первый аплинк рядом с настоящим; ответ такта, ушедший мимо порядка или после минут полного
прогона обвязки, затирал бы ответ на документ, пришедший позже.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.cfg import held
from awgbot.agent.gw.cfg.model import UPLINK_DEAD_S
from awgbot.agent.gw.host.model import UPLINK_UNTOUCHED, UplinkPut
from awgbot.agent.gw.host.txn.uplink import FOREIGN, JOURNAL_WRITE
from awgbot.agent.wire.gwchan import doc
from awgbot.proto.errors import ApiError

from ._docs import uplink_fact
from ._make import APPLIED, DEAD, EMERGENCY, MOVED_UPLINK, Rig, document, note_codes, refusal, uplink


def _puts(rig: Rig) -> int:
    return len(rig.scene.calls("gwhost.uplink_put"))


def _notes(rig: Rig, code: str) -> int:
    return sum(note_codes(e.fields).count(code) for e in rig.events.of(APPLIED))


# ── повтор того же документа ─────────────────────────────────────────────────

def test_the_same_document_twice_puts_once_and_repeats_the_final_refusal(rig):
    rig.scene.up_put = UplinkPut(state="reverted", why="no_handshake", detail="DUMMY")
    d = document(gen=5, uplink=MOVED_UPLINK)
    first = rig.send(d)
    again = rig.send(d)
    assert _puts(rig) == 1, "повтор документа поставил аплинк второй раз"
    assert first is not None and again is not None
    assert again.failed["uplink"] == first.failed["uplink"] and again.retry is False, again
    assert _notes(rig, "uplink_reverted") == 1, "об отказе повтора сказано второй раз"
    got = rig.held()
    assert got is not None and got.gen == 5 and got.up == MOVED_UPLINK


def test_the_document_is_known_by_its_print_not_by_its_number(rig):
    rig.scene.up_put = UplinkPut(state="reverted", why="no_handshake")
    d = document(gen=5, uplink=MOVED_UPLINK)
    rig.send(d)
    later = document(gen=8, uplink=MOVED_UPLINK)
    assert later.hash == d.hash
    ack = rig.send(later)
    assert _puts(rig) == 1
    assert ack is not None and ack.gen == 8 and "uplink" in ack.failed and not ack.retry, ack


def test_a_repeat_after_an_unreverted_uplink_says_it_again(rig):
    rig.scene.up_put = UplinkPut(state="revert_failed", why="no_handshake", back_why="uplink_write")
    d = document(gen=5, uplink=MOVED_UPLINK)
    first = rig.send(d)
    again = rig.send(d)
    assert _puts(rig) == 1
    assert first is not None and again is not None
    assert first.unreverted == again.unreverted == ("uplink",), (first, again)
    assert again.failed["uplink"] == first.failed["uplink"], again


def test_the_mark_survives_a_restart(rig):
    rig.scene.up_put = UplinkPut(state="reverted", why="no_handshake")
    d = document(gen=5, uplink=MOVED_UPLINK)
    rig.send(d)
    rig.restart()
    ack = rig.send(d)
    assert _puts(rig) == 1
    assert ack is not None and "uplink" in ack.failed and not ack.retry, ack


def test_a_repeat_after_a_transaction_that_did_not_go_puts(rig):
    rig.scene.fail["gwhost.uplink_put"] = ApiError("busy", {"why": "applying"})
    d = document(gen=5, uplink=MOVED_UPLINK)
    ack = rig.send(d)
    assert ack is not None and ack.retry is True, ack
    del rig.scene.fail["gwhost.uplink_put"]
    ack = rig.send(d)
    assert _puts(rig) == 2, "транзакция не шла, а повтор её не поставил"
    assert ack is not None and "uplink" in ack.applied and rig.held() is None, ack


def test_a_busy_repeat_keeps_the_mark_of_the_same_document(rig):
    """Отметку ставит только шедшая транзакция; запись того же документа без транзакции её не стирает."""
    rig.scene.up_put = UplinkPut(state="reverted", why="no_handshake")
    d = document(gen=5, uplink=MOVED_UPLINK)
    rig.send(d)
    ctx = rig.st.api._ctx
    held.put(ctx, MOVED_UPLINK, 5, d.hash)
    ack = rig.send(d)
    assert _puts(rig) == 1
    assert ack is not None and not ack.retry, ack


def test_another_document_with_the_same_uplink_puts_again(rig):
    rig.scene.up_put = UplinkPut(state="reverted", why="no_handshake")
    rig.send(document(gen=5, uplink=MOVED_UPLINK))
    rig.scene.up_put = UplinkPut(state="applied")
    ack = rig.send(document(gen=6, uplink=MOVED_UPLINK, server=doc.ServerSec(name="srv-two")))
    assert _puts(rig) == 2
    assert ack is not None and "uplink" in ack.applied and rig.held() is None, ack


def test_a_repeat_when_the_uplink_already_stands_is_applied(rig):
    rig.scene.up_put = UplinkPut(state="reverted", why="no_handshake")
    d = document(gen=5, uplink=MOVED_UPLINK)
    rig.send(d)
    rig.scene.up = MOVED_UPLINK                       # встало иначе (руками, прогоном обвязки)
    ack = rig.send(d)
    assert _puts(rig) == 1
    assert ack is not None and "uplink" in ack.applied and "uplink" not in ack.failed, ack
    assert rig.held() is None


def test_a_repeat_while_the_journal_stands_is_the_same_final_refusal(rig):
    rig.scene.up_put = UplinkPut(state="revert_pending", why="no_handshake")
    d = document(gen=5, uplink=MOVED_UPLINK)
    first = rig.send(d)
    rig.scene.txn_open = True
    again = rig.send(d)
    assert _puts(rig) == 1
    assert first is not None and again is not None
    assert again.retry is False and again.failed["uplink"] == first.failed["uplink"], again


def test_another_document_while_the_journal_stands_is_retried(rig):
    rig.scene.up_put = UplinkPut(state="revert_pending", why="no_handshake")
    rig.send(document(gen=5, uplink=MOVED_UPLINK))
    rig.scene.txn_open = True
    ack = rig.send(document(gen=6, uplink=MOVED_UPLINK, server=doc.ServerSec(name="srv-two")))
    assert ack is not None and ack.retry is True and ack.failed["uplink"].c == "busy", ack


# ── ключи признания не встали ────────────────────────────────────────────────

def _keys_only() -> doc.UplinkConf:
    return uplink(prev=uplink(twin=True).pubkey)      # стоящий конфиг, другой прежний ключ признания


def test_recognition_keys_that_did_not_stand_replace_the_held_value(rig):
    rig.scene.up_put = UplinkPut(state="reverted", why="no_handshake")
    rig.send(document(gen=5, uplink=MOVED_UPLINK))
    rig.scene.keys_put = UplinkPut(state="refused", why="unit_write")
    keys = _keys_only()
    d = document(gen=6, uplink=keys)
    ack = rig.send(d)
    assert ack is not None and ack.failed["uplink"].c == "unit" and not ack.retry, ack
    got = rig.held()
    assert got is not None and (got.up, got.gen, got.digest) == (keys, 6, d.hash)
    assert got.tried is None, "ключи признания — не транзакция аплинка"


def test_refused_recognition_keys_replace_the_held_value(rig):
    rig.scene.up_put = UplinkPut(state="reverted", why="no_handshake")
    rig.send(document(gen=5, uplink=MOVED_UPLINK))
    rig.scene.fail["gwhost.uplink_keys_put"] = refusal("link.gw_uplink_keys")
    keys = _keys_only()
    rig.send(document(gen=6, uplink=keys))
    got = rig.held()
    assert got is not None and got.up == keys and got.gen == 6


# ── такт: стоящее не прочитано ───────────────────────────────────────────────

def _held_dead(rig: Rig, gen: int = 9) -> None:
    rig.scene.up_put = UplinkPut(state="reverted", why="no_handshake")
    ack = rig.send(document(gen=gen, uplink=MOVED_UPLINK))
    assert ack is not None and "uplink" in ack.failed, ack
    rig.scene.up_put = UplinkPut(state="applied")
    rig.scene.up_fact = DEAD
    rig.tick()


def test_an_unread_standing_uplink_on_the_tick_waits_for_the_next_tick(rig):
    s = rig.scene
    s.up, s.phase = None, "linked"
    _held_dead(rig)
    before = len(s.acks())
    s.gwhost.reset("uplink_conf").raises("uplink_conf", refusal("link.gw_uplink_conf"))
    rig.tick(seconds=UPLINK_DEAD_S)
    assert _puts(rig) == 1, "такт поставил аплинк, не прочитав стоящий"
    assert s.acks()[before:] == [] and s.calls("gwhost.reassert") == []
    assert rig.held() is not None
    s.gwhost.reset("uplink_conf").answer_with("uplink_conf", lambda: s.up)
    rig.tick()
    assert _puts(rig) == 2 and s.calls("gwhost.uplink_put")[-1]["fresh"] is True


# ── такт: порядок ответа ─────────────────────────────────────────────────────

def test_a_put_by_the_tick_while_a_document_is_applied_leaves_the_answer_to_it(rig):
    _held_dead(rig)
    before = len(rig.scene.acks())
    lock = rig.st.api._ctx.memory.answering
    assert lock.acquire(blocking=False)
    try:
        rig.tick(seconds=UPLINK_DEAD_S)
    finally:
        lock.release()
    assert _puts(rig) == 2
    assert rig.scene.acks()[before:] == [], "ответ такта мимо порядка ответов"
    assert rig.held() is not None, "запись снята, пока применяется документ"
    assert rig.events.of(EMERGENCY), "поставленное не названо"


def test_a_standing_held_value_while_a_document_is_applied_is_left_to_it(rig):
    _held_dead(rig)
    rig.scene.up = MOVED_UPLINK
    before = len(rig.scene.acks())
    lock = rig.st.api._ctx.memory.answering
    assert lock.acquire(blocking=False)
    try:
        rig.tick(seconds=UPLINK_DEAD_S)
    finally:
        lock.release()
    assert rig.scene.acks()[before:] == [] and rig.held() is not None
    rig.tick()
    ack = rig.scene.acks()[-1]
    assert ack.applied == ("uplink",) and ack.gen == 9 and rig.held() is None, ack


def test_the_answer_of_the_tick_goes_before_the_full_plumbing_run(rig):
    s = rig.scene
    s.up, s.phase = None, "linked"
    _held_dead(rig)
    rig.tick(seconds=UPLINK_DEAD_S)
    names = [n if n != "channel.queue" else f"{n}:{a['kind']}" for n, a in s.args]
    assert "gwhost.reassert" in names and "channel.queue:cfg_ack" in names, names
    last_ack = len(names) - 1 - names[::-1].index("channel.queue:cfg_ack")
    assert last_ack < names.index("gwhost.reassert"), f"ответ такта после полного прогона обвязки: {names}"


def test_a_standing_held_value_is_answered_by_the_document_that_holds_it_now(rig):
    """Пока такт читал стоящий, пришёл документ с тем же аплинком — ответ номером перечитанной записи."""
    s = rig.scene
    _held_dead(rig, gen=9)
    s.up = MOVED_UPLINK
    ctx = rig.st.api._ctx
    armed = [True]

    def read() -> doc.UplinkConf | None:
        if armed[0]:
            armed[0] = False
            held.put(ctx, MOVED_UPLINK, 12, "fedcba9876543210")
        return s.up
    s.gwhost.reset("uplink_conf").answer_with("uplink_conf", read)
    rig.tick(seconds=UPLINK_DEAD_S)
    ack = s.acks()[-1]
    assert (ack.gen, ack.hash, ack.applied) == (12, "fedcba9876543210", ("uplink",)), ack
    assert rig.held() is None and _puts(rig) == 1


# ── отказ агента до касаний хоста ────────────────────────────────────────────

def test_the_untouched_codes_are_those_the_agent_gives_before_the_host():
    assert UPLINK_UNTOUCHED == {"uplink_unnamed", FOREIGN, JOURNAL_WRITE}


@pytest.mark.parametrize("why", sorted(UPLINK_UNTOUCHED))
def test_a_refusal_before_the_host_is_final_without_a_mark_and_the_repeat_puts_again(rig, why):
    """Транзакция не шла (ни скрипта, ни пробы): повтор того же документа пробует снова — человек мог назвать
    аплинк настройкой шлюза или убрать посторонний туннель."""
    rig.scene.up_put = UplinkPut(state="refused", why=why)
    d = document(gen=5, uplink=MOVED_UPLINK)
    first = rig.send(d)
    assert first is not None and first.failed["uplink"].k == why and first.retry is False, first
    got = rig.held()
    assert got is not None and got.tried is None, "отметка «транзакция шла» без транзакции"
    rig.scene.up_put = UplinkPut(state="applied")
    again = rig.send(d)
    assert _puts(rig) == 2
    assert again is not None and "uplink" in again.applied and rig.held() is None, again


def test_a_refusal_after_the_host_keeps_the_mark(rig):
    rig.scene.up_put = UplinkPut(state="refused", why="conf_rejected")
    d = document(gen=5, uplink=MOVED_UPLINK)
    rig.send(d)
    rig.send(d)
    assert _puts(rig) == 1


def test_a_refusal_before_the_host_does_not_hold_back_the_tick(rig):
    """Пауза такта считается от шедшей транзакции; отказ до касаний хоста её не начинает."""
    rig.scene.up_fact = DEAD
    rig.tick()
    rig.tick(seconds=UPLINK_DEAD_S)
    rig.scene.up_put = UplinkPut(state="refused", why=FOREIGN)
    rig.send(document(gen=5, uplink=MOVED_UPLINK))
    rig.scene.up_put = UplinkPut(state="applied")
    rig.tick()
    assert _puts(rig) == 2, "такт ждал паузу после транзакции, которой не было"


def test_busy_recognition_keys_replace_the_held_value(rig):
    rig.scene.up_put = UplinkPut(state="reverted", why="no_handshake")
    rig.send(document(gen=5, uplink=MOVED_UPLINK))
    rig.scene.fail["gwhost.uplink_keys_put"] = ApiError("busy", {"why": "applying"})
    keys = _keys_only()
    ack = rig.send(document(gen=6, uplink=keys))
    assert ack is not None and ack.retry is True, ack
    got = rig.held()
    assert got is not None and got.up == keys and got.gen == 6


# ── такт: ответ, отданный документу ──────────────────────────────────────────

def _put_by_tick_under_a_document(rig: Rig) -> int:
    _held_dead(rig)
    lock = rig.st.api._ctx.memory.answering
    assert lock.acquire(blocking=False)
    try:
        rig.tick(seconds=UPLINK_DEAD_S)
    finally:
        lock.release()
    assert _puts(rig) == 2
    rig.scene.up_fact = uplink_fact()                     # поставленный жив
    return len(rig.scene.acks())


def test_an_answer_left_to_a_document_that_did_not_give_it_comes_with_the_next_tick(rig):
    """Документ прошёл раздел аплинка отказом раньше, чем такт поставил значение: ответ — следующим тактом, хотя
    аплинк жив."""
    before = _put_by_tick_under_a_document(rig)
    rig.tick()
    acks = rig.scene.acks()[before:]
    assert [(a.gen, a.applied) for a in acks] == [(9, ("uplink",))], acks
    assert rig.held() is None
    rig.tick()
    assert rig.scene.acks()[before + 1:] == [], "ответ повторён"


def test_no_owed_answer_when_another_value_stands(rig):
    before = _put_by_tick_under_a_document(rig)
    rig.scene.up = uplink(twin=True)
    rig.tick()
    assert rig.scene.acks()[before:] == [] and rig.held() is not None

