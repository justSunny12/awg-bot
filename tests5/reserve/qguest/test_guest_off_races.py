"""Лидер кворума гостя: слово «кворум линии выключен» из потока канала против такта и проб из своих потоков."""
from __future__ import annotations

import threading
from typing import Any, Callable

from awgbot.agent.wire.quorum.probe import Probe, Reply

from ._make import GATE_S, KEY, MEMBERS, make

TQ = "tick:quorum"
STALL_S = 0.3                            # сколько ждём, что вход НЕ пройдёт: верное тело стоит за замком до слова теста
ROUNDS = 40


class _Stall(list[Any]):
    """Записи `send` стенда; событие названного вида встаёт до слова теста — вход остаётся внутри шага."""

    def __init__(self, seen: list[Any], kind: str) -> None:
        super().__init__(seen)
        self.kind = kind
        self.gate = threading.Event()
        self.inside = threading.Event()

    def append(self, item: Any) -> None:
        super().append(item)
        if item[1].kind == self.kind and not self.gate.is_set():
            self.inside.set()
            assert self.gate.wait(GATE_S), "событие теста не пришло"


def test_a_probe_waits_while_the_tick_lifts_the_fence(tmp_path):
    """Цена ошибки: шаг снятия ограждения идёт мимо замка входов — проба и такт меняют строку вперемешку."""
    rig = make(tmp_path, epoch=0).word()
    rig.send_fail.add(TQ)
    rig.word(active=False)
    rig.send_fail.clear()
    stall = _Stall(rig.sent, TQ)
    rig.sent = stall
    got, done = [], threading.Event()

    def probe() -> None:
        got.extend(rig.see("a"))
        done.set()

    first = threading.Thread(target=rig.side.tick, daemon=True)
    first.start()
    assert stall.inside.wait(GATE_S), "такт не дошёл до шага снятия ограждения"
    second = threading.Thread(target=probe, daemon=True)
    second.start()
    assert not done.wait(STALL_S), "проба прошла, пока такт снимал ограждение"
    st = rig.side.st_part()
    assert st is not None and st.active is False, "чтение встало за входом"
    stall.gate.set()
    assert done.wait(GATE_S)
    first.join(GATE_S)
    assert not first.is_alive() and got == [None]
    assert rig.rules()[-1] == "T23w" and rig.data().fenced is None


def test_a_tick_waits_while_the_word_lifts_the_fence(tmp_path):
    """Цена ошибки: такт застаёт слово хозяина между событием о составе и снятием ограждения и шлёт шаг вторым."""
    rig = make(tmp_path, epoch=0).word()
    stall = _Stall(rig.sent, TQ)
    rig.sent = stall
    done = threading.Event()

    def tick() -> None:
        rig.side.tick()
        done.set()

    first = threading.Thread(target=lambda: rig.word(active=False), daemon=True)
    first.start()
    assert stall.inside.wait(GATE_S), "слово не дошло до шага снятия ограждения"
    second = threading.Thread(target=tick, daemon=True)
    second.start()
    assert not done.wait(STALL_S), "такт прошёл, пока слово снимало ограждение"
    stall.gate.set()
    assert done.wait(GATE_S)
    first.join(GATE_S)
    assert not first.is_alive()
    assert rig.kinds(KEY).count(TQ) == 1 and rig.rules()[-1] == "T23w" and rig.jrn.role == "holder"


def test_the_switch_races_the_tick_and_the_probes_without_a_failure(tmp_path):
    """Цена ошибки: машина лидера снимается под пробой или тактом — исключение в потоке ответчика, либо ответ
    не от машины и не «ответа нет»."""
    rig = make(tmp_path, epoch=0).lead()
    errors: list[BaseException] = []
    replies: list[Reply | None] = []
    start = threading.Barrier(3)

    def looped(step: Callable[[int], None]) -> Callable[[], None]:
        def run() -> None:
            try:
                start.wait(GATE_S)
                for i in range(ROUNDS):
                    step(i)
            except BaseException as e:               # noqa: BLE001 — любой сбой потока — провал теста
                errors.append(e)
        return run

    def switch(i: int) -> None:
        rig.side.members_in("a", MEMBERS, None, 8790, i % 2 == 1)

    def tick(i: int) -> None:
        rig.side.tick()

    def probe(i: int) -> None:
        replies.append(rig.side.probe_in(Probe("a", 1, "a1" if i % 2 else "a", 0, "see", 1000 + i)))

    threads = [threading.Thread(target=looped(step), daemon=True) for step in (switch, tick, probe)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(GATE_S)
    assert not any(t.is_alive() for t in threads) and errors == []
    assert len(replies) == ROUNDS and all(r is None or isinstance(r, Reply) for r in replies)
    rig.word(active=False)
    rig.side.tick()
    assert rig.data().fenced is None and rig.jrn.role == "holder" and rig.see("a") == [None]
