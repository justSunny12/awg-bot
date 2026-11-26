"""Подсказка адреса второго сервера её шлюзам (`addr{ip}` гостевым каналом, такт `reserve.endpoint`): адрес, с которого
ядро видит вторую сторону по линку пары при свежем рукопожатии, — по смене, первым словом новой сессии шлюза рядом со
`state`, повтором раз в `ADDR_REPEAT_S` ± 40 %; рукопожатие не свежее — ни слова. И исполнитель `GwSay`: шлюзу основы —
гостевым каналом, своему шлюзу — каналом слотов (только слова кворума)."""
from __future__ import annotations

from dataclasses import replace
from typing import Iterator

import pytest

from awgbot.agent.reserve.fsm.table import Event, GwSay
from awgbot.agent.reserve.session.model import ADDR_REPEAT_S, SEEN_FRESH_S
from awgbot.agent.wire.pair import guest
from awgbot.agent.wire.quorum import words as q
from tests5.reserve.fsm._make import rule
from tests5.wire.pair._make import AT, INFO

from ._make import GW_SLOT, KERNEL_EP, LINE, VERSION, Rig, _toy, guest_key, make, wait
from ._peer import GwSide

IP = KERNEL_EP.split(":")[0]


@pytest.fixture
def rig(tmp_path) -> Iterator[Rig]:
    r = make(tmp_path)
    yield r
    r.halt()


def _enter(rig: Rig):
    assert wait(lambda: any(isinstance(k, int) for k in rig.net.listening)), "гостевой канал не открыл сторону зоны"
    fd = next(k for k in rig.net.listening if isinstance(k, int))
    peer = rig.net.dial_fd(fd)
    gw = GwSide(guest_key(), rig.clock)
    peer.send(gw.hello(GW_SLOT, VERSION, LINE))
    first = gw.take(peer.line())
    assert wait(lambda: rig.guest.alive(GW_SLOT))
    return peer, gw, first


def _addrs(rig: Rig, peer, gw) -> list:
    return [g.word.ip for g in rig.drain(peer, gw) if g.kind == "addr"]


def test_a_fresh_address_is_told_to_the_gateways_on_the_channel_once_until_the_repeat(rig):
    """Цена ошибки: второй сервер сменил адрес — его шлюзы стучатся на прежний, линк слота мёртв, а подсказку им никто
    не даёт; либо подсказка уходит на каждом такте — слово-маячок."""
    rig.run_guest()
    peer, gw, _ = _enter(rig)
    rig.drain(peer, gw)
    rig.endpoint_tick(15)
    assert _addrs(rig, peer, gw) == [IP]
    rig.endpoint_tick(15)
    rig.endpoint_tick(15)
    assert _addrs(rig, peer, gw) == [], "подсказка повторилась раньше срока"
    rig.endpoint_tick(ADDR_REPEAT_S * 1.4 + 1)
    assert _addrs(rig, peer, gw) == [IP], "подсказка не повторилась по сроку"


def test_a_changed_address_is_told_at_once(rig):
    """Цена ошибки: шлюзы основы узнают новый адрес своего сервера только через десять минут."""
    rig.run_guest()
    peer, gw, _ = _enter(rig)
    rig.endpoint_tick(15)
    rig.drain(peer, gw)
    rig.kernel_ep = "203.0.113.9:51831"
    rig.endpoint_tick(15)
    assert _addrs(rig, peer, gw) == ["203.0.113.9"]


def test_a_new_gateway_session_gets_the_address_right_after_state(rig):
    """Цена ошибки: шлюз, переподключившийся после смены адреса, ждёт подсказки до повтора."""
    rig.run_guest()
    rig.endpoint_tick(15)
    peer, gw, first = _enter(rig)
    assert first.kind == "state"
    nxt = gw.take(peer.line())
    assert nxt.kind == "addr" and nxt.word == guest.GwAddr(ip=IP)


def test_a_stale_handshake_tells_nothing(rig):
    """Цена ошибки: адрес давно молчащего второго сервера подсказывается шлюзам как свежий — они уходят с живого."""
    rig.handshake_age = SEEN_FRESH_S + 30
    rig.run_guest()
    peer, gw, _ = _enter(rig)
    rig.endpoint_tick(15)
    assert _addrs(rig, peer, gw) == []


# ── исполнитель GwSay ────────────────────────────────────────────────────────
VIEW = q.QView(l="a", g=2, w="uns", since=AT, e=4, t="r", i=INFO)      # своему шлюзу: кворум линии этого сервера
ASK = q.QAsk(l="a", g=2, e=4, n=7)                                                # шлюзу основы: резерв спрашивает его взгляд


