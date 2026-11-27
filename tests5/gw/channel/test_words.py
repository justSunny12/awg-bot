"""Слова сервера → части шлюза: одно слово — одна часть, ответы частей — в ту же сессию, слова — очередью
обработки по порядку прихода, незнакомое — пропущено, исключение части сессию не рвёт, порча провода —
рвёт.

Цена ошибки: документ, пришедший перед обрывом, не применяется (прочитанное потеряно); слово обгоняет документ в
работе; шлюз более нового выпуска той же линии теряет слово с лишним полем;
одна сломанная часть рвёт канал всем; записанная чужая строка или
строка с чужим ключом принимается за слово сервера.
"""
from __future__ import annotations

import threading

import pytest

from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.wire import envelope
from awgbot.agent.wire.gwchan import kinds
from tests5.wire.gwchan import _make as words

from ._make import Ch, wait


def _lists(n: int = 0) -> dict:
    body = words.body("lists_ok")
    body["hash"] = format(n, "x").rjust(64, "a")
    return body


# ── одно слово — одна часть ──────────────────────────────────────────────────

def test_a_word_goes_to_the_part_that_claims_it_and_to_no_other(ch):
    ch.scene.part("gw.lan", ["lists", "lists_part", "lists_ok"])
    ch.scene.part("gw.cfg", ["cfg"])
    srv = ch.open()
    srv.say("lists_ok", _lists(1))
    srv.say("cfg", words.body("cfg"))
    assert wait(lambda: len(ch.scene.words()) == 2), ch.scene.words()
    assert [k for k, _ in ch.scene.words("gw.lan")] == ["lists_ok"]
    assert [k for k, _ in ch.scene.words("gw.cfg")] == ["cfg"]


def test_the_part_gets_the_body_as_the_wire_parsed_it(ch):
    ch.scene.part("gw.upd", ["upd"])
    srv = ch.open()
    body = words.body("upd")
    srv.say("upd", body)
    assert wait(lambda: ch.scene.words("gw.upd"))
    assert ch.scene.words("gw.upd") == [("upd", dict(kinds.parse("server", {"t": "upd", **body}).body))]


def test_words_reach_the_part_in_the_order_they_came(ch):
    ch.scene.part("gw.lan", ["lists_ok"])
    srv = ch.open()
    for i in range(5):
        srv.say("lists_ok", _lists(i))
    assert wait(lambda: len(ch.scene.words()) == 5)
    assert [b["hash"] for _, b in ch.scene.words()] == [_lists(i)["hash"] for i in range(5)]


def test_a_word_claimed_by_two_parts_is_an_assembly_error(make):
    """Одно слово — одна часть: две части на `cfg` — отказ сборки, а не слово «кому повезёт»."""
    c: Ch = make()
    c.scene.part("gw.cfg", ["cfg"])
    c.scene.part("gw.keep", ["cfg", "keep_ok"])
    try:
        c.build()
    except AssemblyError:
        return
    c.run()
    assert wait(lambda: not c.runner.thread.is_alive() or c.net.count() > 0, 5.0)
    assert isinstance(c.runner.error, AssemblyError), (c.runner.error, c.net.dials)


def test_a_part_answers_into_the_same_session(ch):
    """Ответ части на слово (`cfg` → `cfg_ack`) уходит в ту сессию, в которой пришло слово."""
    ack = words.body("cfg_ack")
    ch.scene.part("gw.cfg", ["cfg"], on_word=lambda kind, body: ch.api.send("cfg_ack", ack))
    srv = ch.open()
    srv.say("cfg", words.body("cfg"))
    got = srv.take("cfg_ack")
    assert got.body["gen"] == ack["gen"] and got.body["hash"] == ack["hash"]


def test_a_part_may_send_its_first_word_from_opened(ch):
    """Часть шлёт своё первое слово из `opened` — оно уходит в эту сессию."""
    ch.scene.part("gw.cfg", ["cfg"])
    ch.scene.part("gw.own", ["own_set"], on_open=lambda server: ch.api.send("own_ev", words.body("own_ev")))
    srv = ch.open()
    assert srv.take("own_ev").body == words.body("own_ev")


# ── прочитанное дообрабатывается, исключение не рвёт ─────────────────────────

def test_words_read_before_the_break_are_still_handled(ch):
    ch.scene.part("gw.lan", ["lists_ok"])
    srv = ch.open()
    for i in range(3):
        srv.say("lists_ok", _lists(i))
    srv.peer.close()
    assert wait(lambda: len(ch.scene.words()) == 3), ch.scene.words()


def test_an_exception_of_a_part_does_not_break_the_session(ch):
    def boom(kind, body):
        if body["hash"] == _lists(1)["hash"]:
            raise RuntimeError("DUMMY part failure")
    ch.scene.part("gw.lan", ["lists_ok"], on_word=boom)
    srv = ch.open()
    for i in range(3):
        srv.say("lists_ok", _lists(i))
    assert wait(lambda: len(ch.scene.words()) == 3), "после исключения части слова перестали идти"
    assert not srv.peer.closed and ch.api.state().online
    ch.mark()


