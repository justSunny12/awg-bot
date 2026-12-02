"""Отправка слов: `send` — сейчас или никогда, `queue` — обязано дойти (по порядку, не больше восьми на вид,
первыми словами новой сессии), `queue_drop` — ответы прошлому серверу прочь.

Цена ошибки: ответ на документ (`cfg_ack`) теряется при обрыве — сервер считает раздел висящим и шлёт документ
снова и снова; очередь растёт без предела, пока сервер недоступен; после нового подключения командой новый сервер
получает ответы, предназначенные прежнему; отправка вида другой стороны уходит в провод.
"""
from __future__ import annotations

from awgbot.agent.gw.channel.model import QUEUE_PER_KIND
from tests5.kit import refused
from tests5.wire.gwchan import _make as words

from ._make import snap, wait


def _ack(gen: int) -> dict:
    return {**words.body("cfg_ack"), "gen": gen}


def _upd(n: int) -> dict:
    return {**words.body("upd_ack"), "id": format(n, "08x")}


def _reconnect(ch, srv):
    srv.peer.close()
    assert wait(lambda: not ch.api.state().online)
    ch.redial()
    return ch.open()


# ── send ─────────────────────────────────────────────────────────────────────

def test_send_without_a_session_is_false_and_nothing_waits(ch):
    ch.run()
    assert ch.api.send("cfg_ack", _ack(1)) is False
    ch.open()
    got = [m for m in ch.mark() if m.kind == "cfg_ack"]
    assert got == [], "слово `send` без сессии отложено до новой"


def test_send_in_a_session_goes_now(ch):
    srv = ch.open()
    assert ch.api.send("cfg_ack", _ack(3)) is True
    assert srv.take("cfg_ack").body["gen"] == 3


def test_send_of_a_server_kind_is_invalid_side(ch):
    ch.open()
    e = refused(ch.api.send, "cfg", words.body("cfg"))
    assert (e.name, e.data.get("why")) == ("invalid", "side"), e


