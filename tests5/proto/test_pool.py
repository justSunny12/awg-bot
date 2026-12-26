"""Несколько соединений к одному соседу (proto/transport/pool.py).

Цена ошибки: соединений больше предела — доля потоков класса у core
исчерпана, и терминалу с повторами места нет; одно соединение на всех —
долгое применение держит каждое чтение. Соединение, не вернувшееся после
отказа, — пул тает до нуля, и любой вызов ждёт свой срок и получает `busy`.
Ожидание места без срока — поток домена висит.
"""
import threading
import time

import pytest

from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.pool import Pool

pytestmark = pytest.mark.unit


class _Conn:
    """Соединение: отвечает своим номером; `hold` — держать вызов до события."""

    def __init__(self, n, log):
        self.n = n
        self.log = log
        self.hold = None
        self.fail = None

    @property
    def via(self):
        return "core"

    def call(self, method, params=None, *, actor=None, idem=None, dl=None, fds=()):
        self.log.append((self.n, method, dl))
        if self.hold is not None:
            self.hold.wait(5)
        if self.fail is not None:
            raise self.fail
        return self.n, []


class _Maker:
    def __init__(self):
        self.made = []
        self.log = []
        self.hold = None
        self.lock = threading.Lock()

    def __call__(self):
        with self.lock:
            c = _Conn(len(self.made) + 1, self.log)
            c.hold = self.hold
            self.made.append(c)
            return c


@pytest.mark.parametrize("size", [0, -1])
def test_size_below_one_is_value_error(size):
    with pytest.raises(ValueError):
        Pool(_Maker(), size, via="core")


def test_connections_are_made_lazily():
    make = _Maker()
    pool = Pool(make, 4, via="core")
    assert make.made == [], "соединение заведено без вызова"
    assert pool.call("x.y") == (1, [])
    assert len(make.made) == 1
    assert pool.via == "core"


def test_sequential_calls_reuse_one_connection():
    make = _Maker()
    pool = Pool(make, 4, via="core")
    for _ in range(10):
        assert pool.call("x.y")[0] == 1
    assert len(make.made) == 1, f"последовательные вызовы завели {len(make.made)} соединений"


def _parallel(pool, n):
    out, errors = {}, []

    def one(i):
        try:
            out[i] = pool.call("x.y", dl=5000)[0]
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    ts = [threading.Thread(target=one, args=(i,), daemon=True) for i in range(n)]
    for t in ts:
        t.start()
    return ts, out, errors


def _wait(cond, deadline=5.0):
    end = time.monotonic() + deadline
    while not cond():
        assert time.monotonic() < end, "условие не наступило в срок"
        time.sleep(0.005)


def test_parallel_calls_go_over_different_connections_up_to_size():
    """Пять одновременных вызовов при пределе 3: три соединения, по одному
    вызову на каждом; двое ждут и проходят по вернувшимся."""
    make = _Maker()
    make.hold = threading.Event()
    pool = Pool(make, 3, via="core")
    ts, out, errors = _parallel(pool, 5)
    _wait(lambda: len(make.log) == 3)
    time.sleep(0.05)
    assert len(make.made) == 3 and len(make.log) == 3, f"соединений сверх предела: {len(make.made)}"
    assert sorted(n for n, _, _ in make.log) == [1, 2, 3], "два вызова на одном соединении разом"
    make.hold.set()
    for t in ts:
        t.join(5)
    assert not any(t.is_alive() for t in ts) and errors == [], errors
    assert len(make.made) == 3 and len(out) == 5 and set(out.values()) == {1, 2, 3}, out


def test_free_connection_is_the_last_returned():
    """Вернулось последним — берут первым: простоявшие соединения лежат на
    дне, и у живого меньше шансов оказаться оборванным соседом."""
    log = []
    conns = [_Conn(1, log), _Conn(2, log)]
    gates = [threading.Event(), threading.Event()]
    conns[0].hold, conns[1].hold = gates
    made = iter(conns)
    pool = Pool(lambda: next(made), 2, via="core")
    ts, out, errors = _parallel(pool, 2)
    _wait(lambda: len(log) == 2)
    gates[1].set()                                    # второе вернулось первым
    _wait(lambda: len(out) == 1)
    gates[0].set()                                    # первое — последним
    for t in ts:
        t.join(5)
    assert errors == [] and not any(t.is_alive() for t in ts), errors
    conns[0].hold = conns[1].hold = None
    assert pool.call("x.y")[0] == 1, "взято не последнее вернувшееся"


def test_all_busy_waits_within_the_deadline_then_busy():
    make = _Maker()
    make.hold = threading.Event()
    pool = Pool(make, 1, via="core")
    ts, _, _ = _parallel(pool, 1)
    _wait(lambda: len(make.log) == 1)
    t0 = time.monotonic()
    with pytest.raises(RemoteError) as ei:
        pool.call("fw.drop_get", dl=150)
    waited = time.monotonic() - t0
    make.hold.set()
    for t in ts:
        t.join(5)
    assert (ei.value.name, ei.value.data, ei.value.via) == ("busy", {"op": "fw.drop_get", "why": "pool"}, "core")
    assert 0.1 <= waited < 2.0, f"ждал {waited:.2f} с при сроке 0,15"
    assert len(make.made) == 1


def test_waiting_call_gets_the_connection_when_it_returns():
    make = _Maker()
    make.hold = threading.Event()
    pool = Pool(make, 1, via="core")
    ts, _, _ = _parallel(pool, 1)
    _wait(lambda: len(make.log) == 1)
    threading.Timer(0.1, make.hold.set).start()
    assert pool.call("x.y", dl=3000)[0] == 1
    for t in ts:
        t.join(5)


def test_connection_returns_to_the_pool_after_a_refusal():
    """Отказ вызова не уносит соединение: пул из одного после десяти отказов
    отвечает сразу по тому же соединению."""
    make = _Maker()
    pool = Pool(make, 1, via="core")
    pool.call("x.y")
    make.made[0].fail = RemoteError("failed", {"why": "x"}, via="core")
    for _ in range(10):
        with pytest.raises(RemoteError) as ei:
            pool.call("x.y", dl=200)
        assert ei.value.name == "failed", "место в пуле не вернулось после отказа"
    make.made[0].fail = None
    assert pool.call("x.y", dl=200)[0] == 1
    assert len(make.made) == 1


def test_failing_make_does_not_leak_a_slot():
    """Соединение не завелось (исключение сборки): место в пуле освобождается."""
    calls = []

    def make():
        calls.append(1)
        if len(calls) == 1:
            raise OSError("нет сокета")
        return _Conn(len(calls), [])

    pool = Pool(make, 1, via="core")
    with pytest.raises(OSError):
        pool.call("x.y", dl=200)
    assert pool.call("x.y", dl=200)[0] == 2


def test_remaining_deadline_goes_inside():
    make = _Maker()
    pool = Pool(make, 1, via="core")
    pool.call("x.y", dl=3000)
    pool.call("x.y")
    dls = [dl for _, _, dl in make.log]
    assert 2900 <= dls[0] <= 3000, dls
    assert 4900 <= dls[1] <= 5000, f"без срока внутрь ушёл не потолок по умолчанию: {dls}"
