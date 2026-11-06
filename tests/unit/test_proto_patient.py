"""Пережидание отсутствия соседа (proto/transport/patient.py).

Часы и сон подставные: время идёт только во сне вызова, и тест видит, сколько
и когда вызов ждал.

Цена ошибки: вызов агента к core, пришедший в секунды его перезапуска
(обновление), падает — блокировка не наложена, сверка отложена до следующего
такта. Повтор того, что сосед мог исполнить (`timeout`, обрыв после
отправки), — действие дважды. Пробы без отступа долбят сокет; когда соседа нет
долго, каждый вызов ждал бы свой срок целиком — потоки домена стоят в очереди
к мёртвому сокету вместо быстрого отказа.
"""
import threading
import time

import pytest

from awgbot.common import timeouts
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.patient import Patient

pytestmark = pytest.mark.unit


def _connect():
    return RemoteError("unavailable", {"why": "connect", "os": "No such file or directory"}, via="core")


def _unsent():
    return RemoteError("unavailable", {"op": "fw.drop_put", "why": "unsent", "os": "Broken pipe"}, via="core")


class _Clock:
    def __init__(self):
        self.now = 0.0
        self.slept = []

    def __call__(self):
        return self.now

    def sleep(self, s):
        assert s > 0, f"сон на {s}"
        self.slept.append(round(s, 3))
        self.now += s


class _Inner:
    """Сосед по сценарию: каждый вызов берёт следующий исход (исключение —
    поднимается, иное — ответ); сценарий кончился — отвечает «ok»."""

    def __init__(self, clock, *script, via="core"):
        self.clock = clock
        self.script = list(script)
        self.seen = []                           # (метод, dl, время)
        self._via = via

    @property
    def via(self):
        return self._via

    def call(self, method, params=None, *, actor=None, idem=None, dl=None, fds=()):
        self.seen.append((method, dl, self.clock.now))
        if self.script:
            out = self.script.pop(0)
            if isinstance(out, BaseException):
                raise out
            return out, []
        return "ok", []


def _patient(*script, via="core"):
    clock = _Clock()
    inner = _Inner(clock, *script, via=via)
    return Patient(inner, clock=clock, sleep=clock.sleep), inner, clock


def test_retry_constants():
    """Отступ от секунды до десяти и окно ожидания — десять секунд: шапка
    модуля и тесты ниже на них опираются."""
    assert (timeouts.LOCAL_RETRY_FIRST, timeouts.LOCAL_RETRY_LAST, timeouts.LOCAL_RIDE) == (1.0, 10.0, 10.0)


# ── норма ────────────────────────────────────────────────────────────────────
def test_success_passes_through_without_waiting():
    p, inner, clock = _patient("answer")
    assert p.call("fw.drop_get", {"a": 1}, dl=3000) == ("answer", [])
    assert clock.slept == [] and len(inner.seen) == 1


def test_via_is_the_inner_callers():
    p, _, _ = _patient(via="agent")
    assert p.via == "agent"


def test_absent_refusal_names_the_inner_via_and_the_method():
    p, _, _ = _patient(*[_connect()] * 10, via="agent")
    with pytest.raises(RemoteError) as ei:
        p.call("fw.drop_put", dl=60000)
    assert (ei.value.name, ei.value.data, ei.value.via) == ("unavailable", {"op": "fw.drop_put", "why": "absent"},
                                                            "agent"), ei.value


# ── что повторяется ──────────────────────────────────────────────────────────
def test_connect_refusals_are_retried_with_growing_backoff():
    """Соседа нет три пробы — вызов ждёт 1, 1, 2 с и получает ответ."""
    p, inner, clock = _patient(_connect(), _connect(), _connect())
    assert p.call("fw.drop_get", dl=60000) == ("ok", [])
    assert clock.slept == [1.0, 1.0, 2.0], clock.slept
    assert [t for _, _, t in inner.seen] == [0.0, 1.0, 2.0, 4.0], inner.seen


def test_backoff_sequence_inside_the_ride_window_then_absent():
    """Отступы 1, 1, 2, 4: следующая проба (через 8 с, на 16-й секунде) уже за
    окном в 10 с от первого отказа — вызов отказывает `absent`, не дожидаясь."""
    p, inner, clock = _patient(*[_connect()] * 20)
    with pytest.raises(RemoteError) as ei:
        p.call("fw.drop_get", dl=120000)
    assert ei.value.data.get("why") == "absent", ei.value
    assert clock.slept == [1.0, 1.0, 2.0, 4.0], clock.slept
    assert len(inner.seen) == 5, inner.seen
    assert sum(clock.slept) <= timeouts.LOCAL_RIDE


