"""Долгая задача `peers.watch` на пропавшей службе хоста: поток интерфейса пережидает пропажу с паузой до `stop`,
задача не падает; отказ живой службы хоста по-прежнему уходит планировщику; отказ после `stop` — не сбой. Отказ
«интерфейса не знаю» (конфиг заменяют, а служба хоста его ещё не видела) пережидается так же; ответ по интерфейсу,
выбывшему за время ожидания, не разбирается.

Цена ошибки: перезапуск службы хоста роняет задачу — в журнале агента сбой там, где сосед просто перезапускался,
а на остановке процесса отказ прерванного чтения выглядит падением задачи; либо, наоборот, настоящий отказ живой
службы хоста глушится и правка конфига руками больше не замечается без следа в журнале.
"""
from __future__ import annotations

import logging
import threading
from types import SimpleNamespace

import pytest

from awgbot.agent.kernel.host.errors import GONE, HostRefusal, HostRefused
from awgbot.agent.peers import watch as watch_mod
from awgbot.agent.peers.watch import Watcher

MAIN = "awg0"


def _refused(why: str, code: str = "unavailable") -> HostRefused:
    return HostRefused(HostRefusal(op="iface.conf_wait", code=code, why=why))  # type: ignore[arg-type]


class Stop(threading.Event):
    """Сигнал остановки, чья пауза не ждёт часов: длительность пауз запоминается, ответ — поставлен ли сигнал."""

    def __init__(self) -> None:
        super().__init__()
        self.pauses: list[float] = []

    def wait(self, timeout: float | None = None) -> bool:
        self.pauses.append(float(timeout or 0))
        return self.is_set()


class Host:
    """`conf_wait` по сценарию: исключение — отказ, строка — отметка ответа, функция — сначала обстановка, потом
    её ответ; сценарий кончился — остановка и тишина."""

    def __init__(self, stop: threading.Event, *script: object) -> None:
        self._stop = stop
        self._script = list(script)
        self.calls = 0

    def conf_wait(self, iface: str, seen: str | None, seconds: int) -> object:
        self.calls += 1
        if not self._script:
            self._stop.set()
            return SimpleNamespace(rev=seen or "DUMMY-r0", foreign=False, known=True, left=None)
        got = self._script.pop(0)
        if callable(got):
            got = got()
        if isinstance(got, BaseException):
            raise got
        if isinstance(got, SimpleNamespace):
            return got
        return SimpleNamespace(rev=got, foreign=False, known=True, left=None)


class Lanes:
    """Обслуживаемые интерфейсы: основной, пока тест его не снял."""

    def __init__(self) -> None:
        self.names = [MAIN]

    def served(self) -> list[SimpleNamespace]:
        return [SimpleNamespace(name=n) for n in self.names]

    def forget(self, name: str) -> None:
        pass


def _watcher(host: object, lanes: Lanes | None = None, sweeps: list | None = None) -> Watcher:
    sweeper = SimpleNamespace(pending=lambda: False,
                              sweep=lambda noted=None: sweeps.append(noted) if sweeps is not None else None)
    return Watcher(lanes=lanes or Lanes(), host=host, sweeper=sweeper, store=None, events=None)  # type: ignore[arg-type]


def _run(watcher: Watcher, stop: threading.Event) -> None:
    """Задача до остановки и все её потоки интерфейсов до конца: разбор последнего ответа виден тесту."""
    watcher.run(stop)
    for t in threading.enumerate():
        if t.name.startswith("peers.watch:"):
            t.join(timeout=10)


@pytest.fixture(autouse=True)
def _no_shift(monkeypatch):
    monkeypatch.setattr(watch_mod.random, "uniform", lambda a, b: 1.0)


@pytest.mark.parametrize("why", sorted(GONE))
def test_a_lost_host_service_is_waited_out_with_the_doubling_pause_and_the_task_does_not_fail(caplog, why):
    stop = Stop()
    host = Host(stop, _refused(why), _refused(why), _refused(why), "DUMMY-r1")
    with caplog.at_level(logging.INFO, logger="awgbot.peers"):
        _watcher(host).run(stop)                                # не падает: пропажа пережита
    assert stop.pauses[:3] == [1.0, 2.0, 4.0], "пауза пережидания — не прежняя череда перезапуска"
    assert host.calls == 5, "после пропажи чтение не возобновлено"
    records = [r for r in caplog.records if r.name == "awgbot.peers"]
    assert len([r for r in records if r.levelno == logging.WARNING]) == 1, "пропажа сказана не одной строкой"
    assert len([r for r in records if r.levelno == logging.INFO]) == 1, "возврат службы хоста не сказан один раз"
    assert not [r for r in records if r.exc_info], "пропажа службы хоста сказана сбоем с трассой"


def test_an_answer_returns_the_pause_to_the_lowest_and_a_new_absence_is_said_again(caplog):
    stop = Stop()
    host = Host(stop, _refused("connect"), _refused("connect"), "DUMMY-r1", _refused("io"))
    with caplog.at_level(logging.INFO, logger="awgbot.peers"):
        _watcher(host).run(stop)
    assert stop.pauses[:3] == [1.0, 2.0, 1.0], "после ответа пауза не вернулась к нижней"
    warned = [r for r in caplog.records if r.name == "awgbot.peers" and r.levelno == logging.WARNING]
    assert len(warned) == 2, "новая пропажа после ответа не сказана"