def test_sends_from_two_threads_arrive_whole_and_in_their_own_order(ch):
    import threading
    ch.open()

    def burst(base):
        for i in range(10):
            ch.api.send("upd_ack", _upd(base + i))
    ts = [threading.Thread(target=burst, args=(b,)) for b in (0, 100)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(10)
    got = [int(m.body["id"], 16) for m in ch.mark() if m.kind == "upd_ack"]
    assert sorted(got) == list(range(10)) + list(range(100, 110)), got
    assert [x for x in got if x < 100] == list(range(10)) and [x for x in got if x >= 100] == list(range(100, 110))


# ── queue ────────────────────────────────────────────────────────────────────

def test_queued_words_go_now_in_a_session(ch):
    srv = ch.open()
    ch.api.queue("cfg_ack", _ack(4))
    assert srv.take("cfg_ack").body["gen"] == 4


def test_queued_words_are_the_first_words_of_the_next_session_in_order(ch):
    ch.run()
    ch.api.queue("cfg_ack", _ack(1))
    ch.api.queue("upd_ack", _upd(1))
    ch.api.queue("cfg_ack", _ack(2))
    ch.open()
    got = [(m.kind, m.body.get("gen", m.body.get("id"))) for m in ch.mark()]
    assert got[:3] == [("cfg_ack", 1), ("upd_ack", "00000001"), ("cfg_ack", 2)], got


def test_the_queue_survives_a_break(ch):
    srv = ch.open()
    srv.peer.close()
    assert wait(lambda: not ch.api.state().online)
    ch.api.queue("cfg_ack", _ack(9))
    ch.redial()
    ch.open()
    assert [m.body["gen"] for m in ch.mark() if m.kind == "cfg_ack"] == [9]


def test_a_new_session_starts_with_the_queue_then_the_snapshot_then_the_words_from_opened(ch):
    """Ответ на документ — раньше снимка с прежними отпечатками (сервер узнаёт итог и не повторяет доставку
    вслепую); слова, которые часть шлёт из `opened`, — после снимка."""
    ch.scene.part("gw.own", ["own_set"], on_open=lambda server: ch.api.send("own_ev", words.body("own_ev")))
    ch.run()
    ch.api.queue("cfg_ack", _ack(1))
    ch.api.queue("upd_ack", _upd(1))
    ch.api.snapshot_put(snap())
    ch.open()
    assert [m.kind for m in ch.mark()] == ["cfg_ack", "upd_ack", "snap", "own_ev"]


def test_no_more_than_eight_per_kind_and_the_oldest_give_way(ch):
    ch.run()
    for gen in range(1, 11):
        ch.api.queue("cfg_ack", _ack(gen))
    for n in range(3):
        ch.api.queue("upd_ack", _upd(n))
    ch.open()
    got = ch.mark()
    gens = [m.body["gen"] for m in got if m.kind == "cfg_ack"]
    assert gens == list(range(11 - QUEUE_PER_KIND, 11)), gens
    assert [m.body["id"] for m in got if m.kind == "upd_ack"] == ["00000000", "00000001", "00000002"], \
        "потолок одного вида вытеснил слова другого"


def test_a_delivered_queue_is_not_repeated_in_the_next_session(ch):
    ch.run()
    ch.api.queue("cfg_ack", _ack(5))
    srv = ch.open()
    assert [m.body["gen"] for m in ch.mark() if m.kind == "cfg_ack"] == [5]
    _reconnect(ch, srv)
    assert [m for m in ch.mark() if m.kind == "cfg_ack"] == [], "дошедший ответ отправлен повторно"


def test_a_word_queued_while_a_closed_session_finishes_its_words_waits_for_the_next(ch):
    """Сервер закрыл соединение, пока обработчик документа работает: шлюз закрывает свою сторону сразу, и слово,
    поставленное обработчиком, ждёт следующей сессии (запись в мёртвый сокет сдаётся и сняла бы его из очереди)."""
    import threading
    entered, release = threading.Event(), threading.Event()

    def slow(kind, body):
        entered.set()
        release.wait(10)
        ch.api.queue("upd_ack", _upd(7))
    ch.scene.part("gw.cfg", ["cfg"], on_word=slow)
    srv = ch.open()
    try:
        srv.say("cfg", words.body("cfg"))
        assert entered.wait(5), "обработчик документа не начался"
        srv.peer.close()
        assert wait(lambda: srv.peer.gw_closed), "шлюз держит сессию открытой, пока дообрабатывает прочитанное"
    finally:
        release.set()
    assert wait(lambda: not ch.api.state().online)
    ch.redial()
    ch.open()
    assert [m.body["id"] for m in ch.mark() if m.kind == "upd_ack"] == ["00000007"], "слово конца сессии потеряно"


def test_on_a_break_by_the_gateway_the_answers_of_the_read_words_go_in_the_live_session(ch):
    """Шлюз сам рвёт сессию (слово сервера не принято конвертом), пока обработчик документа работает: сокет жив —
    сессия закрывается после дообработки, и слово, поставленное обработчиком, уходит в ней же."""
    import threading
    entered, release = threading.Event(), threading.Event()

    def slow(kind, body):
        entered.set()
        release.wait(10)
        ch.api.queue("upd_ack", _upd(8))
    ch.scene.part("gw.cfg", ["cfg"], on_word=slow)
    srv = ch.open()
    try:
        srv.say("cfg", words.body("cfg"))
        assert entered.wait(5), "обработчик документа не начался"
        srv.raw_word("cfg", words.body("cfg"), seq=1)          # повтор номера — конверт слово не примет
        assert not srv.peer.gw_closed, "шлюз закрыл сессию раньше дообработки прочитанного"
    finally:
        release.set()
    assert srv.take("upd_ack").body["id"] == "00000008", "ответ дообработки не ушёл в живой сессии"
    assert wait(lambda: srv.peer.gw_closed), "шлюз не закрыл сессию после дообработки"


# ── queue_drop ───────────────────────────────────────────────────────────────

def test_queue_drop_answers_how_many_and_the_next_session_hears_none(ch):
    """Новое подключение командой: ответы были прошлому серверу — новому они не уходят."""
    ch.run()
    ch.api.queue("cfg_ack", _ack(1))
    ch.api.queue("cfg_ack", _ack(2))
    ch.api.queue("upd_ack", _upd(1))
    assert ch.api.queue_drop() == 3
    ch.open()
    assert [m for m in ch.mark() if m.kind in ("cfg_ack", "upd_ack")] == []


def test_queue_drop_of_an_empty_queue_is_zero(ch):
    assert ch.api.queue_drop() == 0
    assert ch.api.queue_drop() == 0


def test_queue_after_drop_works_as_before(ch):
    ch.run()
    ch.api.queue("cfg_ack", _ack(1))
    ch.api.queue_drop()
    ch.api.queue("cfg_ack", _ack(2))
    ch.open()
    assert [m.body["gen"] for m in ch.mark() if m.kind == "cfg_ack"] == [2]