def test_backoff_never_exceeds_the_last_step():
    """Соседа нет давно: пробы раз в 10 с, не реже, и каждая — один вызов."""
    p, inner, clock = _patient(*[_connect()] * 50)
    with pytest.raises(RemoteError):
        p.call("x.y", dl=120000)
    probes = []
    for _ in range(60):
        clock.now += 0.5
        n = len(inner.seen)
        with pytest.raises(RemoteError):
            p.call("x.y", dl=120000)
        if len(inner.seen) > n:
            probes.append(clock.now)
    gaps = [round(b - a, 3) for a, b in zip(probes, probes[1:])]
    assert gaps and all(g == timeouts.LOCAL_RETRY_LAST for g in gaps), (probes, gaps)


def test_first_unsent_is_retried_at_once_without_waiting():
    """Простоявшее соединение после перезапуска соседа: запрос не ушёл —
    повтор сразу, по новому соединению, без отступа."""
    p, inner, clock = _patient(_unsent())
    assert p.call("fw.drop_put", dl=5000) == ("ok", [])
    assert clock.slept == [] and len(inner.seen) == 2, (clock.slept, inner.seen)


def test_second_unsent_in_a_row_waits_the_first_step():
    p, inner, clock = _patient(_unsent(), _unsent())
    assert p.call("fw.drop_put", dl=5000) == ("ok", [])
    assert clock.slept == [1.0], clock.slept
    assert len(inner.seen) == 3


def test_forgiven_unsent_does_not_mark_the_neighbour_absent():
    """Первый `unsent` прощён без отметки «соседа нет»: отказ соединения через
    5 с начинает отсчёт заново — отступ 1 с, а не 5."""
    p, inner, clock = _patient(_unsent(), RemoteError("timeout", {"op": "x"}, via="core"))
    with pytest.raises(RemoteError) as ei:
        p.call("x.y", dl=5000)
    assert ei.value.name == "timeout"
    clock.now = 5.0
    inner.script = [_connect()]
    assert p.call("x.y", dl=60000) == ("ok", [])
    assert clock.slept == [1.0], f"прощённый unsent отметил отсутствие соседа: {clock.slept}"


def test_each_call_gets_its_own_forgiven_unsent():
    p, inner, clock = _patient(_unsent(), "a", _unsent(), "b")
    assert p.call("x.y", dl=5000)[0] == "a"
    assert p.call("x.y", dl=5000)[0] == "b"
    assert clock.slept == []


@pytest.mark.parametrize("error", [
    RemoteError("timeout", {"op": "x.y", "why": "io"}, via="core"),
    RemoteError("unavailable", {"op": "x.y", "why": "io", "os": "EOF"}, via="core"),
    RemoteError("unavailable", {"op": "x.y"}, via="core"),
    RemoteError("failed", {"why": "connect"}, via="core"),
])
def test_unknown_outcome_is_not_retried(error):
    """Исход неизвестен (сосед мог исполнить) — отказ наружу как есть, ровно
    одна попытка: повтор действия — действие дважды."""
    p, inner, clock = _patient(error)
    with pytest.raises(RemoteError) as ei:
        p.call("x.y", dl=5000)
    assert ei.value is error
    assert len(inner.seen) == 1 and clock.slept == [], inner.seen


@pytest.mark.parametrize("error", [
    RemoteError("timeout", {"op": "x.y", "why": "io"}, via="core"),
    RemoteError("unavailable", {"op": "x.y", "why": "io"}, via="core"),
])
def test_unknown_outcome_does_not_change_the_state(error):
    """`timeout` и обрыв после отправки не говорят, есть ли сосед: ни отметки
    «нет» на свежем, ни сброса отметки, когда его нет."""
    p, inner, clock = _patient(error)
    with pytest.raises(RemoteError):
        p.call("x.y", dl=5000)
    inner.script = [_connect()]
    p.call("x.y", dl=60000)
    assert clock.slept == [1.0], f"timeout/io отметил отсутствие соседа: {clock.slept}"
    p, inner, clock = _patient(*[_connect()] * 5)
    with pytest.raises(RemoteError):
        p.call("x.y", dl=120000)                     # окно прошло: соседа нет
    clock.now = 16.0                                 # очередь пробы
    inner.script = [error]
    with pytest.raises(RemoteError) as ei:
        p.call("x.y", dl=5000)
    assert ei.value is error
    n = len(inner.seen)
    with pytest.raises(RemoteError) as ei:
        p.call("x.y", dl=5000)
    assert ei.value.data.get("why") == "absent" and len(inner.seen) == n, \
        "timeout/io сбросил отметку «соседа нет»"


