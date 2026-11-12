"""Модуль переезда профилей агента (`migration`) на подставных соседях: прежние
объекты на прежних путях, ключи состояния и вид записи, замок рычага, рождение
двойника и его откат, шаги через порт подмен, факты вместо уведомлений, финал и
повышение интерфейса, снятие интерфейса без экземпляра.

Цена ошибки: ключ состояния, разошедшийся с константой слоя базы, — экраны и
выдача видят переезд, которого механика не ведёт (или наоборот); отметка окна
переезда, записанная счётчиком, — гость не получает окно и не поздравляет
переехавших; замок рычага на сборку, а не на процесс, — вторая сборка модуля
рожает по второму двойнику; пир, не вставший у двойника, оставляет строку без
пира, и повтор включения считает пару готовой; отказ фасада, подменённый
исключением модуля там, где его ловит вызывающий, — выдача устройства в окне
теряет свой отказ; шаг, позванный мимо порта подмен, — подмена прежнего слоя на
экземпляре перестаёт доходить до модуля.
"""
from __future__ import annotations

import logging
import threading

import pytest

from awgbot.agent.kernel.db import COUNTERS, DATA
from awgbot.agent.migration import _common
from awgbot.agent.migration.ops import Migration, ServiceErrorMigration
from tests.migrationstand import NEW_IF, FacadeDown, Stand

pytestmark = pytest.mark.unit


@pytest.fixture
def st(tmp_path):
    s = Stand(tmp_path / "m.db")
    yield s
    s.close()


# ── прежние объекты на прежних путях ─────────────────────────────────────────

def test_the_state_constants_are_those_of_the_device_filter():
    """Фильтр видимости устройств читает то же состояние своими константами."""
    from awgbot.infra.db import MIGRATION_RUNNING, MIGRATION_STATE_KEY
    assert _common.STATE_KEY == MIGRATION_STATE_KEY and _common.STATE_RUNNING == MIGRATION_RUNNING


@pytest.mark.parametrize("name", ["ServiceErrorMigration", "MigrationStart", "MigrationProgress", "LEVER",
                                  "LIVE_DAYS", "STATE_OFF", "log"])
def test_the_previous_path_gives_the_same_object(name):
    from awgbot.domain import migration
    from awgbot.domain.migration import common
    assert getattr(common, name) is getattr(_common, name)
    if name in migration.__all__:
        assert getattr(migration, name) is getattr(_common, name)


def test_the_bot_catches_the_same_refusal_class():
    from awgbot.domain.migration.common import ServiceErrorMigration as old
    assert old is ServiceErrorMigration and issubclass(old, Exception)


@pytest.mark.parametrize("key, replica", [(_common.STATE_KEY, "in"), (_common.READY_ANNOUNCED, "in"),
                                          (_common.PROMOTED_KEY, ""), (_common.RESTART_KEY, "")])
def test_the_state_keys_are_the_module_s_in_the_registry(key, replica):
    """Ключи — прежние имена, владелец — модуль; гостю едут ровно окно и отметка готовности."""
    from awgbot.proto import owners
    rec = owners.load().find_state(key)
    assert rec is not None and rec.exact and rec.owner == "agent.migration"
    assert (rec.replica == "in") is (replica == "in")


# ── ключи состояния ──────────────────────────────────────────────────────────

def test_the_window_state_is_data_and_the_marks_are_counters(st):
    """Окно переезда едет гостю — запись данными; отметки финала — счётчиками; то же
    значение второй раз не пишется."""
    st.mig.store.put(_common.STATE_KEY, _common.STATE_RUNNING)
    st.mig.store.put(_common.PROMOTED_KEY, NEW_IF)
    assert st.kinds == [DATA, COUNTERS]
    assert st.mig.store.put(_common.STATE_KEY, _common.STATE_RUNNING) is False
    assert st.kinds == [DATA, COUNTERS], "то же значение записано второй раз"


def test_the_state_is_off_without_the_lever_keys_even_if_written(st):
    st.plant(_common.STATE_KEY, _common.STATE_RUNNING)
    assert st.mig.running()
    st.w.available = False
    assert st.mig._state() == _common.STATE_OFF and not st.mig.running()


def test_restart_mark_is_taken_once_and_promoted_name_popped_once(st):
    st.plant(_common.RESTART_KEY, NEW_IF)
    st.plant(_common.PROMOTED_KEY, NEW_IF)
    assert st.mig.restart_pending() == NEW_IF
    st.mig.restart_done()
    assert st.mig.restart_pending() == "" and st.key(_common.RESTART_KEY) == ""
    assert st.mig.promoted_pop() == NEW_IF and st.mig.promoted_pop() == ""


# ── включение и рычаг ────────────────────────────────────────────────────────

