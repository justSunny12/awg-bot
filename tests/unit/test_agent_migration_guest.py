"""Переезд профилей на гостевом экземпляре: действия договора над хостом (`prepare`,
`start`, `cancel`, `finish`) отказывают кодом `guest` первым шагом — до резерва, до
тела, до службы хоста; чтения договора гостю открыты, как его прежние методы; двойник
устройству, выданному в окне переезда, гость рождает, как основа.

Цена ошибки: гостевой экземпляр поднимает второй интерфейс, рождает двойников или
закрывает пары на чужом хосте, а отказ приходит кодом резерва или скрипта — или
приходит после того, как тело уже записало своё.
"""
from __future__ import annotations

import pytest

from awgbot.agent.migration import _common
from awgbot.agent.migration import model as mm
from awgbot.proto.errors import ApiError
from tests.migrationstand import Stand

pytestmark = pytest.mark.unit


@pytest.fixture
def st(tmp_path):
    s = Stand(tmp_path / "m.db")
    yield s
    s.close()


def _ready(st: Stand, op: str):
    """Обстановка, в которой действие на основе пошло бы в тело; вызов действия."""
    st.device(1, "a", seen_days=1)
    if op == "prepare":
        st.w.available = False
        return lambda: st.mig.prepare(None, "")
    if op in ("cancel", "finish"):
        st.plant(_common.STATE_KEY, _common.STATE_RUNNING)
    return getattr(st.mig, op)


@pytest.mark.parametrize("op", ["prepare", "start", "cancel", "finish"])
def test_the_guest_refuses_the_host_actions_before_the_reserve_and_the_body(st, op):
    call = _ready(st, op)
    before = (dict(st.w.devices), set(st.w.cohort), st.key(_common.STATE_KEY), list(st.kinds))
    st.w.guest = True
    with pytest.raises(ApiError) as e:
        call()
    assert e.value.name == "failed" and dict(e.value.data) == {"why": mm.GUEST}
    assert st.w.calls == [], "гость дошёл до резерва, тела или службы хоста"
    assert (dict(st.w.devices), set(st.w.cohort), st.key(_common.STATE_KEY), list(st.kinds)) == before
    assert st.setup.values == {}, "гость записал настройки"


def test_on_the_main_the_same_actions_still_reach_the_body(st):
    """Без отметки гостя действие идёт как прежде: проверка гостя ничего не отнимает у основы."""
    call = _ready(st, "start")
    got = call()
    assert got.started is True and ("away?",) in st.w.calls


def test_the_guest_births_a_twin_for_a_device_issued_in_the_window(st):
    """Устройство, выданное гостем в окне переезда, получает двойника, как у основы:
    отказ здесь оставил бы человека с конфигом, которого после отмены переезда нет."""
    dev = st.device(1, "a", seen_days=1)
    st.plant(_common.STATE_KEY, _common.STATE_RUNNING)
    st.w.guest = True
    twin = st.mig.birth_twin(dev.id)
    assert st.w.devices[twin].twin_of == dev.id
    assert st.mig.birth_twin(dev.id) == twin, "второй двойник на то же устройство"


def test_the_reads_stay_open_to_the_guest(st):
    st.device(1, "a", seen_days=1)
    st.mig._start()
    st.w.guest = True
    assert st.mig.state().stage == "running"
    assert st.mig.progress().devices_total == 1
    assert [n.device for n in st.mig.pending()] == ["a"]
    assert st.mig.overview().rows and st.mig.start_preview() is not None
    assert st.mig.finish_preview() is not None and st.mig.moved_devices() == []
    assert st.mig.orphans() == []
