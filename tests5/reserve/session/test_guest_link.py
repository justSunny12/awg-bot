"""Гостевой канал шлюзов основы (`GuestLink`, долгая задача `reserve.guest_link`): сокет стороны зоны от службы
хоста, `hello` шлюза — другая линия: `need_release` и закрытие; своя — первым словом `state`; `say`, `alive`,
`peers`, `state_changed`; слова `q*` — кворуму; незнакомый вид сессию не рвёт, порча известного — рвёт."""
from __future__ import annotations

from dataclasses import replace
from typing import Iterator

import pytest

from awgbot.agent.wire import envelope
from awgbot.agent.wire.pair import guest, words
from awgbot.agent.wire.quorum import words as q
from tests5.wire.pair._make import AT, INFO

from ._make import GW_SLOT, LINE, OTHER_KEY, VERSION, ZONE_SIDE, Rig, build_guest, guest_key, make, newer, refusal, wait
from ._peer import GwSide


@pytest.fixture
def rig(tmp_path) -> Iterator[Rig]:
    r = make(tmp_path)
    r.guest = build_guest(r)
    yield r
    r.halt()


def _fd(rig: Rig) -> int:
    assert wait(lambda: any(isinstance(k, int) for k in rig.net.listening)), "гостевой канал не открыл сторону зоны"
    return next(k for k in rig.net.listening if isinstance(k, int))


def _connect(rig: Rig, *, key: bytes | None = None):
    peer = rig.net.dial_fd(_fd(rig))
    return peer, GwSide(key or guest_key(), rig.clock)


def _enter(rig: Rig):
    peer, gw = _connect(rig)
    peer.send(gw.hello(GW_SLOT, VERSION, LINE))
    first = gw.take(peer.line())
    assert wait(lambda: rig.guest.alive(GW_SLOT)), "шлюз основы не на связи после hello своей линии"
    return peer, gw, first


def test_the_zone_side_socket_comes_from_the_host_on_the_channel_port(rig):
    """Цена ошибки: агент сам открывает сокет вне пространства зоны — шлюзы основы стучатся в пустоту."""
    rig.run_guest()
    _fd(rig)
    calls = rig.host.calls_of("guest_socket")
    assert calls and calls[0]["port"] == ZONE_SIDE.chan


def test_a_hello_of_the_own_line_gets_state_first_with_a_nonce(rig):
    """Цена ошибки: шлюз основы не узнаёт, что его пользователи у резерва, — голосует о своём сервере вслепую."""
    rig.run_guest()
    peer, gw, first = _enter(rig)
    assert first.kind == "state", f"первым словом резерва ушло {first.kind}"
    assert first.word.state == "idle"
    assert len(envelope.nonce_from(first.nonce)) == envelope.NONCE_BYTES


def test_peers_names_the_gateway_with_its_slot_version_line_and_since(rig):
    """Цена ошибки: экран резерва не видит шлюзов основы на канале — кворум линии основы «без шлюзов»."""
    rig.run_guest()
    _enter(rig)
    peers = rig.guest.peers()
    assert len(peers) == 1
    p = peers[0]
    assert (p.slot, p.version, p.line) == (GW_SLOT, VERSION, LINE) and p.since


@pytest.mark.parametrize("their_line", ["5.1.0", "4.0.0"])
def test_a_gateway_of_another_line_gets_need_release_and_does_not_enter(rig, their_line):
    """Цена ошибки: шлюз другой линии говорит словами другой формы — кворум линии основы портится."""
    rig.run_guest()
    peer, gw = _connect(rig)
    peer.send(gw.hello(GW_SLOT, their_line, their_line))
    got = gw.take(peer.line())
    assert got.kind == "need_release"
    assert got.word == words.NeedRelease(need=newer(their_line), line=LINE)
    assert peer.wait_closed()
    assert rig.guest.peers() == () and rig.guest.alive(GW_SLOT) is False


def test_a_foreign_signature_does_not_enter(rig):
    """Цена ошибки: сторона без PSK линка шлюза говорит от имени шлюза основы."""
    rig.run_guest()
    peer, gw = _connect(rig, key=OTHER_KEY)
    peer.send(gw.hello(GW_SLOT, VERSION, LINE))
    assert peer.wait_closed()
    assert rig.guest.peers() == ()


def test_say_reaches_a_gateway_on_the_channel_and_is_false_without_one(rig):
    """Цена ошибки: исполнитель `GwSay` считает слово доставленным в пустоту — шаг кворума потерян."""
    rig.run_guest()
    assert rig.guest.say(GW_SLOT, guest.GwState(state="serving", move=1)) is False
    peer, gw, _ = _enter(rig)
    assert rig.guest.say(GW_SLOT, guest.GwState(state="serving", move=2)) is True
    got = gw.take(peer.line())
    assert got.word == guest.GwState(state="serving", move=2)
    assert rig.guest.say(GW_SLOT + 1, guest.GwState(state="serving", move=2)) is False


def _states(rig: Rig, peer, gw) -> list:
    return [g for g in rig.drain(peer, gw) if g.kind == "state"]


def test_state_changed_says_state_to_the_gateways_on_the_channel_on_the_next_tick(rig):
    """Цена ошибки: приём пользователей основы сменился (открыт или закрыт), а её шлюзы этого не узнают до
    переподключения."""
    rig.run_guest()
    peer, gw, _ = _enter(rig)
    rig.live_tick(5)
    _states(rig, peer, gw)
    rig.in_view = replace(rig.in_view, state="serving", episode="0123456789abcdef", epoch=3, move=7, kind="dead")
    rig.guest.state_changed()
    rig.live_tick(5)
    got = _states(rig, peer, gw)
    assert len(got) == 1, f"state по смене приёма сказан {len(got)} раз"
    assert got[0].word == guest.GwState(state="serving", move=7, reason="dead", e=3)
    rig.live_tick(5)
    assert _states(rig, peer, gw) == [], "state повторился без смены"


