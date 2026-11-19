"""Открытие сессии канала пары с обеих ролей: нонс первым словом каждой стороны, подпись ключом канала нонсом
получателя, отказ слову без привязки к сессии (чужая подпись, повтор `seq`, нет нонса) и порче слова."""
from __future__ import annotations

import pytest

from awgbot.agent.wire import envelope
from awgbot.agent.wire.pair import words

from ._make import (ACCEPTOR4, INVITER4, KEY, LINE, OTHER_KEY, PEER, PORT, QUIET_S, STRANGER4, VERSION, WAIT_S, about,
                    make, peer_st, wait)


# ── слушатель (пригласивший) ─────────────────────────────────────────────────
def test_the_inviter_listens_on_its_own_link_address_and_channel_port(inviter):
    """Цена ошибки: принявший стучится в пустоту — пара не работает ни одного дня после сопряжения."""
    inviter.run()
    lst = inviter.net.wait_listen((INVITER4, PORT))
    assert lst is not None and inviter.net.dials == [], "слушатель ещё и набирает адрес второй стороны"


def test_the_listener_port_is_the_setting(tmp_path):
    """Цена ошибки: смена `reserve.pair_channel_port` не действует — порт расходится с файерволом и второй стороной."""
    rig = make(tmp_path, role="inviter", settings={"reserve.pair_channel_port": 8799})
    try:
        rig.run()
        rig.net.wait_listen((INVITER4, 8799))
    finally:
        rig.halt()


def test_the_inviter_answers_hello_with_its_st_carrying_its_nonce(inviter):
    """Цена ошибки: без нонса первым словом принявший не может проверить ни одного следующего слова — сессия рвётся
    на первом же ответе, пары нет."""
    inviter.run()
    peer, side = inviter.connect()
    peer.send(side.first(words.Hello(version=VERSION, line=LINE)))
    got = side.take(peer.line())
    assert got.kind == "st", f"первым словом слушателя ушло {got.kind}, а не st"
    assert envelope.nonce_from(got.nonce) == side.their_nonce


def test_the_listener_opens_the_session_only_on_the_first_word_signed_with_its_nonce(inviter):
    """Цена ошибки: сессия «открыта» до того, как принявший доказал знание нонса слушателя, — повтор чужого `hello`
    вытесняет живую сессию и открывает пустую."""
    inviter.run()
    peer, side = inviter.connect()
    peer.send(side.first(words.Hello(version=VERSION, line=LINE)))
    side.take(peer.line())
    assert peer.wait_idle(), "слушатель не разобрал hello"
    assert inviter.view().up is False, "сессия открыта одним hello, без слова, подписанного нонсом слушателя"
    assert inviter.session.alive() is False
    peer.send(side.word(peer_st()))
    assert wait(lambda: inviter.view().up), "подписанное нонсом слушателя слово не открыло сессию"
    view = inviter.view()
    assert view.peer_version == VERSION and view.line_peer == ""
    assert inviter.session.alive() is True


def test_after_the_first_words_each_word_is_signed_with_the_receiver_nonce_and_has_no_nonce_field(inviter):
    """Цена ошибки: слово, подписанное не нонсом получателя, можно повторить из записи прошлой сессии."""
    inviter.run()
    peer, side, _ = inviter.open()
    assert inviter.session.say(words.Blocks(addrs=("198.51.100.77",))) is True
    line = peer.line()
    got = side.take(line)                 # подпись своим нонсом, нонса в теле нет — иначе провал в `take`
    assert got.kind == "blocks"
    assert got.nonce is None


@pytest.mark.parametrize("case", ["no_nonce", "foreign_key", "not_hello", "no_line_field"])
def test_a_first_word_without_a_binding_or_shape_breaks_the_session(inviter, case):
    """Цена ошибки: сторона без ключа канала или без нонса открывает сессию и говорит от имени второго сервера."""
    inviter.run()
    peer, side = inviter.connect()
    if case == "no_nonce":
        line = side.first(words.Hello(version=VERSION, line=LINE), with_nonce=False)
    elif case == "foreign_key":
        side.key = OTHER_KEY
        line = side.first(words.Hello(version=VERSION, line=LINE))
    elif case == "not_hello":
        line = side.first(peer_st())
    else:
        line = side.raw_first("hello", {"version": VERSION})
    peer.send(line)
    assert peer.wait_closed(), f"слушатель не закрыл сессию ({case})"
    assert peer.closed_by_session
    assert inviter.view().up is False and inviter.session.alive() is False
    assert inviter.routed == [], "слово без привязки ушло приёмнику"


