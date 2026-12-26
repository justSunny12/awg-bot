"""Исходы действий под ключом идемпотентности в базе (`kernel/idem.py`).

Цена ошибки: повторное нажатие после перезапуска агента исполняет действие второй раз (второе
устройство, второе списание); действие, прерванное перезапуском посреди хода, повторяется вслепую;
другой запрос под тем же ключом получает чужой исход; хранилище растёт без предела по воле клиента
или вытесняет то, что сейчас исполняется.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.db import COUNTERS
from awgbot.agent.kernel.idem import INTERRUPTED, DbIdem
from awgbot.proto.errors import ApiError
from awgbot.proto.idem import MemoryIdem, Outcome
from tests5.kit import kernel_db


class Clock:
    def __init__(self) -> None:
        self.now = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def k(tmp_path):
    kernel = kernel_db(tmp_path / "a.db")
    yield kernel
    kernel.close()


def test_a_finished_outcome_is_given_to_the_repeat_instead_of_running_again(k):
    store = DbIdem(k)
    assert store.begin("telegram", "K1", "p") is None
    store.finish("telegram", "K1", Outcome(result={"id": 3}))
    assert store.begin("telegram", "K1", "p") == Outcome(result={"id": 3})
    store.finish("telegram", "K2", Outcome())                       # не занятый ключ исход не пишет
    assert store.begin("telegram", "K2", "p") is None


def test_the_outcome_survives_a_restart_of_the_process(k):
    before = DbIdem(k)
    before.begin("cli", "K1", "p")
    before.finish("cli", "K1", Outcome(error=("conflict", {"why": "name"})))
    assert DbIdem(k).begin("cli", "K1", "p") == Outcome(error=("conflict", {"why": "name"}))


def test_a_run_left_by_the_previous_process_is_interrupted_not_repeated(k):
    DbIdem(k).begin("cli", "K1", "p")                               # процесс умер посреди действия
    after = DbIdem(k)
    want = Outcome(error=("failed", {"why": INTERRUPTED}))
    assert after.begin("cli", "K1", "p") == want
    assert after.begin("cli", "K1", "p") == want, "прерванное после первого повтора исполнено вслепую"


def test_an_own_run_in_progress_is_busy_and_another_request_under_the_key_is_a_conflict(k):
    store = DbIdem(k)
    store.begin("cli", "K1", "p")
    with pytest.raises(ApiError) as e:
        store.begin("cli", "K1", "p")
    assert (e.value.name, e.value.data.get("why")) == ("busy", "running")
    with pytest.raises(ApiError) as e:
        store.begin("cli", "K1", "другой запрос")
    assert e.value.name == "conflict"


def test_a_running_key_in_memory_is_busy_running_like_in_the_base():
    store = MemoryIdem()
    store.begin("telegram", "K1", "p")
    with pytest.raises(ApiError) as e:
        store.begin("telegram", "K1", "p")
    assert (e.value.name, e.value.data) == ("busy", {"retry": True, "why": "running"})


def test_keys_of_different_scopes_do_not_meet(k):
    store = DbIdem(k)
    store.begin("telegram", "K1", "p")
    store.finish("telegram", "K1", Outcome(result=1))
    assert store.begin("cli", "K1", "p") is None


def test_drop_frees_only_an_own_running_key(k):
    store = DbIdem(k)
    store.begin("cli", "K1", "p")
    store.drop("cli", "K1")
    assert store.begin("cli", "K1", "p") is None, "ключ несостоявшегося действия не освобождён"
    store.finish("cli", "K1", Outcome(result=1))
    store.drop("cli", "K1")
    assert store.begin("cli", "K1", "p") == Outcome(result=1), "завершённый исход стёрт"


def test_an_expired_key_is_forgotten_and_purged_but_an_own_run_stays(k):
    clock = Clock()
    store = DbIdem(k, clock=clock, ttl=60)
    store.begin("cli", "DONE", "p")
    store.finish("cli", "DONE", Outcome(result=1))
    store.begin("cli", "RUN", "p")
    clock.now += 61
    assert store.purge(batch=1) == 1, "истёкший не убран или убрана своя исполняющаяся"
    assert store.begin("cli", "DONE", "p") is None, "истёкший ключ всё ещё держит исход"
    with pytest.raises(ApiError):
        store.begin("cli", "RUN", "p")                              # своя исполняющаяся не истекает


def test_a_full_scope_evicts_the_oldest_finished_and_never_a_running_one(k):
    clock = Clock()
    store = DbIdem(k, clock=clock, limit=4, check_every=1)
    for n in range(4):
        clock.now += 1
        store.begin("cli", f"D{n}", "p")
        store.finish("cli", f"D{n}", Outcome(result=n))
    clock.now += 1
    assert store.begin("cli", "NEW", "p") is None
    assert store.begin("cli", "D0", "p") is None, "старейший завершённый не вытеснен"
    full = DbIdem(k, clock=clock, limit=2, check_every=1)
    full.begin("telegram", "R1", "p")
    full.begin("telegram", "R2", "p")
    with pytest.raises(ApiError) as e:
        full.begin("telegram", "R3", "p")
    assert (e.value.name, e.value.data.get("why")) == ("busy", "in_flight"), "исполняющиеся вытеснены"


def test_an_actor_at_its_ceiling_evicts_only_its_own_finished_keys(k):
    clock = Clock()
    store = DbIdem(k, clock=clock, limit=100, actor_limit=4, check_every=1)

    def done(key: str, n: int) -> None:
        clock.now += 1
        assert store.begin("bot", key, "p") is None
        store.finish("bot", key, Outcome(result=n))
    done("telegram:1|A", 1)
    done("telegram:20|B", 2)                                       # актор с тем же началом имени — другой
    for n in range(8):
        done(f"telegram:2|N{n}", n)
    assert store.begin("bot", "telegram:1|A", "p") == Outcome(result=1), "исход другого актора вытеснен"
    assert store.begin("bot", "telegram:20|B", "p") == Outcome(result=2), "исход другого актора вытеснен"
    assert store.begin("bot", "telegram:2|N0", "p") is None, "старейший свой не вытеснен"


def test_an_actor_whose_keys_all_run_is_busy_and_another_actor_is_not(k):
    store = DbIdem(k, limit=100, actor_limit=2, check_every=1)
    store.begin("bot", "telegram:1|R1", "p")
    store.begin("bot", "telegram:1|R2", "p")
    with pytest.raises(ApiError) as e:
        store.begin("bot", "telegram:1|R3", "p")
    assert (e.value.name, e.value.data.get("why")) == ("busy", "in_flight")
    assert store.begin("bot", "telegram:2|R1", "p") is None


def test_writes_of_the_store_are_counters_not_data(k):
    kinds: list[str] = []
    k.on_commit(lambda c: kinds.append(c.kind))
    store = DbIdem(k)
    store.begin("cli", "K1", "p")
    store.finish("cli", "K1", Outcome(result=1))
    assert kinds and set(kinds) == {COUNTERS}, "служебная запись будит ждущих данных"


def test_writes_of_the_store_are_named_by_the_kernel_and_wake_no_job_of_a_module(k):
    """Каждое действие пишет сюда дважды: безымянная запись — «писал неизвестно кто» — будила бы каждым
    действием все такты, ждущие записей модулей."""
    from awgbot.agent.kernel.db import KERNEL
    from awgbot.agent.kernel.sched import Job, OnDemand
    from awgbot.agent.roles import SERVER_ORDER
    from awgbot.agent.settings.model import KERNEL_SETTINGS
    from tests5.kit import DictConf

    from . import _make

    class Engine:
        def add_job(self, func, trigger, **kw):
            return object()

    sched = _make.sched(Engine(), DictConf(KERNEL_SETTINGS), order=SERVER_ORDER)
    sched.add_all([Job("traffic.count", OnDemand(), lambda: None, wake=("devices",), wake_counters=True)])
    owners: list[frozenset[str]] = []
    k.on_commit(lambda c: owners.append(c.owners))
    k.on_commit(sched.committed)
    store = DbIdem(k)
    store.begin("cli", "K1", "p")
    store.finish("cli", "K1", Outcome(result=1))
    store.begin("cli", "K2", "p")
    store.drop("cli", "K2")
    assert owners and set(owners) == {frozenset({KERNEL})}, "запись исходов действий — без имени владельца"
    assert sched.due() == {}, "запись исходов действий разбудила такт модуля"


def test_a_drop_under_a_busy_write_lock_still_frees_the_key(k, monkeypatch):
    from awgbot.agent.kernel.errors import WriteBusy

    store = DbIdem(k)
    store.begin("cli", "K1", "p")
    store.begin("cli", "K2", "p")

    def busy(*a, **kw):
        raise WriteBusy()

    monkeypatch.setattr(k, "tx", busy)
    store.drop("cli", "K1")
    store.drop("cli", "K2")
    monkeypatch.undo()
    assert store.begin("cli", "K1", "p") is None, "неисполненное действие не исполняется повтором"
    store.begin("cli", "K3", "p")                       # снимает и запись K2, а не только свой ключ
    again = DbIdem(k)                                    # перезапуск: прерванным K2 не читается
    assert again.begin("cli", "K2", "p") is None, "ключ несостоявшегося действия стал прерванным"


def test_a_freed_key_taken_again_is_not_wiped_by_a_begin_that_waited_for_the_lock(k, monkeypatch):
    """Ключ остался несобранным после `drop` под занятым замком; его заново занял повтор, пока другое действие ждало
    замка записи. Строка идущего действия цела: исход записан, повтор получает его, а не второе исполнение."""
    from awgbot.agent.kernel.errors import WriteBusy

    store = DbIdem(k)
    store.begin("cli", "K1", "p")
    real = k.tx

    def busy(*a, **kw):
        raise WriteBusy()

    monkeypatch.setattr(k, "tx", busy)
    store.drop("cli", "K1")

    def late(*a, **kw):                                  # замок достался другому действию не сразу: раньше успел повтор K1
        monkeypatch.setattr(k, "tx", real)
        assert store.begin("cli", "K1", "p") is None
        return real(*a, **kw)

    monkeypatch.setattr(k, "tx", late)
    assert store.begin("cli", "K2", "p") is None
    store.finish("cli", "K1", Outcome(result=1))
    assert store.begin("cli", "K1", "p") == Outcome(result=1), "исход идущего действия потерян — повтор исполнил бы его снова"


def test_a_freed_key_survives_a_begin_whose_transaction_did_not_pass(k, monkeypatch):
    from awgbot.agent.kernel.errors import WriteBusy

    store = DbIdem(k)
    store.begin("cli", "K1", "p")
    store.begin("cli", "K2", "p")
    real = k.tx

    def busy(*a, **kw):
        raise WriteBusy()

    monkeypatch.setattr(k, "tx", busy)
    store.drop("cli", "K1")
    monkeypatch.setattr(k, "tx", real)
    with pytest.raises(ApiError):
        store.begin("cli", "K2", "p")                    # занят собой: транзакция откатилась вместе со снятием K1
    assert store.begin("cli", "K1", "p") is None, "ключ несостоявшегося действия так и остался занятым"