# ── незнакомое ───────────────────────────────────────────────────────────────

def test_an_unknown_kind_is_skipped_and_the_session_lives(ch):
    ch.scene.part("gw.lan", ["lists_ok"])
    srv = ch.open()
    srv.raw_word("zz_from_the_future", {"x": 1})
    srv.say("lists_ok", _lists(7))
    assert wait(lambda: ch.scene.words()), "после незнакомого вида слово не дошло"
    assert not srv.peer.closed


def test_a_known_kind_no_part_claims_is_skipped(ch):
    """Слово словаря, которое не назвала ни одна часть, — как незнакомый вид."""
    ch.scene.part("gw.lan", ["lists_ok"])
    srv = ch.open()
    srv.say("upd", words.body("upd"))
    srv.say("lists_ok", _lists(2))
    assert wait(lambda: ch.scene.words())
    assert not srv.peer.closed


def test_a_word_of_the_gateway_side_from_the_server_is_skipped(ch):
    ch.scene.part("gw.lan", ["lists_ok"])
    srv = ch.open()
    srv.raw_word("cfg_ack", words.body("cfg_ack"))
    srv.say("lists_ok", _lists(3))
    assert wait(lambda: ch.scene.words())
    assert not srv.peer.closed


def test_a_word_with_a_broken_required_field_is_dropped_whole_and_the_session_lives(ch):
    ch.scene.part("gw.upd", ["upd"])
    ch.scene.part("gw.lan", ["lists_ok"])
    srv = ch.open()
    srv.raw_word("upd", {**words.body("upd"), "id": "not-hex"})
    srv.say("lists_ok", _lists(4))
    assert wait(lambda: ch.scene.words("gw.lan"))
    assert ch.scene.words("gw.upd") == [], "слово не по форме дошло до части"
    assert not srv.peer.closed


# ── очередь обработки ────────────────────────────────────────────────────────

def test_a_word_with_an_unknown_field_still_reaches_its_part(ch):
    """Сторона более нового выпуска той же линии добавила поле — слово не теряется."""
    ch.scene.part("gw.upd", ["upd"])
    srv = ch.open()
    srv.raw_word("upd", {**words.body("upd"), "zz_future": [1, 2]})
    assert wait(lambda: ch.scene.words("gw.upd")), "слово с незнакомым полем потеряно"
    (_, body), = ch.scene.words("gw.upd")
    assert "zz_future" not in body and body["id"] == words.UPD_ID


def test_words_go_in_order_the_second_after_the_first(ch):
    """Слова идут по очереди: обработчик второго начинается только после того, как кончился обработчик первого,
    даже когда первый — документ, висящий в работе."""
    release = threading.Event()
    in_cfg = threading.Event()
    order: list[str] = []

    def slow(kind, body):
        order.append(kind)
        if kind == "cfg":
            in_cfg.set()
            release.wait(10)
            order.append("cfg done")
    ch.scene.part("gw.cfg", ["cfg"], on_word=slow)
    ch.scene.part("gw.lan", ["lists_ok"], on_word=slow)
    srv = ch.open()
    try:
        srv.say("cfg", words.body("cfg"))
        assert in_cfg.wait(5), "обработчик документа не начался"
        srv.say("lists_ok", _lists(5))
    finally:
        release.set()
    assert wait(lambda: len(order) == 3)
    assert order == ["cfg", "cfg done", "lists_ok"], "обычное слово обогнало документ в работе"


# ── порча провода посреди сессии ─────────────────────────────────────────────

@pytest.mark.parametrize("spoil", ["key", "nonce", "replay", "garbage"])
def test_a_spoiled_line_mid_session_ends_the_session(ch, spoil):
    """Чужой ключ, чужой нонс, повтор `seq`, не строка конверта — сессия закрыта, слово до частей не дошло."""
    ch.scene.part("gw.lan", ["lists_ok"])
    srv = ch.open()
    srv.say("lists_ok", _lists(1))
    assert wait(lambda: ch.scene.words())
    if spoil == "key":
        srv.raw_word("lists_ok", _lists(2), key=envelope.channel_key(words.WG_PUB))
    elif spoil == "nonce":
        srv.raw_word("lists_ok", _lists(2), nonce=b"\x01" * envelope.NONCE_BYTES)
    elif spoil == "replay":
        srv.raw_word("lists_ok", _lists(2), seq=srv.seq)
    else:
        srv.peer.write(b"not a GL1 line\n")
    assert srv.peer.wait_closed(), f"сессия жива после порчи строки ({spoil})"
    assert len(ch.scene.words()) == 1, ch.scene.words()
    assert wait(lambda: not ch.api.state().online)
