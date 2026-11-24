"""Сессия сопряжения тем же сеансом (строки пары ещё нет): где слушать и куда подключаться, ключ подписи и `pair_hello`
принявшего — `Pairing.pairing_link()`; слова сопряжения — приёмникам с номером сессии; слушатель принимает её с любого
адреса; другая линия — `need_release` и событие `word:need_release` автомату `pair`; у принявшего три подключения
подряд без ответа — `session:unreachable` автомату `pair` один раз на серию."""
from __future__ import annotations

import base64
import logging
from dataclasses import replace
from typing import Iterator

import pytest

from awgbot.agent.reserve.fsm.table import Event, PairSay
from awgbot.agent.reserve.pair.api import WordRefused
from awgbot.agent.reserve.pair.model import LineSeen
from awgbot.agent.wire import envelope
from awgbot.agent.wire.pair import words
from tests5.reserve.fsm._make import rule
from tests5.wire.pair._make import pair_words

from ._make import (INVITE_INVITER4, KEY, LINE, PAIRING_KEY, PORT, STRANGER4, VERSION, Rig, _toy, make, newer,
                    pair_hello, wait)

SAMPLES = pair_words()
SEALED = base64.b64encode(b"DUMMY-SEALED-PAIR-OK-BOX-" + b"\xab" * 32).decode()   # конверт-заглушка: в журнале его нет


@pytest.fixture
def acceptor_pairing(tmp_path) -> Iterator[Rig]:
    """Сеанс-клиент в сопряжении (принявший приглашение); тест — пригласивший."""
    rig = make(tmp_path, role="acceptor")
    rig.pairing_with()
    yield rig
    rig.halt()


@pytest.fixture
def inviter_pairing(tmp_path) -> Iterator[Rig]:
    """Сеанс-слушатель в сопряжении (пригласивший); тест — принявший."""
    rig = make(tmp_path, role="inviter")
    rig.pairing_with()
    yield rig
    rig.halt()


def _unreachable(rig: Rig) -> int:
    return sum(1 for e in rig.pair_events if e.kind == "session:unreachable")


def _sayer(rig: Rig, word: object) -> None:
    """Игрушечный автомат `out`: по кнопке ставит действие `PairSay(word)` (так говорит автомат `pair`)."""
    table = (rule("T1", ("home",), "button:say", effects=(PairSay(word=word),)),          # type: ignore[arg-type]
             rule("T2", ("home",), "effect:pair_said"))
    rig.engine.register(replace(_toy("out", "home"), events=("button:say", "effect:pair_said"), table=table))


# ── принявший ────────────────────────────────────────────────────────────────
def test_the_acceptor_dials_the_invitation_address_with_its_pair_hello_under_the_pairing_key(acceptor_pairing):
    """Цена ошибки: принявший стучится по адресу и ключу несуществующей пары — сопряжение не начинается вовсе."""
    rig = acceptor_pairing
    rig.run()
    peer = rig.net.accept_dial()
    assert rig.net.dials[0][:2] == (INVITE_INVITER4, PORT)
    data = envelope.unpack(PAIRING_KEY, peer.line(), nonce=b"")      # первое слово начавшего — без нонса
    assert data["t"] == "pair_hello" and data["pair"] == pair_hello().pair
    assert len(envelope.nonce_from(data["nonce"])) == envelope.NONCE_BYTES
    assert rig.keys.calls_of("channel_key") == [], "в сопряжении читался ключ канала пары, которой ещё нет"


