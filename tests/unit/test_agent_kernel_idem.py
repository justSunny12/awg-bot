"""Ядро агента: исходы действий под ключом идемпотентности, в базе.

Цена ошибки: повтор нажатия после перезапуска агента исполняет действие
второй раз — два устройства вместо одного; действие, прерванное перезапуском,
под тем же ключом исполняется заново, хотя могло уже исполниться; занятый
ключ, отданный другому запросу, — чужой ответ; два потока с одним ключом
исполняют действие оба; таблица растёт без срока и потолка.
"""
from __future__ import annotations

import sqlite3
import threading

import pytest

from awgbot.agent.kernel import tables
from awgbot.agent.kernel.db import COUNTERS, Kernel
from awgbot.agent.kernel.idem import INTERRUPTED, TTL_S, DbIdem
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.errors import CODES, ApiError
from awgbot.proto.frame import Meta, Request
from awgbot.proto.idem import IdemStore, MemoryIdem, Outcome
from awgbot.proto.ops import act

pytestmark = pytest.mark.unit

WAIT = 10
ACTOR = "telegram:123"


class Clock:
    def __init__(self, at: float = 1_800_000_000.0) -> None:
        self.at = at

    def __call__(self) -> float:
        return self.at


@pytest.fixture
def path(tmp_path):
    return tmp_path / "k.db"


@pytest.fixture
def kernels(path):
    made: list[Kernel] = []

    def make() -> Kernel:
        k = Kernel(path, busy_timeout_ms=2000)
        with k.tx(immediate=True):
            tables.ensure_services(k.conn())
        made.append(k)
        return k
    yield make
    for k in made:
        k.close()


@pytest.fixture
def kernel(kernels):
    return kernels()


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def idem(kernel, clock):
    return DbIdem(kernel, clock=clock)


def _rows(kernel) -> dict[tuple[str, str], tuple[str, str | None]]:
    return {(r["scope"], r["key"]): (r["state"], r["outcome"])
            for r in kernel.conn().execute("SELECT scope, key, state, outcome FROM kernel_idem")}


def _refused(fn, *args) -> ApiError:
    with pytest.raises(ApiError) as e:
        fn(*args)
    return e.value


# ── договор хранилища ────────────────────────────────────────────────────────

def test_it_is_the_store_the_dispatcher_expects(idem):
    store: IdemStore = idem                               # сверка формы — у mypy; здесь — что методы на месте
    assert all(callable(getattr(store, name)) for name in ("begin", "finish", "drop"))


def test_a_repeat_gets_the_kept_outcome(idem):
    assert idem.begin("bot", "k", "p1") is None
    idem.finish("bot", "k", Outcome(result={"id": 7, "name": "телефон"}))
    kept = idem.begin("bot", "k", "p1")
    assert kept == Outcome(result={"id": 7, "name": "телефон"})
    assert idem.begin("bot", "k", "p1") == kept            # и третий раз — тот же


def test_a_kept_refusal_comes_back_as_the_same_refusal(idem):
    idem.begin("bot", "k", "p1")
    idem.finish("bot", "k", Outcome(error=("failed", {"why": "limit", "max": 5})))
    kept = idem.begin("bot", "k", "p1")
    assert kept is not None and kept.error == ("failed", {"why": "limit", "max": 5})
    refusal = _refused(kept.unwrap)
    assert (refusal.name, refusal.data) == ("failed", {"why": "limit", "max": 5})


def test_the_same_key_of_another_request_is_a_conflict_as_in_memory(idem):
    memory = MemoryIdem()
    for store in (idem, memory):
        store.begin("bot", "k", "p1")
        running = _refused(store.begin, "bot", "k", "p2")          # исполняется — и уже конфликт
        store.finish("bot", "k", Outcome(result=1))
        done = _refused(store.begin, "bot", "k", "p2")
        assert [(e.name, e.data) for e in (running, done)] == [("conflict", {"why": "idem"})] * 2


def test_a_running_key_is_busy_as_in_memory(idem):
    memory = MemoryIdem()
    for store in (idem, memory):
        store.begin("bot", "k", "p1")
        refusal = _refused(store.begin, "bot", "k", "p1")
        assert (refusal.name, refusal.data) == ("busy", {"retry": True})


def test_a_dropped_key_is_free_again(idem, kernel):
    idem.begin("bot", "k", "p1")
    idem.drop("bot", "k")
    assert _rows(kernel) == {}
    assert idem.begin("bot", "k", "p2") is None             # и другим запросом тоже


def test_drop_does_not_erase_a_kept_outcome(idem):
    idem.begin("bot", "k", "p1")
    idem.finish("bot", "k", Outcome(result=1))
    idem.drop("bot", "k")
    assert idem.begin("bot", "k", "p1") == Outcome(result=1)


