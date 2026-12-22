"""Вызовы, разом ждущие соседа, который перезапускается (`proto/transport/patient.py`): пробу делает один, остальные
судят по её исходу.

Цена ошибки: служба хоста вернулась за 5 с, пробу делает один вызов, а второй, ждавший вместе с ним, получает
`absent` — действие, которое прошло бы, показано отказом, а исход начатого — неизвестным.

Часы подставные. Порядок держат события: вызов читает часы под замком стороны, поэтому прочёл второй раз — значит,
до его решения (ждать или отказать) чужая проба исхода не отметит.
"""
from __future__ import annotations

import threading

import pytest

from awgbot.common import timeouts
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.patient import Answers, Patient

pytestmark = pytest.mark.unit

LONG = 60_000
HANG = 30.0                                              # с — предохранитель от зависшего теста, не ожидание
OK = ["ok"], []


def gone(why: str = "connect") -> RemoteError:
    return RemoteError("unavailable", {"why": why}, via="core")


class Clock:
    def __init__(self) -> None:
        self.t = 0.0
        self._reads: dict[str, int] = {}
        self._awaited: dict[tuple[str, int], threading.Event] = {}

    def read_by(self, name: str, n: int) -> threading.Event:
        """Событие: поток `name` читает часы в `n`-й раз."""
        return self._awaited.setdefault((name, n), threading.Event())

    def now(self) -> float:
        name = threading.current_thread().name
        n = self._reads[name] = self._reads.get(name, 0) + 1
        if (name, n) in self._awaited:
            self._awaited[name, n].set()
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s


class Neighbour:
    """Сосед: `says[операция]` — ответы по очереди (последний — на все следующие); `held` — операция, чей вызов
    висит, пока тест не отпустит."""

    def __init__(self) -> None:
        self.via = "core"
        self.says: dict[str, list[object]] = {}
        self.calls: list[str] = []
        self.held = ""
        self.entered, self.release = threading.Event(), threading.Event()

    def call(self, method, params=None, *, actor=None, idem=None, dl=None, fds=()):
        self.calls.append(method)
        if method == self.held:
            self.entered.set()
            assert self.release.wait(HANG * 2)           # дольше предохранителя ждущих: их он разбудить не должен
        says = self.says.get(method, [gone()])
        got = says.pop(0) if len(says) > 1 else says[0]
        if isinstance(got, BaseException):
            raise got
        return got


class Call(threading.Thread):
    def __init__(self, side: Patient, method: str, dl: int = LONG) -> None:
        super().__init__(name=method, daemon=True)
        self._side, self._dl = side, dl
        self.got: object = None

    def run(self) -> None:
        try:
            self.got = self._side.call(self.name, dl=self._dl)
        except RemoteError as e:
            self.got = e.data.get("why", e.name)
        except RuntimeError as e:
            self.got = e

    def result(self) -> object:
        self.join(HANG)
        assert not self.is_alive(), "вызов завис"
        return self.got


class Rig:
    def __init__(self) -> None:
        self.clock, self.near = Clock(), Neighbour()
        self.answers = Answers()
        self.side = Patient(self.near, clock=self.clock.now, sleep=self.clock.sleep, answers=self.answers)

    def miss(self, at: float) -> None:
        """Вызов, которому ждать следующей пробы некогда, не застал соседа."""
        self.clock.t = at
        with pytest.raises(RemoteError):
            self.side.call("miss", dl=1)

    def probe(self, at: float) -> Call:
        """Начать пробу вызовом `first`, который висит у соседа, пока тест не отпустит."""
        self.clock.t, self.near.held = at, "first"
        call = Call(self.side, "first")
        call.start()
        assert self.near.entered.wait(HANG)
        return call

    def second(self, dl: int = LONG) -> Call:
        """Второй вызов — дошедший до решения, ждать ли."""
        judging = self.clock.read_by("second", 2)        # начало вызова, решение
        call = Call(self.side, "second", dl)
        call.start()
        assert judging.wait(HANG)
        return call


@pytest.fixture
def rig():
    r = Rig()
    yield r
    r.near.release.set()


@pytest.fixture
def last(rig) -> Call:
    """Идёт последняя проба окна: соседа нет 8 с, следующая — уже за `LOCAL_RIDE`."""
    rig.miss(0.0)
    rig.miss(4.0)
    assert 8.0 < timeouts.LOCAL_RIDE < 16.0
    return rig.probe(8.0)