def test_the_pairing_words_of_the_inviter_reach_their_routes_with_the_session_number(acceptor_pairing):
    """Цена ошибки: разовый ключ пригласившего не доходит до памяти сопряжения (или доходит без номера сессии) — код
    сопряжения не выводится, либо выводится из ключа чужой сессии."""
    rig = acceptor_pairing
    rig.run()
    peer = rig.net.accept_dial()
    side = rig.side(key=PAIRING_KEY)
    side.take(peer.line())
    peer.send(side.first(SAMPLES["pair_eph"]))
    peer.send(side.word(SAMPLES["pair_wrong"]))
    assert wait(lambda: rig.routes["pair_wrong"].calls), "слово сопряжения не дошло до приёмника"
    assert rig.routes["pair_eph"].calls == [SAMPLES["pair_eph"]]
    sid = rig.routes["pair_eph"].sids[0]
    assert sid and rig.routes["pair_wrong"].sids == [sid], "слова одной сессии сопряжения — с разными номерами"
    assert rig.session.say(words.Blocks(addrs=())) is False, "say идёт в сессию сопряжения"


def test_need_release_in_pairing_is_said_to_the_pair_machine(acceptor_pairing):
    """Цена ошибки: принявший не узнаёт, что пригласивший другой линии, — ждёт кода, которого не будет."""
    rig = acceptor_pairing
    rig.run()
    peer = rig.net.accept_dial()
    side = rig.side(key=PAIRING_KEY)
    side.take(peer.line())
    peer.send(side.first(words.NeedRelease(need="5.1.0", line="5.1.0")))
    assert peer.wait_closed()
    assert wait(lambda: any(e.kind == "word:need_release" for e in rig.pair_events)), "автомат pair не узнал"
    got = next(e for e in rig.pair_events if e.kind == "word:need_release")
    assert got.body == LineSeen(version="", line="5.1.0")
    assert rig.view().line_peer == "5.1.0"


def test_three_unanswered_dials_say_unreachable_once_per_series(acceptor_pairing):
    """Цена ошибки: принявший ждёт кода от пригласившего, который не отвечает, и не знает об этом; либо получает
    «пригласивший не отвечает» на каждой попытке."""
    rig = acceptor_pairing
    rig.net.refuse(5)
    rig.run()
    assert rig.net.wait_dials(1)
    for n in (2, 3):
        assert rig.redial(n)
    assert wait(lambda: _unreachable(rig) == 1), "после трёх подключений без ответа автомат pair не узнал"
    for n in (4, 5):
        assert rig.redial(n)
    assert rig.redial(6)
    assert _unreachable(rig) == 1, "«не отвечает» сказано больше одного раза на серию"


def test_an_answered_dial_starts_the_series_again(acceptor_pairing):
    """Цена ошибки: после ответа пригласившего первая же неудача снова говорит «не отвечает» — или серия не
    начинается заново никогда."""
    rig = acceptor_pairing
    rig.net.refuse(3)
    rig.run()
    assert rig.net.wait_dials(1)
    for n in (2, 3):
        assert rig.redial(n)
    assert wait(lambda: _unreachable(rig) == 1)
    assert rig.redial(4)
    peer = rig.net.accept_dial()
    side = rig.side(key=PAIRING_KEY)
    side.take(peer.line())
    peer.send(side.first(SAMPLES["pair_eph"]))                # пригласивший ответил
    assert wait(lambda: rig.routes["pair_eph"].calls)
    rig.net.refuse(3)
    peer.close()
    for n in (5, 6):
        assert rig.redial(n)
    assert _unreachable(rig) == 1, "серия после ответа считалась от прежних неудач"
    assert rig.redial(7)
    assert wait(lambda: _unreachable(rig) == 2), "новая серия из трёх неудач не сказана"


def test_without_a_pairing_link_the_acceptor_does_not_dial(tmp_path):
    """Цена ошибки: без идущего сопряжения (или без памяти сопряжения после перезапуска) клиент стучится в пустоту."""
    rig = make(tmp_path, role="acceptor")
    try:
        rig.unpaired()
        rig.set(rig.pairing, "role", "acceptor")
        rig.run()
        assert not rig.net.wait_dials(1, 0.3)
    finally:
        rig.halt()