@pytest.mark.parametrize("state", ["opening", "cloning", "serving_wait", "holding", "record_unknown", "serving",
                                   "releasing"])
def test_an_open_reception_is_serving_for_the_gateway(rig, state):
    """Цена ошибки: шлюз основы считает, что его пользователи дома, пока резерв уже открывает приём или ещё не
    вернул их, — и голосует за переезд, который уже идёт."""
    rig.run_guest()
    rig.in_view = replace(rig.in_view, state=state, move=2)
    _, _, first = _enter(rig)
    assert first.word.state == "serving" and first.word.move == 2


@pytest.mark.parametrize("state", ["idle", "relaying"])
def test_a_closed_reception_is_idle_for_the_gateway(rig, state):
    """Цена ошибки: шлюз основы думает, что его пользователи у резерва, когда приёма нет, — и не голосует за
    переезд, который нужен."""
    rig.run_guest()
    rig.in_view = replace(rig.in_view, state=state)
    _, _, first = _enter(rig)
    assert first.word.state == "idle"


def test_a_quorum_word_of_the_gateway_goes_to_the_quorum(rig):
    """Цена ошибки: голос шлюза основы о своём сервере не доходит до кандидата — переезд по кворуму не начинается."""
    rig.run_guest()
    peer, gw, _ = _enter(rig)
    view = q.QView(l="a", g=2, w="uns", since=AT, e=4, t="r", i=INFO)
    peer.send(gw.word(view))
    assert wait(lambda: rig.quorum.calls_of("guest_word_in")), "qview шлюза не дошёл до кворума"
    call = rig.quorum.calls_of("guest_word_in")[0]
    assert call["slot"] == GW_SLOT and call["word"] == view


@pytest.mark.parametrize("word", [q.QTakeOk(l="a", e=4, n=7), q.QTakeNo(l="a", e=4, n=7, why="lapsed")],
                         ids=["qtake_ok", "qtake_no"])
def test_the_answer_of_the_gateway_to_the_take_goes_to_the_quorum(rig, word):
    """Цена ошибки: подтверждение шлюза основы теряется в канале — «забираю» кандидата не собирает подтверждений, и
    переезда по кворуму нет."""
    rig.run_guest()
    peer, gw, _ = _enter(rig)
    peer.send(gw.word(word))
    assert wait(lambda: rig.quorum.calls_of("guest_word_in")), "ответ шлюза не дошёл до кворума"
    call = rig.quorum.calls_of("guest_word_in")[0]
    assert call["slot"] == GW_SLOT and call["word"] == word
    assert not peer.closed and rig.guest.alive(GW_SLOT) is True


def test_an_unknown_kind_keeps_the_session(rig):
    """Цена ошибки: шлюз выпуска новее той же линии с новым словом рвёт гостевой канал на каждом подъёме."""
    rig.run_guest()
    peer, gw, _ = _enter(rig)
    peer.send(gw.raw("zz_newer_word", {"x": 1}))
    assert peer.wait_idle()
    assert not peer.closed and rig.guest.alive(GW_SLOT) is True
    assert rig.guest.say(GW_SLOT, guest.GwState(state="idle", move=0)) is True


def test_a_damaged_known_kind_breaks_the_session(rig):
    """Цена ошибки: порченое слово известного вида (не та сторона) принимается — кворум получает мусор."""
    rig.run_guest()
    peer, gw, _ = _enter(rig)
    peer.send(gw.word(guest.GwState(state="idle", move=0)))      # `state` шлёт только резерв
    assert peer.wait_closed(), "порча известного вида не порвала сессию"
    assert wait(lambda: rig.guest.alive(GW_SLOT) is False)
    assert wait(lambda: rig.guest.peers() == ())


def test_a_closed_gateway_session_leaves_the_peers(rig):
    """Цена ошибки: экран и кворум считают шлюз на связи после обрыва."""
    rig.run_guest()
    peer, _, _ = _enter(rig)
    peer.close()
    assert wait(lambda: rig.guest.peers() == ()), "шлюз остался в перечне после обрыва"
    assert rig.guest.alive(GW_SLOT) is False


def test_a_refused_host_socket_is_retried(rig):
    """Цена ошибки: один отказ службы хоста — и гостевой канал не поднимается до перезапуска агента."""
    rig.host.reset("guest_socket").raises("guest_socket", refusal("net.socket")).answer("guest_socket", 77)
    rig.run_guest()
    assert wait(lambda: rig.host.calls_of("guest_socket")), "сокет стороны зоны не запрошен"
    for _ in range(20):
        if len(rig.host.calls_of("guest_socket")) >= 2:
            break
        rig.clock.shift(seconds=60)
        rig.net.tick()
        wait(lambda: len(rig.host.calls_of("guest_socket")) >= 2, 0.2)
    assert len(rig.host.calls_of("guest_socket")) >= 2, "после отказа службы хоста сокет не запрошен снова"


def test_peers_are_empty_after_a_restart_until_hello(rig):
    """Цена ошибки: после перезапуска агента экран показывает шлюзы, которых на канале уже нет."""
    assert rig.guest.peers() == ()