def _gw_say(rig: Rig, *effects: GwSay) -> int:
    """Игрушечный автомат кворума ставит действия `GwSay` движку; ответ — сколько исходов `effect:gw_said` пришло."""
    table = (rule("T1", ("off",), "button:say", effects=effects),
             rule("T2", ("off",), "effect:gw_said"))
    rig.engine.register(replace(_toy("quorum_back", "off"), events=("button:say", "effect:gw_said"), table=table))
    rig.engine.send("quorum_back", Event("button:say"))
    rig.engine.tick()
    row = next(r for r in rig.engine.rows() if r.machine == "quorum_back")
    return int(row.data.n) - 1


def test_gw_say_to_a_gateway_of_the_other_server_goes_by_the_guest_channel(rig):
    """Цена ошибки: слово кворума шлюзу основы уходит каналом слотов, где этого шлюза нет, — шаг кворума потерян."""
    rig.run_guest()
    peer, gw, _ = _enter(rig)
    rig.drain(peer, gw)
    said = _gw_say(rig, GwSay(slot=GW_SLOT, word=ASK, mine=False), GwSay(slot=GW_SLOT + 1, word=ASK, mine=False))
    assert said == 1, "исход — не ровно у слова, ушедшего в сессию шлюза"
    assert [g.word for g in rig.drain(peer, gw)] == [ASK]
    assert rig.slots.calls_of("say") == []


def test_gw_say_to_an_own_gateway_goes_by_the_slot_channel_quorum_words_only(rig):
    """Цена ошибки: слово кворума своему шлюзу не уходит (у движка один исполнитель на вид действия), либо каналом
    слотов уходит слово не той семьи."""
    rig.slots.answer_with("say", lambda slot, kind, body: True)
    said = _gw_say(rig, GwSay(slot=1, word=VIEW, mine=True), GwSay(slot=1, word=guest.GwState(state="idle", move=0)))
    assert said == 1
    calls = rig.slots.calls_of("say")
    assert len(calls) == 1, "не слово кворума ушло каналом слотов"
    assert calls[0]["slot"] == 1 and calls[0]["kind"] == "qview" and calls[0]["body"]["l"] == "a"


def _lost(rig: Rig, *effects: GwSay) -> tuple[int, int]:
    """Игрушечный автомат ставит действия `GwSay`; ответ — сколько пришло исходов «ушло» и «не ушло»."""
    table = (rule("T1", ("off",), "button:say", effects=effects),
             rule("T2", ("off",), "effect:gw_said"),
             rule("T3", ("off",), "effect:gw_lost"))
    rig.engine.register(replace(_toy("quorum_back", "off"), events=("button:say", "effect:gw_said", "effect:gw_lost"),
                                table=table))
    rig.engine.send("quorum_back", Event("button:say"))
    for _ in range(3):
        rig.engine.tick()
    trace = [t[3] for t in rig.engine.trace(16) if t[1] == "quorum_back"]
    return trace.count("effect:gw_said"), trace.count("effect:gw_lost")


def test_gw_say_once_to_a_gateway_without_a_channel_is_closed_and_frees_the_queue(rig):
    """Цена ошибки: слово шлюзу без гостевого канала ждёт повтора и держит за собой следующие слова автомата —
    живому шлюзу не уходит ничего, пока первый не вернётся."""
    rig.run_guest()
    peer, gw, _ = _enter(rig)
    rig.drain(peer, gw)
    said, lost = _lost(rig, GwSay(slot=GW_SLOT + 1, word=ASK, mine=False, once=True),
                       GwSay(slot=GW_SLOT, word=ASK, mine=False, once=True))
    assert (said, lost) == (1, 1)
    assert [g.word for g in rig.drain(peer, gw)] == [ASK]
    for _ in range(3):
        rig.engine.tick()
    assert [g.word for g in rig.drain(peer, gw)] == [], "закрытое действие исполнилось ещё раз"


def test_gw_say_without_once_waits_for_the_channel_and_holds_the_next(rig):
    """Цена ошибки: слово, которому нужна доставка, закрывается без неё; прежний порядок действий автомата нарушен."""
    rig.run_guest()
    peer, gw, _ = _enter(rig)
    rig.drain(peer, gw)
    said, lost = _lost(rig, GwSay(slot=GW_SLOT + 1, word=ASK, mine=False), GwSay(slot=GW_SLOT, word=ASK, mine=False))
    assert (said, lost) == (0, 0)
    assert [g.word for g in rig.drain(peer, gw)] == []