# ── пригласивший ─────────────────────────────────────────────────────────────
def test_the_inviter_listens_on_the_invitation_address_and_takes_pairing_from_any_address(inviter_pairing):
    """Цена ошибки: принявший не может начать сопряжение — слушатель ждёт его с адреса пары, которой ещё нет."""
    rig = inviter_pairing
    rig.run()
    peer = rig.net.dial(INVITE_INVITER4, PORT, src=STRANGER4)
    side = rig.side(key=PAIRING_KEY)
    hello = pair_hello()
    peer.send(side.first(hello))
    assert wait(lambda: rig.routes["pair_hello"].calls == [hello]), "pair_hello не дошёл до приёмника сопряжения"
    assert rig.routes["pair_hello"].sids[0]
    assert not peer.closed


def test_a_pair_say_of_a_pairing_word_goes_into_the_pairing_session(inviter_pairing):
    """Цена ошибки: ответ пригласившего (`pair_eph`) уходит в обычную сессию, которой нет, — принявший ждёт кода
    вечно."""
    rig = inviter_pairing
    _sayer(rig, SAMPLES["pair_eph"])
    rig.run()
    peer = rig.net.dial(INVITE_INVITER4, PORT, src=STRANGER4)
    side = rig.side(key=PAIRING_KEY)
    peer.send(side.first(pair_hello()))
    assert wait(lambda: rig.routes["pair_hello"].calls)
    rig.engine.send("out", Event("button:say"))
    rig.engine.tick()
    got = side.take(peer.line())                          # подпись — нонсом принявшего, нонс сеанса — в слове
    assert got.kind == "pair_eph" and got.word == SAMPLES["pair_eph"]
    assert envelope.nonce_from(got.nonce)


@pytest.mark.parametrize("their_line", ["5.1.0", "4.0.0"])
def test_a_pair_hello_of_another_line_gets_need_release_and_the_pair_machine_hears(inviter_pairing, their_line):
    """Цена ошибки: сервер другой линии разбирается целиком на сопряжении — приглашение рвётся порчей, а админ
    пригласившего не узнаёт, почему никто не подключился."""
    rig = inviter_pairing
    rig.run()
    peer = rig.net.dial(INVITE_INVITER4, PORT, src=STRANGER4)
    side = rig.side(key=PAIRING_KEY)
    peer.send(side.raw_first("pair_hello", {"version": their_line, "line": their_line, "name": "gamma", "extra": 1}))
    got = side.take(peer.line())
    assert got.word == words.NeedRelease(need=newer(their_line), line=LINE)
    assert peer.wait_closed()
    assert wait(lambda: any(e.kind == "word:need_release" for e in rig.pair_events))
    seen = next(e for e in rig.pair_events if e.kind == "word:need_release")
    assert seen.body == LineSeen(version=their_line, line=their_line, name="gamma")
    assert rig.routes["pair_hello"].calls == []


def test_an_ordinary_hello_in_pairing_breaks_the_session(inviter_pairing):
    """Цена ошибки: обычная сессия открывается по ключу приглашения — сторона без пары говорит как второй сервер."""
    rig = inviter_pairing
    rig.run()
    peer = rig.net.dial(INVITE_INVITER4, PORT, src=STRANGER4)
    side = rig.side(key=PAIRING_KEY)
    peer.send(side.first(words.Hello(version=VERSION, line=LINE)))
    assert peer.wait_closed()
    assert rig.view().up is False and rig.routed == []


def test_the_channel_key_is_not_the_pairing_key(inviter_pairing):
    """Цена ошибки: сессия сопряжения принимает слово под ключом канала прежней пары."""
    rig = inviter_pairing
    rig.run()
    peer = rig.net.dial(INVITE_INVITER4, PORT, src=STRANGER4)
    side = rig.side(key=KEY)
    peer.send(side.first(pair_hello()))
    assert peer.wait_closed()
    assert rig.routes["pair_hello"].calls == []


# ── тело `pair_ok` словом `say` ──────────────────────────────────────────────
def _pairing_session(rig: Rig):
    """Принявший (тест) открыл сессию сопряжения у сеанса-слушателя: соединение и вторая сторона."""
    peer = rig.net.dial(INVITE_INVITER4, PORT, src=STRANGER4)
    side = rig.side(key=PAIRING_KEY)
    n = len(rig.routes["pair_hello"].calls)
    peer.send(side.first(pair_hello()))
    assert wait(lambda: len(rig.routes["pair_hello"].calls) == n + 1), "pair_hello не дошёл до приёмника сопряжения"
    return peer, side