def test_start_freezes_the_live_cohort_births_twins_and_switches_on(st):
    a = st.device(1, "a", seen_days=1)
    dead = st.device(2, "b", seen_days=30)
    res = st.mig._start()
    assert (res.born, res.already, res.cohort_devices, res.cohort_clients, res.started) == (2, 0, 1, 1, True)
    assert st.w.cohort == {a.id}, "в когорту попал не живой"
    assert st.twin_of(dead.id).iface == NEW_IF, "мёртвому двойник не рождён"
    assert st.key(_common.STATE_KEY) == _common.STATE_RUNNING and st.key(_common.READY_ANNOUNCED) == ""
    order = [c[0] for c in st.w.calls]
    assert order[:2] == ["away?", "dns_start"] and order[-1] == "ssh", order


def test_the_lever_is_one_per_process_not_per_module(st):
    """Вторая сборка модуля над той же базой — тот же рычаг: параллельное включение —
    отказ, а не второй двойник."""
    st.device(1, "a")
    st.w.gate = threading.Event()
    other = Migration(st.kernel, clock=st.clock, ports=st.ports)
    t = threading.Thread(target=st.mig._start)
    t.start()
    try:
        assert st.w.entered.wait(5)
        for action in (other._start, other._finish, other._cancel):
            with pytest.raises(ServiceErrorMigration):
                action()
    finally:
        st.w.gate.set()
        t.join(5)
    assert sum(1 for d in st.w.devices.values() if d.twin_of is not None) == 1


def test_start_without_the_lever_keys_is_refused_before_the_resolver(st):
    st.w.available = False
    with pytest.raises(ServiceErrorMigration):
        st.mig._start()
    assert all(c[0] != "dns_start" for c in st.w.calls), "резолвер тронут при ненастроенном переезде"


def test_nothing_born_unfreezes_the_cohort_and_keeps_the_lever_off(st):
    st.device(1, "a")
    st.w.refuse_add = True
    res = st.mig._start()
    assert res.started is False and len(res.failed) == 1
    assert st.w.cohort == set() and st.key(_common.STATE_KEY) is None


# ── рождение двойника ────────────────────────────────────────────────────────

def test_the_twin_row_is_written_under_the_mutation_lock(st):
    dev = st.device(1, "a", block_reason=2)
    new = st.mig._birth_twin(dev)
    assert ("create", dev.id, True) in st.w.calls, "строка двойника — мимо замка мутаций"
    assert st.w.devices[new].block_reason == 2 and ("close", st.w.devices[new].address) in st.w.calls
    assert st.mig._birth_twin(dev) == new, "второй двойник на то же устройство"


def test_a_peer_that_does_not_come_up_rolls_the_row_back_with_the_facade_error(st):
    """Отказ пира уходит вызывающему исключением фасада как есть (его ловит выдача
    устройства), строка двойника снята без архива."""
    dev = st.device(1, "a")
    st.w.refuse_add = True
    with pytest.raises(FacadeDown):
        st.mig._birth_twin(dev)
    assert not any(d.twin_of == dev.id for d in st.w.devices.values())
    assert ("delete", 2, None) in st.w.calls


def test_a_refused_row_is_the_reserve_refusal_when_there_is_one(st):
    dev = st.device(1, "a")
    st.w.conflict = True
    with pytest.raises(ServiceErrorMigration):
        st.mig._birth_twin(dev)
    st.w.refusal = LookupError("following")
    with pytest.raises(LookupError) as got:
        st.mig._birth_twin(dev)
    assert got.value is st.w.refusal and isinstance(got.value.__cause__, ValueError), "причина — отказ базы"


def test_an_active_friend_is_copied_and_an_invite_is_moved(st):
    held = st.device(1, "a", friend_status="active", holder_client_id=9)
    invited = st.device(1, "b", friend_status="pending")
    t1, t2 = st.mig._birth_twin(held), st.mig._birth_twin(invited)
    assert st.w.devices[t1].holder_client_id == 9
    assert ("move_friend", invited.id, t2) in st.w.calls


# ── шаги через порт подмен ───────────────────────────────────────────────────

def test_the_running_question_goes_through_the_hooks(st):
    """Подмена «идёт ли переезд» на экземпляре прежнего слоя доходит до тел модуля."""
    st.plant(_common.STATE_KEY, _common.STATE_RUNNING)
    dev = st.device(1, "a")
    twin = st.w.devices[st.mig._birth_twin(dev)]
    assert st.mig._greeting(twin) is not None
    st.w.running = False
    assert st.mig._greeting(twin) is None and st.mig.ready() is None
    assert st.mig.blocked_reason() != "" and st.mig._watch() == []


# ── факты вместо уведомлений ─────────────────────────────────────────────────