def test_classes_of_clients_do_not_share_keys(idem):
    idem.begin("bot", "k", "p1")
    idem.finish("bot", "k", Outcome(result="бот"))
    assert idem.begin("cli", "k", "p2") is None
    idem.finish("cli", "k", Outcome(result="терминал"))
    assert idem.begin("bot", "k", "p1") == Outcome(result="бот")
    assert idem.begin("cli", "k", "p2") == Outcome(result="терминал")


def test_the_outcome_is_written_by_its_own_transaction_after_begin(idem, kernel):
    """Занять ключ и записать исход — две транзакции: между ними исполняется
    действие со своими. Обе — служебные: данные пользователей не менялись."""
    kinds: list[str] = []
    kernel.on_commit(kinds.append)
    idem.begin("bot", "k", "p1")
    assert kinds == [COUNTERS] and _rows(kernel) == {("bot", "k"): ("run", None)}
    idem.finish("bot", "k", Outcome(result=1))
    assert kinds == [COUNTERS, COUNTERS] and _rows(kernel) == {("bot", "k"): ("done", '{"result":1}')}


def test_a_refused_begin_writes_nothing(idem, kernel):
    idem.begin("bot", "k", "p1")
    before = kernel.commits
    _refused(idem.begin, "bot", "k", "p1")
    _refused(idem.begin, "bot", "k", "p2")
    assert kernel.commits == before


def test_an_outcome_that_cannot_be_stored_is_kept_as_a_refusal(idem):
    """Действие исполнено, а исход не записывается: повтор обязан получить
    отказ, а не второе исполнение."""
    idem.begin("bot", "k", "p1")
    idem.finish("bot", "k", Outcome(result=object()))
    kept = idem.begin("bot", "k", "p1")
    assert kept is not None and kept.error == ("internal", {"why": "idem_outcome"})


# ── перезапуск ───────────────────────────────────────────────────────────────

def test_the_outcome_survives_a_restart(idem, kernels, clock):
    idem.begin("bot", "k", "p1")
    idem.finish("bot", "k", Outcome(result={"id": 7}))
    after = DbIdem(kernels(), clock=clock)
    assert after.begin("bot", "k", "p1") == Outcome(result={"id": 7})
    assert _refused(after.begin, "bot", "k", "p2").name == "conflict"


def test_a_record_left_running_by_the_former_process_reads_as_interrupted(idem, kernels, clock):
    idem.begin("bot", "k", "p1")                            # процесс умер посреди действия
    k2 = kernels()
    after = DbIdem(k2, clock=clock)
    kept = after.begin("bot", "k", "p1")
    assert kept is not None and kept.error == ("failed", {"why": INTERRUPTED})
    assert kept.error[0] in CODES and INTERRUPTED == "interrupted"
    # исход теперь записан: следующий повтор и следующий процесс читают его же
    assert _rows(k2) == {("bot", "k"): ("done", '{"error":["failed",{"why":"interrupted"}]}')}
    assert after.begin("bot", "k", "p1") == kept
    assert DbIdem(kernels(), clock=clock).begin("bot", "k", "p1") == kept


def test_an_interrupted_key_of_another_request_is_still_a_conflict(idem, kernels, clock):
    idem.begin("bot", "k", "p1")
    after = DbIdem(kernels(), clock=clock)
    assert _refused(after.begin, "bot", "k", "p2").name == "conflict"
    assert _rows(kernels()) == {("bot", "k"): ("run", None)}


def test_the_former_process_cannot_finish_or_drop_a_key_the_new_one_took(idem, kernels, clock):
    """Метка процесса: запоздавший исход прежнего владельца ключа не ложится
    поверх записи нового."""
    idem.begin("bot", "k", "p1")
    clock.at += TTL_S + 1
    k2 = kernels()
    after = DbIdem(k2, clock=clock)
    assert after.begin("bot", "k", "p9") is None            # прерванная истекла — ключ занят заново
    idem.finish("bot", "k", Outcome(result="прежний"))
    idem.drop("bot", "k")
    assert _rows(k2) == {("bot", "k"): ("run", None)}
    after.finish("bot", "k", Outcome(result="новый"))
    assert after.begin("bot", "k", "p9") == Outcome(result="новый")


# ── срок и уборка ────────────────────────────────────────────────────────────

def test_a_key_is_remembered_for_a_day(idem, clock):
    idem.begin("bot", "k", "p1")
    idem.finish("bot", "k", Outcome(result=1))
    clock.at += TTL_S - 1
    assert idem.begin("bot", "k", "p1") == Outcome(result=1)
    clock.at += 1
    assert idem.begin("bot", "k", "p2") is None, "истёкший ключ свободен — и для другого запроса"


def test_an_own_running_key_does_not_expire(idem, clock):
    idem.begin("bot", "k", "p1")
    clock.at += 10 * TTL_S
    assert _refused(idem.begin, "bot", "k", "p1").name == "busy"
    assert idem.purge() == 0