@pytest.mark.parametrize("code,why", [("unavailable", "internal"), ("unavailable", "version"),
                                      ("unavailable", "frame"), ("failed", "read"), ("busy", ""),
                                      ("invalid", "shape"), ("failed", "unknown")])
def test_a_refusal_of_a_live_host_service_still_goes_to_the_scheduler(code, why):
    stop = Stop()
    with pytest.raises(HostRefused) as got:
        _watcher(Host(stop, _refused(why, code))).run(stop)
    assert (got.value.refusal.code, got.value.refusal.why) == (code, why)
    assert stop.pauses == [], "отказ живой службы хоста пережидается как пропажа"


@pytest.mark.parametrize("code,why", [("unavailable", "closed"), ("unavailable", "internal")])
def test_a_refusal_that_came_after_the_stop_is_no_failure(code, why):
    stop = Stop()

    def stopped_then_refused() -> HostRefused:
        stop.set()                                              # остановка оборвала длинное чтение
        return _refused(why, code)
    _watcher(Host(stop, stopped_then_refused)).run(stop)


def test_on_a_down_host_the_stop_ends_the_task_after_the_absence_arrived_first():
    """Порядок, который даёт нагрузка: отказ пропавшей службы хоста приходит раньше остановки. Тест ставит его
    фактом — остановка идёт, только когда поток интерфейса уже пережидает пропажу."""
    waiting = threading.Event()

    class Waiting(threading.Event):
        def wait(self, timeout: float | None = None) -> bool:
            if threading.current_thread().name.startswith("peers.watch:"):
                waiting.set()
            return super().wait(timeout)

    stop = Waiting()

    class Down:
        def conf_wait(self, iface: str, seen: str | None, seconds: int) -> object:
            raise _refused("connect")

    errors: list[BaseException] = []

    def body() -> None:
        try:
            _watcher(Down()).run(stop)
        except BaseException as e:                              # noqa: BLE001 — задача не вправе падать
            errors.append(e)
    task = threading.Thread(target=body, daemon=True)
    task.start()
    assert waiting.wait(timeout=10), "поток интерфейса не дошёл до паузы пережидания"
    stop.set()
    task.join(timeout=10)
    assert not task.is_alive(), "задача не остановилась по сигналу"
    assert errors == [], f"задача на лежащей службе хоста упала: {errors}"


def _unknown() -> HostRefused:
    return _refused("unknown", "invalid")


def test_a_single_unknown_interface_is_waited_out_silently(caplog):
    """Миг замены конфига удалением и записью при первом взгляде: служба хоста ещё не видела файла и
    честно не знает интерфейса — через секунду чтение проходит. Ни строки, ни трассы, ни падения."""
    stop = Stop()
    host = Host(stop, _unknown(), "DUMMY-r1")
    with caplog.at_level(logging.INFO, logger="awgbot.peers"):
        _watcher(host).run(stop)
    assert stop.pauses[:1] == [1.0], "отказ «интерфейса не знаю» не пережидается нижней паузой"
    assert host.calls == 3, "после отказа чтение не возобновлено"
    assert [r for r in caplog.records if r.name == "awgbot.peers"] == [], "одиночный отказ сказан строкой"


def test_unknown_in_a_row_is_said_once_from_the_second_and_its_end_once(caplog):
    stop = Stop()
    host = Host(stop, _unknown(), _unknown(), _unknown(), "DUMMY-r1")
    with caplog.at_level(logging.INFO, logger="awgbot.peers"):
        _watcher(host).run(stop)
    assert stop.pauses[:3] == [1.0, 2.0, 4.0], "пауза пережидания — не прежняя череда перезапуска"
    records = [r for r in caplog.records if r.name == "awgbot.peers"]
    assert len([r for r in records if r.levelno == logging.WARNING]) == 1, "отказы подряд сказаны не одной строкой"
    assert len([r for r in records if r.levelno == logging.INFO]) == 1, "конфиг на месте не сказан один раз"
    assert not [r for r in records if r.exc_info], "отказ «интерфейса не знаю» сказан сбоем с трассой"


def test_an_answer_for_an_interface_that_left_during_the_wait_is_not_taken():
    """Окно переезда погашено, пока шло длинное чтение: ответ по нему («файла нет», правка) — не правка
    руками; сверки нет, поток кончается."""
    stop = Stop()
    lanes = Lanes()
    sweeps: list = []

    def left_then(got: object):
        def go() -> object:
            lanes.names = []
            stop.set()
            return got
        return go
    host = Host(stop, left_then(SimpleNamespace(rev="DUMMY-r2", foreign=True, known=True, left=None)))
    _run(_watcher(host, lanes, sweeps), stop)
    assert sweeps == [], "ответ по выбывшему интерфейсу разобран сверкой"
