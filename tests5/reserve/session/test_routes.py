"""Маршрут слов: каждое слово второй стороны — своему приёмнику один раз; отказ приёмника сессию не рвёт; эпизодные
слова — `ack` после фиксации получателя, свои эпизодные — очередь с `ack` и повтором 5·2ⁿ с до 60 с, пока сессия
жива (исполнитель `PairSay` движка)."""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.fsm.table import Event, PairSay
from awgbot.agent.reserve.pair.api import WordRefused
from awgbot.agent.wire.pair import words
from tests5.reserve.fsm._make import rule
from tests5.wire.pair._make import pair_words

from ._make import Rig, _toy, wait

# виды, которые принявший вправе слать в обычной сессии (кроме служебных пяти, `st` и слов сопряжения)
SAMPLES = pair_words()
ROUTED_BOTH = sorted(k for k, s in words.SENDER.items()
                     if s == "both" and k not in ("hello", "need_release", "ack", "ping", "pong", "st", "pair_refused"))
EPISODE = sorted(words.EPISODE)
E = "0123456789abcdef"


@pytest.mark.parametrize("kind", ROUTED_BOTH)
def test_each_word_reaches_its_route_exactly_once(inviter, kind):
    """Цена ошибки: слово пропало — переезд, журнал, пакет или кворум ждут его до срока; слово пришло дважды —
    событие журнала применено дважды, эпизод сделал шаг два раза."""
    inviter.run()
    peer, side, _ = inviter.open()
    peer.send(side.word(SAMPLES[kind]))
    assert wait(lambda: inviter.routes[kind].calls), f"слово {kind} не дошло до приёмника"
    assert peer.wait_idle()
    assert inviter.routes[kind].calls == [SAMPLES[kind]]
    others = [k for k, _ in inviter.routed if k not in (kind, "st")]
    assert others == [], f"слово {kind} ушло и чужим приёмникам: {others}"


def test_a_failing_route_keeps_the_session(inviter):
    """Цена ошибки: сбой одного подпакета на слове по форме рвёт всю сессию пары — и журнал, и переезд, и кворум
    теряют канал из-за чужой ошибки."""
    inviter.run()
    peer, side, _ = inviter.open()
    inviter.routes["blocks"].error = RuntimeError("route failed")
    peer.send(side.word(words.Blocks(addrs=())))
    assert wait(lambda: inviter.routes["blocks"].calls)
    peer.send(side.word(SAMPLES["jack"]))
    assert wait(lambda: inviter.routes["jack"].calls), "после отказа приёмника слова больше не доходят"
    assert not peer.closed and inviter.view().up is True


def test_an_envelope_refusal_in_the_ordinary_session_is_a_route_failure_like_any_other(inviter):
    """Цена ошибки: отказ сопряжения на слове обычной сессии (`st`, `gone`) рвёт канал пары — журнал, переезд и кворум
    теряют его из-за правила сессии сопряжения."""
    inviter.run()
    peer, side, _ = inviter.open()
    inviter.routes["blocks"].error = WordRefused()
    peer.send(side.word(words.Blocks(addrs=())))
    assert wait(lambda: inviter.routes["blocks"].calls)
    peer.send(side.word(SAMPLES["jack"]))
    assert wait(lambda: inviter.routes["jack"].calls), "после отказа приёмника слова больше не доходят"
    assert not peer.closed and inviter.view().up is True


@pytest.mark.parametrize("kind", EPISODE)
def test_an_episode_word_is_acked_after_its_route_returned(inviter, kind):
    """Цена ошибки: без `ack` вторая сторона повторяет слово эпизода до 60 с без конца; `ack` до фиксации — слово
    теряется при сбое перехода, а вторая сторона больше его не шлёт."""
    inviter.run()
    peer, side, _ = inviter.open()
    seen_ack_early: list[bool] = []
    inviter.routes[kind].hook = lambda word: seen_ack_early.append(peer.has_line())
    word = SAMPLES[kind]
    peer.send(side.word(word))
    got = side.take(peer.line())
    assert got.kind == "ack", f"на эпизодное {kind} ушло {got.kind}"
    assert got.word == words.Ack(ep=word.ep, n=word.n)
    assert seen_ack_early == [False], "ack ушёл раньше, чем приёмник принял слово"


def test_no_ack_when_the_route_of_an_episode_word_failed(inviter):
    """Цена ошибки: `ack` на слово, чей переход не зафиксирован, — вторая сторона считает шаг эпизода сделанным, а
    здесь его нет."""
    inviter.run()
    peer, side, _ = inviter.open()
    inviter.routes["go_req"].error = RuntimeError("transition failed")
    peer.send(side.word(SAMPLES["go_req"]))
    assert wait(lambda: inviter.routes["go_req"].calls)
    assert not [g for g in inviter.drain(peer, side) if g.kind == "ack"], "ack на непринятое эпизодное слово"