def test_purge_removes_the_expired_and_keeps_the_rest(idem, kernels, kernel, clock):
    former = DbIdem(kernels(), clock=clock)
    former.begin("bot", "left", "p")                        # осталась исполняющейся от другого процесса
    for i in range(7):
        idem.begin("bot", f"old{i}", "p")
        idem.finish("bot", f"old{i}", Outcome(result=i))
    clock.at += TTL_S
    idem.begin("bot", "fresh", "p")
    idem.finish("bot", "fresh", Outcome(result="свежий"))
    idem.begin("bot", "running", "p")
    assert idem.purge(batch=3) == 8                         # три пачки по три: 3 + 3 + 2
    assert sorted(k for _, k in _rows(kernel)) == ["fresh", "running"]
    assert idem.purge() == 0


def test_purge_of_nothing_costs_no_commit(idem, kernel):
    idem.begin("bot", "k", "p")
    before = kernel.commits
    assert idem.purge() == 0
    assert kernel.commits == before


# ── потолок области ──────────────────────────────────────────────────────────

def test_a_full_scope_evicts_the_expired_first(kernel, clock):
    idem = DbIdem(kernel, clock=clock, limit=4, check_every=1)
    for i in range(4):
        idem.begin("bot", f"k{i}", "p")
        idem.finish("bot", f"k{i}", Outcome(result=i))
        clock.at += 1
    clock.at += TTL_S - 3                                   # истекли k0 и k1
    assert idem.begin("bot", "new", "p") is None
    assert sorted(k for _, k in _rows(kernel)) == ["k2", "k3", "new"]


def test_a_full_scope_evicts_the_oldest_done_and_never_the_running(kernel, clock):
    idem = DbIdem(kernel, clock=clock, limit=8, check_every=1)
    idem.begin("bot", "running", "p")
    for i in range(7):
        clock.at += 1
        idem.begin("bot", f"k{i}", "p")
        idem.finish("bot", f"k{i}", Outcome(result=i))
    assert idem.begin("bot", "new", "p") is None
    assert sorted(k for _, k in _rows(kernel)) == ["k1", "k2", "k3", "k4", "k5", "k6", "new", "running"]


def test_a_scope_full_of_running_keys_is_busy_and_other_scopes_are_not(kernel, clock):
    idem = DbIdem(kernel, clock=clock, limit=3, check_every=1)
    for i in range(3):
        idem.begin("bot", f"k{i}", "p")
    refusal = _refused(idem.begin, "bot", "new", "p")
    assert (refusal.name, refusal.data) == ("busy", {"retry": True, "why": "in_flight"})
    assert len(_rows(kernel)) == 3
    assert idem.begin("cli", "new", "p") is None
    idem.drop("bot", "k0")
    assert idem.begin("bot", "new", "p") is None


def test_the_ceiling_is_checked_once_in_a_while(kernel, clock):
    """Счёт строк области — обход индекса: потолок сверяется первым вызовом и
    затем раз в `check_every`, область вправе перерасти его на столько же."""
    idem = DbIdem(kernel, clock=clock, limit=2, check_every=4)
    for i in range(4):
        assert idem.begin("bot", f"k{i}", "p") is None      # сверка была на первом: тогда место было
    for i in range(4, 7):                                   # пятый — снова сверка, и с отказа она идёт каждым вызовом
        assert _refused(idem.begin, "bot", f"k{i}", "p").data == {"retry": True, "why": "in_flight"}
    assert len(_rows(kernel)) == 4
    for i in range(3):
        idem.finish("bot", f"k{i}", Outcome(result=i))
    assert idem.begin("bot", "k4", "p") is None             # перерост вытеснен завершёнными — место есть
    assert sorted(k for _, k in _rows(kernel)) == ["k3", "k4"]


# ── два потока, один ключ ────────────────────────────────────────────────────

class Slow:
    def __init__(self) -> None:
        self.runs = 0
        self.started = threading.Event()
        self.release = threading.Event()

    @act
    def hold(self, name: str) -> str:
        self.runs += 1
        self.started.set()
        assert self.release.wait(WAIT)
        return name.upper()

    @act
    def add(self, name: str) -> str:
        self.runs += 1
        return f"{name}#{self.runs}"

    @act
    def refuse(self, name: str) -> str:
        self.runs += 1
        raise ApiError("failed", {"why": "нет", "name": name})

    @act
    def later(self, name: str) -> str:
        self.runs += 1
        if self.runs == 1:
            raise ApiError("busy", {"retry": True})
        return name


def _dispatcher(kernel, api, clock) -> Dispatcher:
    d = Dispatcher(classes=frozenset({"bot", "cli"}), primary=frozenset({"bot", "cli"}),
                   actor_rules={"bot": ("telegram:",), "cli": ("cli:root",)}, idem=DbIdem(kernel, clock=clock))
    d.add("things", api)
    return d


