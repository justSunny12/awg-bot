"""Отказы тел переезда, которые договор называет кодом по признаку исключения тела или
по шагу, который тело назвало: рычаг занят, резолвер, имя интерфейса, запись ключей,
строка двойника, резерв и пир при рождении двойника. Прежний слой получает прежние
исключения тех же классов; такт договора и такт прежнего слоя делят одну отметку
готовности.

Цена ошибки: отказ, опознанный по тексту, ломается правкой слов; отказ, опознанный не
тот (отказ отката или записи флага — как отказ пира), ведёт администратора чинить
службу хоста, когда она ни при чём; подробность без предела — отказ не проходит
провод; такт договора, не снявший отметку прежнего, — готовность докладывают дважды.
"""
from __future__ import annotations

import threading

import pytest

from awgbot.agent.migration import _common
from awgbot.agent.migration import api as migration_api
from awgbot.agent.migration import model as mm
from awgbot.agent.migration.ops import ServiceErrorMigration
from awgbot.proto.errors import ApiError
from awgbot.proto.ops import ops_of
from tests.migrationstand import NEW_IF, FacadeDown, Stand

pytestmark = pytest.mark.unit


@pytest.fixture
def st(tmp_path):
    s = Stand(tmp_path / "m.db")
    yield s
    s.close()


def _refused(call) -> dict:
    with pytest.raises(ApiError) as e:
        call()
    assert e.value.name == "failed", e.value
    return dict(e.value.data)


# ── рычаг занят ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("op", ["start", "cancel", "finish"])
def test_a_busy_lever_is_the_busy_code(st, op):
    """Пока идёт другой процесс переезда, действие договора — отказ `busy`, не второй заход."""
    st.device(1, "a")
    st.plant(_common.STATE_KEY, _common.STATE_RUNNING)
    st.w.gate = threading.Event()
    t = threading.Thread(target=st.mig._start)
    t.start()
    try:
        assert st.w.entered.wait(5)
        assert _refused(getattr(st.mig, op)) == {"why": mm.BUSY, "doing": "запускается"}   # что идёт — для слов
        with pytest.raises(ServiceErrorMigration):
            getattr(st.mig, f"_{op}")()                  # прежний слой — прежним отказом
    finally:
        st.w.gate.set()
        t.join(5)
    assert sum(1 for d in st.w.devices.values() if d.twin_of is not None) == 1


# ── включение: резолвер ──────────────────────────────────────────────────────

@pytest.mark.parametrize("text, detail", [("DUMMY-resolver-down", "DUMMY-resolver-down"),
                                          ("x" * 2000, "x" * mm.DETAIL_MAX)])
def test_a_resolver_that_did_not_start_is_the_resolver_code(st, monkeypatch, text, detail):
    def refuse(prefix):
        raise RuntimeError(text)
    st.device(1, "a")
    monkeypatch.setattr(st.ports.resolver, "on_start", refuse)
    assert _refused(st.mig.start) == {"why": mm.RESOLVER, "detail": detail}
    assert not any(c[0] == "create" for c in st.w.calls), "двойники рождены без резолвера"
    with pytest.raises(ServiceErrorMigration) as e:
        st.mig._start()
    assert text in str(e.value) and len(e.value.args) == 1, "прежние слова — с причиной целиком"


# ── подготовка: запись ключей ────────────────────────────────────────────────

def test_keys_that_were_not_written_are_the_settings_code_and_the_interface_is_rolled_back(st, monkeypatch):
    def refuse(key, value):
        raise OSError("DUMMY-read-only")
    st.w.available = False
    monkeypatch.setattr(st.setup, "set_value", refuse)
    assert _refused(lambda: st.mig.prepare(None, "")) == {"why": mm.SETTINGS, "detail": "DUMMY-read-only"}
    assert ("retire", NEW_IF) in st.w.calls and ("unlink", NEW_IF) in st.w.calls
    with pytest.raises(ServiceErrorMigration) as e:
        st.mig._prepare()
    assert "DUMMY-read-only" in str(e.value)


# ── двойник по номеру устройства ─────────────────────────────────────────────

def test_a_refused_twin_row_is_the_conflict_code(st):
    dev = st.device(1, "a")
    st.w.conflict = True
    assert _refused(lambda: st.mig.birth_twin(dev.id)) == {"why": mm.CONFLICT}
    with pytest.raises(ServiceErrorMigration):
        st.mig._birth_twin(dev)