@pytest.fixture
def no_second_look(last, monkeypatch) -> None:
    """Своей пробы ждущий уже не сделает: разбудить его может только исход чужой или свой срок."""
    monkeypatch.setattr(timeouts, "LOCAL_RETRY_FIRST", HANG * 10)


def test_who_waits_with_the_prober_gets_the_answer_too(rig, last, no_second_look):
    rig.near.says = {"first": [OK], "second": [OK]}
    second = rig.second()
    rig.near.release.set()
    assert (last.result(), second.result()) == (OK, OK), "сосед ответил на пробу, а ждавшему её вызову — отказ"


def test_a_failed_probe_is_the_answer_for_all_who_waited(rig, last):
    second = rig.second()
    rig.near.release.set()
    assert (last.result(), second.result()) == ("absent", "absent")
    assert "second" not in rig.near.calls, "проба не застала соседа, а ждавший её пошёл к нему сам"


@pytest.mark.parametrize("end", [RemoteError("timeout", {}, via="core"), RemoteError("busy", {"why": "pool"}, via="core"),
                                 gone("io"), RuntimeError("DUMMY")])
def test_a_probe_that_says_nothing_holds_nobody(rig, last, end):
    """Исход пробы ничего не сказал о соседе: ждавший не висит, а следующая проба идёт в свой срок."""
    rig.near.says = {"first": [end], "third": [OK]}
    second = rig.second()
    rig.near.release.set()
    last.result()
    assert second.result() == "absent"
    rig.clock.t = 16.0
    assert rig.side.call("third") == OK


def test_a_long_piece_of_work_is_not_waited_for(rig, last):
    """Проба — долгая работа вернувшегося соседа: прошла секунда без отказа — второй вызов идёт сам."""
    rig.near.says = {"first": [OK], "second": [OK], "third": [OK]}
    rig.clock.t = 8.0 + timeouts.LOCAL_RETRY_FIRST
    assert rig.second().result() == OK
    assert last.is_alive()
    assert rig.side.call("third") == OK, "сосед ответил, а вызов всё ещё судит по висящей пробе"


def test_an_answer_to_the_other_side_ends_the_wait_for_a_probe(rig, last):
    """Сосед ответил другой стороне клиента, а проба этой ещё висит: судить по ней уже незачем."""
    rig.near.says = {"second": [OK]}
    rig.answers.add()
    assert rig.second().result() == OK and last.is_alive()
    assert rig.side.call("second") == OK


def test_the_end_of_an_old_probe_does_not_end_the_new_one(rig, last):
    """Первая проба висела дольше секунды и не застала соседа, вторую уже делает другой вызов: ждут её."""
    rig.near.says = {"first": [gone(), OK], "next": [OK], "second": [OK]}
    rig.clock.t = 8.0 + timeouts.LOCAL_RETRY_FIRST
    old, new = rig.near.release, threading.Event()
    rig.near.entered, rig.near.release, rig.near.held = threading.Event(), new, "next"
    following = Call(rig.side, "next")
    following.start()
    assert rig.near.entered.wait(HANG)
    again = rig.clock.read_by("first", 5)                # начало, решение, срок пробы, отметка пропажи, новое решение
    old.set()
    assert again.wait(HANG)
    second = rig.second()
    new.set()
    assert [c.result() for c in (last, following, second)] == [OK, OK, OK]


def test_the_wait_for_a_probe_stays_within_the_limit_of_the_call(rig, last, no_second_look):
    second = rig.second(dl=10)
    rig.clock.t += 0.01
    assert second.result() == "absent" and last.is_alive()


def test_when_the_neighbour_is_gone_for_long_nobody_waits_for_a_probe(rig):
    rig.miss(0.0)
    first = rig.probe(100.0)
    assert rig.second().result() == "absent" and first.is_alive()


def test_a_stale_connection_does_not_cost_the_prober_its_turn(rig):
    """Проба досталась простоявшему соединению: запрос не ушёл — тот же вызов повторяет его сразу."""
    rig.miss(0.0)
    rig.miss(4.0)
    rig.clock.t = 8.0
    rig.near.says = {"stale": [gone("unsent"), OK]}
    assert rig.side.call("stale") == OK
    assert rig.clock.t == 8.0


def test_a_request_unsent_twice_is_an_absence(rig):
    rig.near.says = {"stale": [gone("unsent")]}
    with pytest.raises(RemoteError) as e:
        rig.side.call("stale", dl=1)
    assert e.value.data["why"] == "absent" and rig.near.calls == ["stale", "stale"]