@pytest.mark.parametrize("case", ["foreign_key", "no_receiver_nonce", "replayed_seq", "older_seq"])
def test_a_later_word_without_the_session_binding_breaks_the_session(inviter, case):
    """Цена ошибки: повтор записанного слова или слово чужим ключом исполняется второй раз (эпизод переезда, журнал)."""
    inviter.run()
    peer, side, _ = inviter.open()
    body = words.Blocks(addrs=())
    if case == "foreign_key":
        line = side.word(body, key=OTHER_KEY)
    elif case == "no_receiver_nonce":
        kind, b = words.encode(body)
        line = side.raw(kind, b, nonce=b"")
    elif case == "replayed_seq":
        line = side.word(body, seq=side.seq)          # тот же `seq`, что у прошлого слова
    else:
        line = side.word(body, seq=1)
    peer.send(line)
    assert peer.wait_closed(), f"сессия не порвалась ({case})"
    assert wait(lambda: inviter.view().up is False), "строка автомата session осталась «up»"
    assert inviter.routes["blocks"].calls == [], "слово без привязки ушло приёмнику"


@pytest.mark.parametrize("case", ["unknown_kind", "wrong_sender", "extra_field", "wrong_type"])
def test_a_damaged_word_breaks_the_session_and_reaches_no_route(inviter, case):
    """Цена ошибки: стороны одной линии знают одни слова — незнакомое или порченое слово, принятое как есть, ломает
    переезд или журнал вместо того, чтобы порвать сессию и начать заново."""
    inviter.run()
    peer, side, _ = inviter.open()
    before = list(inviter.routed)
    if case == "unknown_kind":
        line = side.raw("zz_new_kind", {"x": 1})
    elif case == "wrong_sender":
        line = side.word(words.PairOk(sealed="DUMMY"))   # `pair_ok` шлёт только пригласивший, а тест — принявший
    elif case == "extra_field":
        line = side.raw("blocks", {"addrs": [], "surplus": 1})
    else:
        line = side.raw("blocks", {"addrs": "198.51.100.1"})
    peer.send(line)
    assert peer.wait_closed(), f"сессия не порвалась ({case})"
    assert wait(lambda: inviter.view().up is False)
    assert inviter.routed == before, f"порченое слово ушло приёмнику ({case})"


def test_a_line_over_the_ceiling_breaks_the_session(inviter):
    """Цена ошибки: строка без потолка съедает память агента — один сбойный пакет роняет процесс."""
    inviter.run()
    peer, side, _ = inviter.open()
    peer.send(b"GL1:" + b"A" * (envelope.MAX_LINE + 10) + b"\n")
    assert peer.wait_closed(), "сеанс принял строку длиннее потолка"
    assert wait(lambda: inviter.view().up is False)


def test_a_closed_socket_closes_the_session(inviter):
    """Цена ошибки: сессия «жива» после обрыва — слова уходят в мёртвый сокет, а `say` отвечает `True`."""
    inviter.run()
    peer, side, _ = inviter.open()
    peer.close()
    assert wait(lambda: inviter.view().up is False), "закрытый сокет не закрыл сессию"
    assert inviter.session.alive() is False
    assert inviter.session.say(words.Blocks(addrs=())) is False


def test_a_new_session_of_the_same_peer_opens_after_the_old_one_broke(inviter):
    """Цена ошибки: после первого обрыва слушатель больше не принимает — пара глохнет до перезапуска агента."""
    inviter.run()
    peer, side, _ = inviter.open()
    peer.close()
    assert wait(lambda: inviter.view().up is False)
    inviter.open()
    assert inviter.session.alive() is True


def test_a_session_that_replaces_a_live_one_restarts_the_since_moment(inviter):
    """Сессия, открытая поверх живой (вторая сторона переподключилась раньше, чем прежняя закрыта), — новая сессия:
    момент «открыта с» двигается. Цена ошибки: соседи, узнающие новую сессию по этому моменту (пакет снимает по ней
    отступ повтора), её не заметят."""
    from awgbot.agent.reserve.fsm.table import Event
    from awgbot.agent.reserve.session.model import Opened
    inviter.engine.send("session", Event("word:session_opened", Opened(version=VERSION, line=LINE)))
    first = inviter.view().since
    assert inviter.view().up is True and first is not None
    inviter.clock.shift(seconds=90)
    inviter.engine.send("session", Event("word:session_opened", Opened(version=VERSION, line=LINE)))
    assert inviter.view().up is True and inviter.view().since != first, "открытие поверх живой сессии не двинуло момент"