@pytest.mark.parametrize("away, why", [(True, mm.AWAY), (False, mm.HOSTING)])
def test_a_twin_row_refused_by_the_reserve_is_its_code(st, away, why):
    dev = st.device(1, "a")
    st.w.conflict, st.w.refusal, st.w.away = True, LookupError("DUMMY-following"), away
    assert _refused(lambda: st.mig.birth_twin(dev.id)) == {"why": why, "peer": "DUMMY-peer"}   # имя — для слов
    with pytest.raises(LookupError) as e:
        st.mig._birth_twin(dev)
    assert e.value is st.w.refusal, "прежний слой — отказ резерва как есть"


@pytest.mark.parametrize("text, detail", [("DUMMY-no-interface", "DUMMY-no-interface"),
                                          ("y" * 2000, "y" * mm.DETAIL_MAX)])
def test_a_peer_the_host_service_refused_is_the_peer_code(st, monkeypatch, text, detail):
    def refuse(public_key, psk, address, iface):
        raise FacadeDown(text)
    dev = st.device(1, "a")
    monkeypatch.setattr(st.ports.peers, "add", refuse)
    assert _refused(lambda: st.mig.birth_twin(dev.id)) == {"why": mm.PEER, "detail": detail}
    assert not any(d.twin_of == dev.id for d in st.w.devices.values()), "строка двойника без пира"
    with pytest.raises(FacadeDown):
        st.mig._birth_twin(dev)


def test_a_failed_routing_flag_is_not_the_peer(st, monkeypatch):
    """Запись флага маршрутизации идёт до пира в том же блоке отката: её отказ — как есть."""
    real = st.ports.devices.update

    def update(device, **fields):
        if "routing_on" in fields:
            raise FacadeDown("DUMMY-db")
        real(device, **fields)
    dev = st.device(1, "a")
    monkeypatch.setattr(st.ports.devices, "update", update)
    with pytest.raises(FacadeDown):
        st.mig.birth_twin(dev.id)


def test_a_failed_rollback_after_the_peer_is_not_the_peer(st, monkeypatch):
    """Откат строки после отказа пира сам отказал — уходит его отказ, а не код пира."""
    def delete(device, archive_reason):
        raise FacadeDown("DUMMY-delete")
    dev = st.device(1, "a")
    st.w.refuse_add = True
    monkeypatch.setattr(st.ports.devices, "delete", delete)
    with pytest.raises(FacadeDown) as e:
        st.mig.birth_twin(dev.id)
    assert str(e.value) == "DUMMY-delete"


def test_a_refusal_before_the_row_passes_as_is(st, monkeypatch):
    def refuse(iface):
        raise FacadeDown("DUMMY-psk")
    dev = st.device(1, "a")
    monkeypatch.setattr(st.ports.peers, "psk", refuse)
    with pytest.raises(FacadeDown):
        st.mig.birth_twin(dev.id)


# ── такт: одна отметка готовности ────────────────────────────────────────────

def _ready_cohort(st: Stand) -> None:
    a = st.device(1, "a")
    st.mig._start()
    st.twin_of(a.id).last_handshake = 1


def test_after_the_contract_tick_the_previous_one_does_not_report_readiness_again(st):
    _ready_cohort(st)
    assert st.mig.watch().ready == mm.Progress(1, 1, 1, 1, complete=True)
    assert st.mig.ready() is None


def test_after_the_previous_tick_the_contract_one_does_not_report_readiness_again(st):
    _ready_cohort(st)
    assert st.mig.ready() is not None
    assert st.mig.watch().ready is None


# ── договор называет свои коды ───────────────────────────────────────────────

REASONS = (mm.AWAY, mm.HOSTING, mm.BLOCKED, mm.NOT_PREPARED, mm.NOT_RUNNING, mm.PORT, mm.SUBNET, mm.SCRIPT,
           mm.NO_DEVICE, mm.BUSY, mm.RESOLVER, mm.NO_NAME, mm.SETTINGS, mm.CONFLICT, mm.PEER)


@pytest.mark.parametrize("why", REASONS)
def test_every_reason_is_named_by_an_operation(why):
    import re
    docs = " ".join(fn.__doc__ or "" for fn in ops_of(migration_api.Api, "migration").values())
    assert re.search(rf"(?<![\w-]){why}(?![\w-])", docs), why