@pytest.mark.parametrize("name", ["invalid", "stale", "denied", "failed", "busy"])
def test_neighbour_refusal_passes_as_is_and_means_present(name):
    """Сосед ответил отказом — он на месте: отказ уходит как есть, а следующий
    вызов идёт сразу, а не получает `absent`."""
    p, inner, clock = _patient(*[_connect()] * 5)
    with pytest.raises(RemoteError):
        p.call("x.y", dl=120000)
    clock.now = 16.0
    refusal = RemoteError(name, {"why": "x"}, via="core")
    inner.script = [refusal]
    with pytest.raises(RemoteError) as ei:
        p.call("x.y", dl=5000)
    assert ei.value is refusal
    assert p.call("x.y", dl=5000) == ("ok", []), "отказ соседа не снял отметку «соседа нет»"
    assert clock.now == 16.0


def _absent_and_due():
    """Соседа нет дольше окна, и подошла очередь пробы: следующий вызов идёт
    внутрь один раз."""
    p, inner, clock = _patient(*[_connect()] * 5)
    with pytest.raises(RemoteError):
        p.call("x.y", dl=120000)
    clock.now = 16.0
    return p, inner, clock


def test_own_pool_busy_does_not_mean_the_neighbour_is_present():
    """`busy{why: pool}` — заняты наши же соединения (пул внутри), сосед тут
    ни при чём: отказ уходит как есть, отметка «соседа нет» остаётся, и
    следующий вызов сразу получает `absent`, не ломясь в сокет. Сбрось его
    `busy{pool}` — потоки домена, стоящие в пуле к зависшему соединению,
    снова ждали бы свой срок целиком у мёртвого сокета."""
    p, inner, clock = _absent_and_due()
    own = RemoteError("busy", {"why": "pool"}, via="core")
    inner.script = [own]
    with pytest.raises(RemoteError) as ei:
        p.call("x.y", dl=5000)
    assert ei.value is own
    n = len(inner.seen)
    with pytest.raises(RemoteError) as ei:
        p.call("x.y", dl=5000)
    assert ei.value.data.get("why") == "absent", f"свой busy{{pool}} снял отметку «соседа нет»: {ei.value}"
    assert len(inner.seen) == n, "после своего busy{pool} вызов пошёл к соседу вне очереди пробы"


def test_own_pool_busy_on_a_fresh_link_does_not_mark_the_neighbour_absent():
    """На свежем соединении свой `busy{pool}` не считается и пропажей соседа:
    следующий вызов идёт сразу, без отступа."""
    p, inner, clock = _patient(RemoteError("busy", {"why": "pool"}, via="core"))
    with pytest.raises(RemoteError):
        p.call("x.y", dl=5000)
    assert p.call("x.y", dl=5000) == ("ok", []) and clock.slept == [], clock.slept


@pytest.mark.parametrize("data", [{}, {"why": "lock"}, {"why": "pool2"}, {"op": "fw.drop_put"}],
                         ids=["no-why", "lock", "pool2", "op-only"])
def test_neighbours_busy_means_present(data):
    """`busy` без `why: pool` — отказ самого соседа (занят ресурс у него): он
    на месте, отметка «соседа нет» снимается, следующий вызов идёт сразу."""
    p, inner, clock = _absent_and_due()
    refusal = RemoteError("busy", data, via="core")
    inner.script = [refusal]
    with pytest.raises(RemoteError) as ei:
        p.call("x.y", dl=5000)
    assert ei.value is refusal
    assert p.call("x.y", dl=5000) == ("ok", []), f"busy соседа {data} не снял отметку «соседа нет»"
    assert clock.now == 16.0


# ── срок и окно ──────────────────────────────────────────────────────────────
def test_waiting_is_bounded_by_the_call_deadline():
    """Срок 1,5 с: одна проба через секунду, следующая не уложилась бы — отказ
    сразу, без сна сверх срока."""
    p, inner, clock = _patient(*[_connect()] * 5)
    with pytest.raises(RemoteError) as ei:
        p.call("x.y", dl=1500)
    assert ei.value.data.get("why") == "absent", ei.value
    assert clock.slept == [1.0] and len(inner.seen) == 2, (clock.slept, inner.seen)


def test_default_deadline_is_the_default_call_ceiling():
    p, inner, clock = _patient(*[_connect()] * 10)
    with pytest.raises(RemoteError):
        p.call("x.y")
    assert sum(clock.slept) < timeouts.LOCAL_CALL, clock.slept


def test_remaining_deadline_goes_inside():
    """Срок — на вызов целиком: после секунды ожидания внутрь уходит на
    секунду меньше."""
    p, inner, clock = _patient(_connect(), _connect())
    p.call("x.y", dl=5000)
    assert [dl for _, dl, _ in inner.seen] == [5000, 4000, 3000], inner.seen