def _call(d, method, name, idem, *, client="bot", actor=ACTOR):
    resp, _ = d.handle(Session(client), Request(method, {"name": name}, Meta(actor, idem), 1))
    return resp


def test_two_threads_with_one_key_run_the_action_once(kernel, clock):
    api = Slow()
    d = _dispatcher(kernel, api, clock)
    first: list = []
    worker = threading.Thread(target=lambda: first.append(_call(d, "things.hold", "a", "key")))
    worker.start()
    try:
        assert api.started.wait(WAIT)
        second = _call(d, "things.hold", "a", "key")       # первый ещё исполняется
        assert second.error is not None and second.error.name == "busy"
    finally:
        api.release.set()
        worker.join(WAIT)
    assert not worker.is_alive() and first[0].error is None and first[0].result == "A"
    again = _call(d, "things.hold", "a", "key")
    assert again.error is None and again.result == "A"
    assert api.runs == 1


def test_a_double_click_runs_the_action_once_even_across_a_restart(kernel, kernels, clock):
    api = Slow()
    d = _dispatcher(kernel, api, clock)
    assert _call(d, "things.add", "телефон", "c1").result == "телефон#1"
    assert _call(d, "things.add", "телефон", "c1").result == "телефон#1"
    restarted = _dispatcher(kernels(), api, clock)          # новый процесс: другое ядро, другое хранилище
    assert _call(restarted, "things.add", "телефон", "c1").result == "телефон#1"
    assert api.runs == 1
    other = _call(restarted, "things.add", "планшет", "c1")
    assert other.error is not None and other.error.name == "conflict" and api.runs == 1
    assert _call(restarted, "things.add", "планшет", "c2").result == "планшет#2"


def test_the_key_belongs_to_the_actor_and_to_the_class_of_the_client(kernel, clock):
    api = Slow()
    d = _dispatcher(kernel, api, clock)
    assert _call(d, "things.add", "a", "k").result == "a#1"
    assert _call(d, "things.add", "a", "k", actor="telegram:456").result == "a#2"
    assert _call(d, "things.add", "a", "k", client="cli", actor="cli:root").result == "a#3"
    assert _call(d, "things.add", "a", "k").result == "a#1"


def test_a_subject_refusal_is_kept_and_any_other_is_not(kernel, clock):
    api = Slow()
    d = _dispatcher(kernel, api, clock)
    for _ in range(2):
        resp = _call(d, "things.refuse", "a", "r1")
        assert resp.error is not None and (resp.error.name, resp.error.data) == ("failed", {"why": "нет", "name": "a"})
    assert api.runs == 1, "предметный отказ — исход исполненного: повтор его не исполняет"
    api.runs = 0
    assert _call(d, "things.later", "a", "r2").error.name == "busy"
    assert _rows(kernel).get(("bot", f"{ACTOR}|r2")) is None, "«не исполнено» ключ не занимает"
    assert _call(d, "things.later", "a", "r2").result == "a" and api.runs == 2


def test_an_action_interrupted_by_a_restart_is_not_run_again(kernel, kernels, clock):
    """Процесс умер между «занял ключ» и «записал исход»: действие могло
    исполниться. Повтор после перезапуска получает отказ, а не второе исполнение."""
    api = Slow()
    DbIdem(kernel, clock=clock).begin("bot", f"{ACTOR}|c1", _print("things.add", {"name": "a"}))
    restarted = _dispatcher(kernels(), api, clock)
    resp = _call(restarted, "things.add", "a", "c1")
    assert resp.error is not None and (resp.error.name, resp.error.data) == ("failed", {"why": "interrupted"})
    assert api.runs == 0
    assert _call(restarted, "things.add", "a", "c1").error.data == {"why": "interrupted"}


def _print(method: str, params: dict) -> str:
    from awgbot.proto import dispatch
    return dispatch._print(Request(method, params, Meta(ACTOR, "c1"), 1))


def test_two_threads_racing_for_one_key_get_one_winner(kernel, clock):
    """Без диспетчера: оба потока зовут `begin` разом — ключ достаётся одному."""
    idem = DbIdem(kernel, clock=clock)
    gate = threading.Barrier(2)
    got: list[str] = []
    lock = threading.Lock()

    def take() -> None:
        gate.wait(WAIT)
        try:
            idem.begin("bot", "k", "p")
            word = "took"
        except ApiError as e:
            word = e.name
        except sqlite3.Error as e:                           # замок записи не дождался — это провал теста
            word = f"sqlite: {e}"
        with lock:
            got.append(word)
        kernel.close()

    threads = [threading.Thread(target=take) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(WAIT)
    assert sorted(got) == ["busy", "took"]