@pytest.mark.parametrize("kind", ["blocks", "jev", "qmem", "ask"])
def test_a_non_episode_word_gets_no_ack(inviter, kind):
    """Цена ошибки: `ack` на слова журнала и кворума — лишний трафик и путаница с эпизодом у второй стороны."""
    inviter.run()
    peer, side, _ = inviter.open()
    peer.send(side.word(SAMPLES[kind]))
    assert wait(lambda: inviter.routes[kind].calls)
    assert not [g for g in inviter.drain(peer, side) if g.kind == "ack"]


# ── свои слова через движок: `PairSay` ───────────────────────────────────────
def _sayer(rig: Rig, word: object) -> None:
    """Игрушечный автомат `out`: по кнопке ставит действие `PairSay(word)`, исход `effect:pair_said` считает."""
    spec = _toy("out", "home")
    table = (rule("T1", ("home",), "button:say", effects=(PairSay(word=word),)),          # type: ignore[arg-type]
             rule("T2", ("home",), "effect:pair_said"))
    from dataclasses import replace
    rig.engine.register(replace(spec, events=("button:say", "effect:pair_said"), table=table))


def _said(rig: Rig) -> int:
    """Сколько исходов `effect:pair_said` принял игрушечный автомат (счётчик данных минус кнопка)."""
    row = next(r for r in rig.engine.rows() if r.machine == "out")
    return int(row.data.n) - 1


def test_a_plain_pair_say_goes_once_and_reports_said(inviter):
    """Цена ошибки: действие автомата не исполняется или исполняется на каждом такте движка — слово уходит пачкой."""
    _sayer(inviter, words.Blocks(addrs=("198.51.100.30",)))
    inviter.run()
    peer, side, _ = inviter.open()
    inviter.engine.send("out", Event("button:say"))
    inviter.engine.tick()
    got = side.take(peer.line())
    assert got.kind == "blocks"
    for _ in range(3):
        inviter.engine.tick()
    assert wait(lambda: _said(inviter) == 1), "исход effect:pair_said не пришёл автомату"
    assert [g.kind for g in inviter.drain(peer, side)] == [], "слово ушло ещё раз"


def test_a_pair_say_once_without_a_session_is_closed_and_frees_the_queue(inviter):
    """Цена ошибки: слово одной попытки при упавшей сессии ждёт повтора и держит за собой следующие слова автомата;
    либо закрытое слово уходит позже, когда оно уже не нужно."""
    from dataclasses import replace
    first, second = words.Blocks(addrs=("198.51.100.30",)), words.Blocks(addrs=("198.51.100.31",))
    table = (rule("T1", ("home",), "button:say", effects=(PairSay(word=first, once=True),)),      # type: ignore[arg-type]
             rule("T2", ("home",), "button:more", effects=(PairSay(word=second),)),               # type: ignore[arg-type]
             rule("T3", ("home",), "effect:pair_lost"),
             rule("T4", ("home",), "effect:pair_said"))
    inviter.engine.register(replace(_toy("out", "home"), table=table,
                                    events=("button:say", "button:more", "effect:pair_lost", "effect:pair_said")))
    inviter.run()
    inviter.engine.send("out", Event("button:say"))
    for _ in range(3):
        inviter.engine.tick()
    events = lambda: [t[3] for t in inviter.engine.trace(16) if t[1] == "out"]            # noqa: E731
    assert wait(lambda: "effect:pair_lost" in events()), "исход «не ушло» автомату не пришёл"
    peer, side, _ = inviter.open()
    inviter.engine.send("out", Event("button:more"))
    inviter.engine.tick()
    got = side.take(peer.line())
    assert got.kind == "blocks" and got.word == second, "после закрытого слова ушло не следующее"
    assert wait(lambda: events().count("effect:pair_said") == 1)
    assert events().count("effect:pair_lost") == 1


def test_an_episode_pair_say_reports_said_only_after_ack(inviter):
    """Цена ошибки: эпизод считает слово доставленным без `ack` — шаг переезда идёт дальше, а вторая сторона слова не
    получила."""
    word = words.GoReq(ep=E, n=1, gen=3, kind="button", ttl=120)
    _sayer(inviter, word)
    inviter.run()
    peer, side, _ = inviter.open()
    inviter.engine.send("out", Event("button:say"))
    inviter.engine.tick()
    assert side.take(peer.line()).word == word
    for _ in range(4):                                    # 20 с без ack: повторы есть, исхода нет
        inviter.live_tick(5, grow=True)
        inviter.engine.tick()
    assert _said(inviter) == 0, "исход до ack"
    inviter.drain(peer, side, quiet=0.05)
    peer.send(side.word(words.Ack(ep=E, n=1)))
    assert peer.wait_idle()
    for _ in range(14):                                   # повтор исполнения — своим сроком движка или сеанса
        if _said(inviter) == 1:
            break
        inviter.live_tick(5, grow=True)
        inviter.engine.tick()
    assert _said(inviter) == 1, "ack не дал исхода автомату"