def test_after_the_window_calls_fail_at_once_and_one_call_probes_per_step():
    p, inner, clock = _patient(*[_connect()] * 50)
    with pytest.raises(RemoteError):
        p.call("x.y", dl=120000)
    n = len(inner.seen)
    clock.now = 9.0
    for _ in range(5):
        with pytest.raises(RemoteError) as ei:
            p.call("x.y", dl=120000)
        assert ei.value.data.get("why") == "absent"
    assert len(inner.seen) == n and clock.now == 9.0, "после окна вызов ждал или пробовал"
    clock.now = 16.0
    for _ in range(5):
        with pytest.raises(RemoteError):
            p.call("x.y", dl=120000)
    assert len(inner.seen) == n + 1, f"проб на одну очередь: {len(inner.seen) - n}"
    assert clock.slept == [1.0, 1.0, 2.0, 4.0], clock.slept


def test_success_resets_the_state():
    """Сосед вернулся: следующий отказ соединения — снова с отступа в 1 с, а
    не сразу `absent` и не с прежнего отступа."""
    p, inner, clock = _patient(*[_connect()] * 5)
    with pytest.raises(RemoteError):
        p.call("x.y", dl=120000)
    clock.now = 16.0
    inner.script = []
    assert p.call("x.y", dl=5000) == ("ok", [])
    clock.slept.clear()
    inner.script = [_connect()]
    assert p.call("x.y", dl=5000) == ("ok", [])
    assert clock.slept == [1.0], clock.slept


# ── потоки ───────────────────────────────────────────────────────────────────
def test_many_threads_after_the_window_make_one_probe():
    """Двадцать потоков пришли разом к очереди пробы: пробует один, остальные
    сразу получают `absent`, а не стоят в очереди к мёртвому сокету."""
    clock = _Clock()
    entered, release = threading.Event(), threading.Event()
    probes = []

    class Inner:
        via = "core"

        def call(self, method, params=None, **kw):
            probes.append(clock.now)
            if len(probes) > 5:                       # первые пять — сам вызов, что открыл окно
                entered.set()
                release.wait(5)
            raise _connect()

    p = Patient(Inner(), clock=clock, sleep=clock.sleep)
    with pytest.raises(RemoteError):
        p.call("x.y", dl=120000)
    assert len(probes) == 5
    clock.now = 16.0
    out = []

    def one():
        try:
            p.call("x.y", dl=120000)
        except RemoteError as e:
            out.append(e.data.get("why"))

    ts = [threading.Thread(target=one, daemon=True) for _ in range(20)]
    for t in ts:
        t.start()
    assert entered.wait(5), "никто не пробовал"
    deadline = time.monotonic() + 5
    while len(out) < 19 and time.monotonic() < deadline:
        time.sleep(0.005)
    release.set()
    for t in ts:
        t.join(5)
    assert not any(t.is_alive() for t in ts), "потоки повисли"
    assert len(probes) == 6, f"проб на одну очередь: {len(probes) - 5}"
    assert out == ["absent"] * 20, out


def test_many_threads_inside_the_window_share_the_probes(monkeypatch):
    """Внутри окна потоки ждут, но пробы идут по одной на отступ, а не по
    одной на поток. Настоящее время, окно ужато до долей секунды."""
    monkeypatch.setattr(timeouts, "LOCAL_RETRY_FIRST", 0.05)
    monkeypatch.setattr(timeouts, "LOCAL_RETRY_LAST", 0.1)
    monkeypatch.setattr(timeouts, "LOCAL_RIDE", 0.35)
    probes = []
    first = threading.Event()
    lock = threading.Lock()

    class Inner:
        via = "core"

        def call(self, method, params=None, **kw):
            with lock:
                probes.append(time.monotonic())
            raise _connect()

    def sleep(s):
        first.set()                                  # первый отказ уже отмечен: дальше потоки ждут очереди
        time.sleep(s)

    p = Patient(Inner(), sleep=sleep)
    out = []

    def one():
        try:
            p.call("x.y", dl=5000)
        except RemoteError as e:
            out.append(e.data.get("why"))

    lead = threading.Thread(target=one, daemon=True)
    lead.start()
    assert first.wait(5)
    ts = [threading.Thread(target=one, daemon=True) for _ in range(8)]
    for t in ts:
        t.start()
    for t in [lead, *ts]:
        t.join(10)
    assert not any(t.is_alive() for t in [lead, *ts]), "потоки повисли"
    assert out == ["absent"] * 9, out
    # пробы: 0, 0,05, 0,1, 0,2, 0,3 — пять, сколько бы потоков ни ждало
    assert len(probes) <= 7, f"проб {len(probes)} на девять потоков — по пробе на поток"
    gaps = [b - a for a, b in zip(probes, probes[1:])]
    assert min(gaps) >= 0.03, f"пробы чаще отступа: {gaps}"