def test_the_greeting_goes_to_whoever_holds_the_config(st):
    st.plant(_common.STATE_KEY, _common.STATE_RUNNING)
    own = st.w.devices[st.mig._birth_twin(st.device(1, "a"))]
    lent = st.w.devices[st.mig._birth_twin(st.device(1, "b", friend_status="active", friend_tg_id=555))]
    lent.friend_status, lent.friend_tg_id = "active", 555
    assert st.mig._greeting(own) == _common.Greeting(to=7001, device="a")
    assert st.mig._greeting(lent) == _common.Greeting(to=555, device="b")
    st.w.clients[1].tg_id = None
    assert st.mig._greeting(own) is None, "профилю без Telegram некому сказать"


def test_watch_claims_the_first_handshake_once(st):
    st.plant(_common.STATE_KEY, _common.STATE_RUNNING)
    twin = st.w.devices[st.mig._birth_twin(st.device(1, "a"))]
    st.w.dump = [{"public_key": twin.public_key, "last_handshake": 1_800_000_000}]
    assert [g.device for g in st.mig._watch()] == ["a"]
    assert st.mig._watch() == [], "второй тик поздравил повторно"


def test_an_unread_interface_is_a_journal_line_not_an_error(st, caplog):
    st.plant(_common.STATE_KEY, _common.STATE_RUNNING)
    st.mig._birth_twin(st.device(1, "a"))
    st.w.refuse_dump = True
    with caplog.at_level(logging.WARNING, logger="awgbot.migration"):
        assert st.mig._watch() == []
    assert [r.name for r in caplog.records] == ["awgbot.migration"]


def test_readiness_is_reported_once_and_rearmed_when_the_window_closes(st):
    a = st.device(1, "a")
    st.mig._start()
    st.twin_of(a.id).last_handshake = 1
    p = st.mig.ready()
    assert p is not None and p.complete and st.key(_common.READY_ANNOUNCED) == "1"
    assert st.mig.ready() is None, "готовность доложена второй раз"
    st.w.running = False
    assert st.mig.ready() is None and st.key(_common.READY_ANNOUNCED) == ""


# ── финал и повышение ────────────────────────────────────────────────────────

def test_finish_closes_pairs_server_first_and_promotes(st):
    a = st.device(1, "a")
    st.mig._start()
    twin = st.twin_of(a.id)
    twin.last_handshake = 1
    removed, dropped, failed = st.mig._finish()
    assert (removed, dropped, failed) == (1, [], [])
    order = [c[0] for c in st.w.calls]
    assert order.index("remove") < order.index("merge") < order.index("delete")
    assert ("delete", a.id, "миграция") in st.w.calls and twin.twin_of is None
    assert st.key(_common.STATE_KEY) == _common.STATE_OFF and st.key(_common.PROMOTED_KEY) == NEW_IF
    assert st.key(_common.RESTART_KEY) == NEW_IF and order[-1] == "ssh"


def test_a_peer_that_does_not_go_keeps_the_pair_and_the_lever(st):
    a = st.device(1, "a")
    st.mig._start()
    st.w.refuse_remove = True
    removed, _dropped, failed = st.mig._finish()
    assert removed == 0 and failed == ["p1 — a"]
    assert st.key(_common.STATE_KEY) == _common.STATE_RUNNING and a.id in st.w.devices


@pytest.mark.parametrize("target, applied, write, prune", [
    (2, 1, (("applied", 2), ("target", 0)), True),
    (0, 1, (("target", 0),), False),
])
def test_promotion_raises_the_generation_only_with_a_target(st, target, applied, write, prune):
    st.w.target, st.w.applied = target, applied
    assert st.mig.promote() == NEW_IF
    assert ("generation", write) in st.w.calls
    assert ("retire", "awg0") in st.w.calls and (("prune",) in st.w.calls) is prune
    assert ("app.awg.protocol_id" in st.setup.values) is prune


def test_a_refused_retire_is_a_journal_line(st, caplog):
    st.w.refuse_retire = True
    with caplog.at_level(logging.WARNING, logger="awgbot.migration"):
        Migration.retire_interface(st.host, "awg0")
    assert len(caplog.records) == 1 and "awg0" in caplog.records[0].getMessage()


# ── подготовка ───────────────────────────────────────────────────────────────

def test_prepare_takes_the_first_free_name_and_subnet(st):
    st.w.available = False                               # второй интерфейс ещё не поднят
    got = st.mig._prepare()
    assert got == {"iface": "awg1", "subnet": "10.9.1.0/24", "port": "51821"}
    assert ("define", "awg1", "10.9.1", None) in st.w.calls


def test_prepare_rolls_the_interface_back_when_the_keys_are_not_written(st, monkeypatch):
    def refuse(key, value):
        raise OSError("read-only")
    monkeypatch.setattr(st.setup, "set_value", refuse)
    st.w.available = False                               # второй интерфейс ещё не поднят
    with pytest.raises(ServiceErrorMigration):
        st.mig._prepare()
    order = [c[0] for c in st.w.calls]
    assert order[-2:] == ["retire", "unlink"]