# ── клиент (принявший) ───────────────────────────────────────────────────────
def test_the_acceptor_dials_the_inviter_link_address_within_the_connect_term(acceptor):
    """Цена ошибки: клиент стучится не туда или ждёт соединения минутами — пара не встаёт."""
    acceptor.run()
    peer = acceptor.net.accept_dial()
    assert acceptor.net.dials[0][:2] == (INVITER4, PORT)
    assert 0 < acceptor.net.timeouts[0] <= envelope.CONNECT_S, "соединение ждут дольше срока конверта"
    assert peer is not None and ACCEPTOR4 != INVITER4


def test_the_acceptor_says_hello_first_with_version_line_and_nonce_unsigned_by_any_nonce(acceptor):
    """Цена ошибки: без выпуска и линии в первом слове слушатель не может ответить `need_release` — пара разных линий
    рвётся порчей вместо ожидания."""
    acceptor.run()
    peer = acceptor.net.accept_dial()
    line = peer.line()
    data = envelope.unpack(KEY, line, nonce=b"")       # первое слово начавшего подписано без нонса
    assert data["t"] == "hello"
    assert data["version"] == VERSION and data["line"] == LINE
    assert len(envelope.nonce_from(data["nonce"])) == envelope.NONCE_BYTES
    assert set(data) == {"t", "seq", "ts", "nonce", "version", "line"}, "лишнее в первом слове"


def test_the_acceptor_opens_on_the_inviter_st_and_answers_with_its_own_st(acceptor):
    """Цена ошибки: клиент не открывает сессию по первому `st` слушателя — ни одно слово пары не уходит."""
    acceptor.run()
    peer, side = acceptor.connect()
    side.take(peer.line())
    st = peer_st(name=PEER, online=7)
    peer.send(side.first(st))
    mine = side.take(peer.line())
    assert mine.kind == "st", "на первый st слушателя клиент ответил не своим st"
    assert wait(lambda: acceptor.view().up), "первый st слушателя не открыл сессию у клиента"
    assert acceptor.session.peer_st() == st
    assert mine.word.name == about().name


def test_the_hello_of_each_session_carries_a_fresh_nonce(acceptor):
    """Цена ошибки: один нонс на все сессии — запись прошлой сессии проигрывается в новой целиком."""
    acceptor.run()
    peer = acceptor.net.accept_dial()
    first = envelope.unpack(KEY, peer.line(), nonce=b"")["nonce"]
    peer.close()
    acceptor.redial(2)                                 # шаг переподключения истёк
    peer2 = acceptor.net.accept_dial(timeout=WAIT_S)
    second = envelope.unpack(KEY, peer2.line(), nonce=b"")["nonce"]
    assert first != second, "нонс сессии повторился"


def test_a_foreign_signature_on_the_inviter_first_word_is_refused(acceptor):
    """Цена ошибки: сторона чужим ключом (не второй сервер пары) открывает сессию у принявшего."""
    acceptor.run()
    peer, side = acceptor.connect()
    side.take(peer.line())
    side.key = OTHER_KEY
    peer.send(side.first(peer_st()))
    assert peer.wait_closed(), "клиент принял первое слово чужой подписи"
    assert acceptor.view().up is False
    assert acceptor.session.peer_st() is None


def test_nothing_reaches_the_route_before_the_session_is_bound(acceptor):
    """Цена ошибки: слово до привязки к сессии (раньше первого слова слушателя) исполняется."""
    acceptor.run()
    peer, side = acceptor.connect()
    side.take(peer.line())
    peer.send(side.word(words.Blocks(addrs=())))          # не первое слово: нонса нет, привязки нет
    assert peer.wait_closed(QUIET_S * 10)
    assert acceptor.routed == []


@pytest.mark.parametrize("src", [STRANGER4, None], ids=["stranger", "unknown"])
def test_an_ordinary_session_from_another_address_is_closed_before_the_first_word(inviter, src):
    """Цена ошибки: чужой адрес внутри линка пары с перехваченным `hello` говорит с сервером как вторая сторона."""
    inviter.run()
    peer = inviter.net.dial(INVITER4, PORT, src=src)
    side = inviter.side()
    peer.send(side.first(words.Hello(version=VERSION, line=LINE)))
    assert peer.wait_closed(), "соединение не с адреса второй стороны не закрыто"
    assert peer.closed_by_session
    assert peer.line() == b"", "слушатель ответил соединению не с адреса второй стороны"
    assert inviter.view().up is False and inviter.routed == []
    inviter.open()                                        # вторая сторона со своего адреса — как обычно
    assert inviter.session.alive() is True
