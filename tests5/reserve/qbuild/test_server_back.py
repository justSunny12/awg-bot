"""Кандидат своей линии в отъезде через объект протокола: счёт о клоне до, во время и после отъезда, перезапуск, слово
своего шлюза из второго потока и оборот долгой задачи, пока такт держит сторону в канале конфигурации."""
from __future__ import annotations

import threading
from typing import Any

import pytest

from awgbot.agent.reserve.res.model import Seen
from awgbot.agent.wire.gwchan.kinds import Message
from awgbot.agent.wire.quorum import words
from awgbot.agent.wire.quorum.words import QView
from tests5.reserve.qbuild._make import Bench, lines, make, watched


@pytest.fixture(autouse=True)
def _watched(caplog):
    yield from watched(caplog)


def msg(word: Any) -> Message:
    kind: Any = word.KIND
    body: Any = words.encode(word)
    return Message(kind, body)


def away(tmp_path: Any) -> Bench:
    """Кворум своей линии включён, мои пользователи у второго сервера."""
    b = make(tmp_path).enable().confirm()
    b.rig.put("out", state="away")
    return b


def asks(b: Bench) -> list[tuple[int, dict[str, Any]]]:
    """Круги опроса, ушедшие своим шлюзам по каналу конфигурации: (слот, тело)."""
    return [(slot, body) for slot, kind, body in b.gw_said() if kind == "qask"]


def answer(b: Bench, w: str, done: int = 0) -> int:
    """Свои шлюзы отвечают на круги опроса, начиная с места `done`; ответ — новое место."""
    got = asks(b)
    for slot, body in got[done:]:
        b.q.gw_word(slot, msg(QView(l=body["l"], g=body["g"], w=w, since="", e=body["e"], t="r", n=body["n"])))
    return len(got)


def test_at_home_there_is_no_count_about_the_clone(tmp_path, caplog):
    """Цена ошибки: дома экран предлагает «вернуть без …» по счёту, которого нет."""
    b = make(tmp_path).enable().confirm()
    b.q.tick()
    mine = b.q.mine()
    assert b.q.back_seen() is None and mine is not None and mine.back is False and mine.leader_here


def test_away_the_count_about_the_clone_follows_the_own_gateways(tmp_path, caplog):
    """Цена ошибки: в отъезде карточка показывает счёт лидера, которого здесь нет, вместо счёта о клоне."""
    b = away(tmp_path)
    b.q.tick()
    assert b.q.back_seen() == Seen(y=0, v=3), "машина есть: свой голосующий и два шлюза, никто не видит"
    assert asks(b), "круг опроса ушёл своим шлюзам по каналу конфигурации"
    answer(b, "see")
    assert b.q.back_seen() == Seen(y=2, v=3)
    mine = b.q.mine()
    assert mine is not None and (mine.back, mine.yes, mine.voters, mine.leader_here) == (True, 2, 3, False)
    assert lines(caplog, "gwword_unrouted") == [] and lines(caplog, "owngw_failed") == []
    b.rig.put("out", state="home")
    b.q.tick()
    mine = b.q.mine()
    assert b.q.back_seen() is None and mine is not None and mine.back is False


def test_a_restart_away_makes_the_machine_anew(tmp_path, caplog):
    """Цена ошибки: после перезапуска в отъезде счёта о клоне нет до возврата — аварийный возврат невозможен."""
    b = away(tmp_path)
    b.q.tick()
    answer(b, "see")
    b.restart()
    assert b.q.back_seen() is None, "машина — память процесса"
    b.q.tick()
    assert b.q.back_seen() == Seen(y=0, v=3)


def test_a_gateway_word_from_another_thread_does_not_lock_with_a_tick_inside_the_channel(tmp_path, caplog):
    """Цена ошибки: такт стоит в канале конфигурации под замком стороны, слово шлюза ждёт замка — оба стоят
    навсегда."""
    b = away(tmp_path)
    entered, release = threading.Event(), threading.Event()
    failed: list[BaseException] = []

    def say(slot: int, kind: str, body: Any) -> bool:
        if kind == "qask" and not release.is_set():
            entered.set()
            release.wait(30)
        return True

    def run(step: Any) -> None:
        try:
            step()
        except BaseException as e:                       # noqa: BLE001 — исход потока сверяет тест
            failed.append(e)

    b.rig.slots.reset("say").answer_with("say", say)
    word = msg(QView(l="a", g=1, w="see", since="", e=1, t="r"))
    ticking = threading.Thread(target=run, args=(b.q.tick,), daemon=True)
    talking = threading.Thread(target=run, args=(lambda: b.q.gw_word(1, word),), daemon=True)
    ticking.start()
    try:
        assert entered.wait(30), "такт не дошёл до слова шлюзу: сторона в отъезде не опрашивает"
        talking.start()
    finally:
        release.set()
        ticking.join(30)
        if talking.ident is not None:
            talking.join(30)
    assert not ticking.is_alive() and not talking.is_alive() and failed == []
    assert lines(caplog, "gw_port_failed") == [] and lines(caplog, "gwword_unrouted") == []


def test_the_long_task_turn_passes_while_a_tick_holds_the_side_in_the_channel(tmp_path, caplog, monkeypatch):
    """Цена ошибки: такт стоит в канале конфигурации под замком стороны, оборот долгой задачи ждёт этого замка —
    ответчик проб молчит и срок машины лидера не идёт, пока шлюз не ответит."""
    b = away(tmp_path)
    entered, release = threading.Event(), threading.Event()
    failed: list[BaseException] = []
    dues: list[str] = []
    real_due = b.built.lead.due

    def due() -> None:
        dues.append(threading.current_thread().name)
        real_due()

    def say(slot: int, kind: str, body: Any) -> bool:
        if kind == "qask" and not release.is_set():
            entered.set()
            release.wait(30)
        return True

    def run(step: Any) -> None:
        try:
            step()
        except BaseException as e:                       # noqa: BLE001 — исход потока сверяет тест
            failed.append(e)

    node = next(iter(b.rig.voters()))
    monkeypatch.setattr(b.built.lead, "due", due)
    b.rig.slots.reset("say").answer_with("say", say)
    got: list[Any] = []
    ticking = threading.Thread(target=run, args=(b.q.tick,), daemon=True)
    turning = threading.Thread(target=run, args=(lambda: got.append(b.probe(node)),), name="turning", daemon=True)
    ticking.start()
    try:
        assert entered.wait(30), "такт не дошёл до слова шлюзу: сторона в отъезде не опрашивает"
        turning.start()
        turning.join(30)
        assert not turning.is_alive(), "оборот долгой задачи ждал замка стороны, пока такт стоял в канале"
        assert "turning" in dues, "срок машины лидера прошёл в обороте"
        assert got and got[0] is not None, "ответчик ответил на пробу в обороте"
    finally:
        release.set()
        ticking.join(30)
    assert not ticking.is_alive() and failed == []