def test_an_unacked_episode_word_repeats_by_5_times_2_to_the_n_up_to_60_seconds(inviter):
    """Цена ошибки: без повтора потерянное слово эпизода останавливает переезд до срока; повтор чаще — поток слов,
    реже — переезд стоит минутами."""
    word = words.GoReq(ep=E, n=1, gen=3, kind="button", ttl=120)
    _sayer(inviter, word)
    inviter.run()
    peer, side, _ = inviter.open()
    inviter.engine.send("out", Event("button:say"))
    inviter.engine.tick()
    sent_at = [0]
    side.take(peer.line())
    t = 0
    while t < 200:
        inviter.live_tick(5, grow=True)
        inviter.engine.tick()
        t += 5
        for g in inviter.drain(peer, side, quiet=0.05):
            if g.kind == "go_req":
                assert g.word == word, "повтор — не то же слово"
                sent_at.append(t)
    assert sent_at == [0, 5, 15, 35, 75, 135, 195], f"повторы не по 5·2ⁿ до 60 с: {sent_at}"


def test_an_acked_episode_word_is_not_repeated(inviter):
    """Цена ошибки: после `ack` слово эпизода всё равно повторяется — вторая сторона исполняет шаг дважды."""
    _sayer(inviter, words.GoReq(ep=E, n=1, gen=3, kind="button", ttl=120))
    inviter.run()
    peer, side, _ = inviter.open()
    inviter.engine.send("out", Event("button:say"))
    inviter.engine.tick()
    side.take(peer.line())
    peer.send(side.word(words.Ack(ep=E, n=1)))
    assert peer.wait_idle()
    for _ in range(20):
        inviter.live_tick(5, grow=True)
        inviter.engine.tick()
    assert [g for g in inviter.drain(peer, side) if g.kind == "go_req"] == [], "слово с ack повторилось"


def test_an_ack_of_another_episode_does_not_confirm(inviter):
    """Цена ошибки: `ack` чужого эпизода (поздний от прошлого переезда) закрывает ожидание нового — слово потеряно."""
    _sayer(inviter, words.GoReq(ep=E, n=1, gen=3, kind="button", ttl=120))
    inviter.run()
    peer, side, _ = inviter.open()
    inviter.engine.send("out", Event("button:say"))
    inviter.engine.tick()
    side.take(peer.line())
    peer.send(side.word(words.Ack(ep="fedcba9876543210", n=1)))
    assert peer.wait_idle()
    inviter.live_tick(5, grow=True)
    inviter.engine.tick()
    assert _said(inviter) == 0, "ack чужого эпизода дал исход"
    assert [g.kind for g in inviter.drain(peer, side)].count("go_req") == 1, "после чужого ack слово не повторилось"


def test_an_episode_pair_say_without_a_session_sends_nothing_and_reports_nothing(inviter):
    """Цена ошибки: слово эпизода «доставлено» без сессии — переезд идёт дальше в пустоту."""
    _sayer(inviter, words.GoReq(ep=E, n=1, gen=3, kind="button", ttl=120))
    inviter.engine.send("out", Event("button:say"))
    inviter.engine.tick()
    inviter.live_tick(5)
    inviter.engine.tick()
    assert _said(inviter) == 0


def test_each_word_carries_the_number_of_its_session(inviter):
    """Цена ошибки: приёмник не отличает слова прежней сессии от слов новой (память сопряжения, эпизод) — шаг
    прежней сессии исполняется в новой."""
    inviter.run()
    peer, side, _ = inviter.open()
    for word in (SAMPLES["blocks"], SAMPLES["jack"]):
        peer.send(side.word(word))
    assert wait(lambda: inviter.routes["jack"].calls)
    first = inviter.routes["blocks"].sids[0]
    assert first and inviter.routes["jack"].sids == [first], "слова одной сессии — с разными номерами"
    assert inviter.routes["st"].sids == [first]
    peer.close()
    assert wait(lambda: inviter.view().up is False)
    peer2, side2, _ = inviter.open()
    peer2.send(side2.word(SAMPLES["blocks"]))
    assert wait(lambda: len(inviter.routes["blocks"].calls) == 2)
    assert inviter.routes["blocks"].sids[1] not in ("", first), "у новой сессии номер прежней"