def _answered(rig: Rig, peer, side) -> None:
    """Сеанс-слушатель сказал своё первое слово сессии (тело `pair_ok`): принявший знает его нонс и вправе слать
    следующее слово — как в ходе сопряжения, где `pair_admin` идёт после `pair_ok`."""
    assert rig.session.say(words.PairOk(sealed=SEALED)) is True
    assert side.take(peer.line()).kind == "pair_ok"


def test_say_of_pair_ok_goes_into_the_pairing_session_and_its_envelope_stays_out_of_the_log(inviter_pairing, caplog):
    """Цена ошибки: пригласившему нечем отдать ключи линка — сопряжение не кончается никогда; либо конверт с ключами
    оседает в журнале агента."""
    rig = inviter_pairing
    caplog.set_level(logging.DEBUG)
    rig.run()
    peer, side = _pairing_session(rig)
    ok = words.PairOk(sealed=SEALED)
    assert rig.session.say(ok) is True, "pair_ok не ушёл в живую сессию сопряжения"
    got = side.take(peer.line())
    assert got.kind == "pair_ok" and got.word == ok
    assert rig.drain(peer, side) == [], "pair_ok ушёл больше одного раза"
    rig.halt()                                            # строки закрытия сессии — тоже под сверкой
    assert any(r.name.startswith("awgbot.agent.reserve") for r in caplog.records), "журнал сеанса не слушается"
    for record in caplog.records:
        assert SEALED not in record.getMessage() and SEALED not in repr(record.args), "конверт pair_ok в журнале"
    assert SEALED not in caplog.text


def test_say_of_pair_ok_without_a_pairing_session_is_false_and_nothing_is_kept(inviter_pairing):
    """Цена ошибки: тело `pair_ok` с ключами прежней попытки копится и уходит в сессию другого подключившегося."""
    rig = inviter_pairing
    rig.run()
    rig.net.wait_listen((INVITE_INVITER4, PORT))
    assert rig.session.say(words.PairOk(sealed=SEALED)) is False
    rig.engine.tick()
    peer, side = _pairing_session(rig)
    rig.engine.tick()
    assert rig.drain(peer, side) == [], "pair_ok, сказанный без сессии сопряжения, ушёл позже"


def test_other_words_are_not_said_into_the_pairing_session(inviter_pairing):
    """Цена ошибки: слово обычной сессии (или слово сопряжения мимо очереди действий) уходит стороне без пары."""
    rig = inviter_pairing
    rig.run()
    peer, side = _pairing_session(rig)
    assert rig.session.say(words.Blocks(addrs=("198.51.100.40",))) is False
    assert rig.session.say(SAMPLES["pair_eph"]) is False, "слово сопряжения, кроме pair_ok, ушло мимо очереди действий"
    assert rig.drain(peer, side) == []
    assert not peer.closed


