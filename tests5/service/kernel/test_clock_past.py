"""Чужие моменты по часам хоста (`scheddue.Past`): перевод часов не меняет их возраста, куда бы часы ни перевели.

Цена ошибки: часы ушли вперёд — все рукопожатия разом «старые», живые шлюзы названы пропавшими; ушли назад — линк,
мёртвый давно, минутами выглядит живым.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.scheddue import ERAS, SLACK_S, Past
from tests5.kit import FakeClock

LINK, PEER, OTHER = "awglink", "DUMMY-a", "DUMMY-b"
HOUR = 3600


class Kernel:
    """Ядро с рукопожатиями: помнит час хоста в миг рукопожатия и о переводах не знает."""

    def __init__(self) -> None:
        self.clock = FakeClock()
        self.raw: dict[str, int | None] = {}
        self.past = Past(self.clock.monotonic, self.wall)

    def wall(self) -> float:
        return self.clock.now().timestamp()

    def shake(self, peer: str = PEER) -> None:
        self.raw[peer] = int(self.wall())

    def ages(self) -> dict[str, float]:
        got = self.past.mend(LINK, self.raw, self.past.began())
        return {k: self.wall() - v for k, v in got.items()}

    def age(self, peer: str = PEER) -> float:
        return self.ages()[peer]

    def run(self, seconds: float) -> None:
        self.clock.shift(seconds=seconds)


@pytest.fixture
def k():
    return Kernel()


def test_without_a_step_a_moment_is_itself(k):
    k.shake()
    k.run(40)
    assert k.past.mend(LINK, {PEER: k.raw[PEER], OTHER: None}, k.past.began()) == {PEER: k.raw[PEER]}
    k.raw[PEER] -= 5000                                   # давний момент при стоящих часах не сомнителен
    assert k.age() == 5040 and k.past.moved() == 0


@pytest.mark.parametrize("step", [600, HOUR, -600, -HOUR])
def test_a_step_leaves_the_age_and_the_age_goes_on(k, step):
    k.shake()
    k.run(50)
    assert k.age() == 50
    k.clock.turn(step)
    assert k.age() == 50 and k.past.moved() == step
    for _ in range(80):                                   # часы проходят и прежний миг рукопожатия, и миг перевода
        k.run(60)
        k.ages()
    assert k.age() == 50 + 80 * 60
    k.shake()
    k.run(7)
    assert k.age() == 7


@pytest.mark.parametrize("step", [600, HOUR, -600, -HOUR])
def test_a_handshake_between_the_last_read_and_the_step_is_placed_before_it(k, step):
    k.shake()
    k.ages()
    k.run(20)
    k.shake()
    k.run(10)
    k.clock.turn(step)
    k.run(5)
    assert k.age() == 15


@pytest.mark.parametrize("step", [600, -600])
def test_a_handshake_after_the_step_is_taken_as_it_is(k, step):
    k.shake()
    k.ages()
    k.run(10)
    k.clock.turn(step)
    k.run(3)
    k.shake()
    k.run(12)
    assert k.age() == 12


@pytest.mark.parametrize("steps", [(600, HOUR), (-600, -HOUR), (HOUR, -600), (-HOUR, 600), (600, -600)])
def test_two_steps_in_a_row_add_up(k, steps):
    k.shake()
    k.ages()
    for step in steps:
        k.run(15)
        k.clock.turn(step)
        assert k.age() >= 15
    assert k.age() == 30 and k.past.moved() == sum(steps)


def test_a_peer_first_read_after_the_step_is_mended_too(k):
    k.run(100)
    k.past.moved()
    k.shake()
    k.run(30)
    k.clock.turn(HOUR)
    assert k.age() == 30


@pytest.mark.parametrize("steps", [(-HOUR, HOUR), (HOUR, -HOUR)])
def test_a_handshake_between_two_unseen_steps_is_never_from_the_future(k, steps):
    """Часы перевели и вернули между двумя чтениями: перевода не видно, а рукопожатие отмечено чужим часом."""
    k.run(5)
    k.shake()
    k.ages()
    k.run(10)
    k.clock.turn(steps[0])
    k.run(5)
    k.shake()
    k.run(5)
    k.clock.turn(steps[1])
    k.run(10)
    if steps[0] > 0:                                      # из будущего: не позже этого чтения
        assert k.age() == 0
        k.run(200)
        assert k.age() == 200, "поправленный момент не стареет"
    else:                                                 # переводов не видно, момент — просто давний
        assert k.age() == HOUR + 15


def test_a_new_handshake_is_never_older_than_the_last_read_once_a_step_is_seen(k):
    """Между чтениями часы ушли назад, вернулись и ушли вперёд: рукопожатие отмечено часом, о котором не узнать."""
    k.run(5)
    k.shake()
    k.ages()
    k.run(10)
    k.clock.turn(-HOUR)
    k.shake()
    k.clock.turn(HOUR)
    k.run(10)
    k.clock.turn(600)
    assert k.age() == 0


def test_a_moment_from_the_future_at_the_start_counts_from_the_first_read(k):
    """Часы перевели назад до старта процесса: сколько прошло — не узнать, но не дольше одного срока свежести."""
    k.raw[PEER] = int(k.wall()) + HOUR
    assert k.age() == 0
    k.run(181)
    assert k.age() == 181


def test_a_second_ahead_is_not_the_future(k):
    k.raw[PEER] = int(k.wall() + SLACK_S - 1)
    assert k.past.mend(LINK, k.raw, k.past.began()) == {PEER: k.raw[PEER]}


def test_a_read_begun_earlier_does_not_spoil_the_memory_of_a_later_one(k):
    k.shake()
    old, began = dict(k.raw), k.past.began()
    k.run(5)
    k.shake()
    k.run(5)
    assert k.age() == 5
    k.clock.turn(-HOUR)
    late = k.past.mend(LINK, old, began)                  # ответ, застрявший в пути
    assert k.wall() - late[PEER] == 10
    k.run(HOUR + 20)
    assert k.age() == HOUR + 25, "запоздавший ответ стёр память: давний момент сошёл за свежий"


def test_peers_are_mended_apart_and_the_gone_are_forgotten(k):
    k.shake(PEER)
    k.run(100)
    k.shake(OTHER)
    k.ages()
    k.clock.turn(HOUR)
    assert k.ages() == {PEER: 100, OTHER: 0}
    del k.raw[OTHER]
    k.ages()
    assert list(k.past._groups[LINK].seen) == [PEER]


def test_many_steps_keep_a_remembered_moment_and_bounded_memory(k):
    k.shake()
    k.ages()
    for n in range(3 * ERAS):
        k.run(10)
        k.clock.turn(100 if n % 3 else -500)
        k.past.moved()
    assert k.age() == 30 * ERAS and len(k.past._eras) == ERAS