# ── приёмник отверг конверт ──────────────────────────────────────────────────
@pytest.mark.parametrize("cause", ["refused", "malformed"])
def test_a_refused_pair_ok_envelope_breaks_the_pairing_session_as_a_malformed_word_does(acceptor_pairing, cause):
    """Цена ошибки: сторона, чей конверт не открылся ключом сопряжения, остаётся в сессии и шлёт дальше; либо отказ
    конверта учитывается иначе, чем порча слова, — приглашение гибнет или принявший слышит «не отвечает»."""
    rig = acceptor_pairing
    rig.routes["pair_ok"].error = WordRefused()
    rig.run()
    peer = rig.net.accept_dial()
    side = rig.side(key=PAIRING_KEY)
    side.take(peer.line())
    peer.send(side.first(SAMPLES["pair_eph"]))
    assert wait(lambda: rig.routes["pair_eph"].calls)
    before, heard = rig.view(), list(rig.pair_events)
    if cause == "refused":
        peer.send(side.word(SAMPLES["pair_ok"]))
    else:
        peer.send(side.raw("pair_ok", {"sealed": 7}))
    assert peer.wait_closed(), "сессия сопряжения не разорвана"
    assert len(rig.routes["pair_ok"].calls) == (1 if cause == "refused" else 0)
    assert rig.view() == before, "разрыв сессии сопряжения тронул строку обычной сессии"
    assert rig.pair_events == heard and _unreachable(rig) == 0, "разрыв сказан автомату pair"
    # приглашение живо: следующая сессия сопряжения идёт, её слова доходят до приёмника
    rig.routes["pair_ok"].error = None
    assert rig.redial(2)
    peer2 = rig.net.accept_dial()
    side2 = rig.side(key=PAIRING_KEY)
    side2.take(peer2.line())
    peer2.send(side2.first(SAMPLES["pair_eph"]))
    peer2.send(side2.word(SAMPLES["pair_ok"]))
    total = 2 if cause == "refused" else 1
    assert wait(lambda: len(rig.routes["pair_ok"].calls) == total), "слово новой сессии не дошло до приёмника"
    assert rig.routes["pair_ok"].calls[-1] == SAMPLES["pair_ok"]
    assert rig.routes["pair_ok"].sids[-1] == rig.routes["pair_eph"].sids[-1] != rig.routes["pair_eph"].sids[0]
    assert peer2.wait_idle() and not peer2.closed
    assert _unreachable(rig) == 0


def test_a_refused_pair_admin_envelope_breaks_the_session_and_the_inviter_takes_the_next_one(inviter_pairing):
    """Цена ошибки: после чужого конверта слушатель приглашения больше никого не принимает — честный принявший не
    может завершить сопряжение до конца срока приглашения."""
    rig = inviter_pairing
    rig.routes["pair_admin"].error = WordRefused()
    rig.run()
    peer, side = _pairing_session(rig)
    _answered(rig, peer, side)
    before = rig.view()
    peer.send(side.word(SAMPLES["pair_admin"]))
    assert peer.wait_closed(), "сессия сопряжения не разорвана"
    assert rig.routes["pair_admin"].calls == [SAMPLES["pair_admin"]]
    assert wait(lambda: rig.session.say(words.PairOk(sealed=SEALED)) is False), "pair_ok ушёл в разорванную сессию"
    assert rig.view() == before
    rig.routes["pair_admin"].error = None
    peer2, side2 = _pairing_session(rig)
    _answered(rig, peer2, side2)                          # `pair_ok` уходит уже в новую сессию
    peer2.send(side2.word(SAMPLES["pair_admin"]))
    assert wait(lambda: len(rig.routes["pair_admin"].calls) == 2), "слово новой сессии не дошло до приёмника"
    assert rig.routes["pair_admin"].sids[1] == rig.routes["pair_hello"].sids[1] != rig.routes["pair_hello"].sids[0]
    assert peer2.wait_idle() and not peer2.closed


def test_another_failure_of_the_pairing_route_keeps_the_pairing_session(inviter_pairing):
    """Цена ошибки: сбой перехода автомата `pair` на слове по форме рвёт сессию — принявший начинает сопряжение
    заново с новым разовым ключом и другим кодом."""
    rig = inviter_pairing
    rig.routes["pair_admin"].error = RuntimeError("transition failed")
    rig.run()
    peer, side = _pairing_session(rig)
    _answered(rig, peer, side)
    peer.send(side.word(SAMPLES["pair_admin"]))
    assert wait(lambda: len(rig.routes["pair_admin"].calls) == 1)
    rig.routes["pair_admin"].error = None
    peer.send(side.word(SAMPLES["pair_admin"]))
    assert wait(lambda: len(rig.routes["pair_admin"].calls) == 2), "после отказа приёмника слова больше не доходят"
    assert rig.routes["pair_admin"].sids[0] == rig.routes["pair_admin"].sids[1]
    assert not peer.closed
