"""Модуль файервола агента (`agent/firewall`): проба, чей срок вышел, а
принятая таблица в ядро не вернулась, и запись пробы, ещё занятая стартом,
которую закрыла постановка соседа.

Цена ошибки:
- итог «срок вышел, возвращено прежнее», пока в ядре пробный список, —
  человек считает вход прежним, а он под непроверенным фильтром;
- новая проба поверх такой, принятая которой так и не встала, — непроверенный
  список стоит дальше под видом новой пробы;
- постановка соседа в окне старта — два сообщения об одной несостоявшейся
  пробе (отказ старта и итог такта о пробе, о начале которой не сказано) и
  сдвинутый номер следующей.

Служба хоста — подставная (`tests/fwstand.py`): признак `stuck` — возврат
принятой по сроку не встаёт, пока тест его не снимет (так выглядит такт
службы хоста, вернувший принятую).
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from awgbot.agent.firewall import _put
from awgbot.agent.firewall import model as m
from awgbot.agent.firewall.ops import Refused
from awgbot.proto.errors import ApiError
from tests.fwstand import Stand

pytestmark = pytest.mark.unit

A, B = "203.0.113.7", "198.51.100.0/24"
BUSY = Refused("failed", "", "nft: Error: busy", "host_try_end")


@pytest.fixture()
def st(tmp_path):
    stand = Stand(tmp_path / "fw.db")
    yield stand
    stand.close()


def _spent(st: Stand) -> None:
    """Проба №1 на 60 с; срок вышел, а принятая в ядро не вернулась."""
    st.core.stuck = True
    st.fw.trial_start([A], 60, "ivan")
    st.tick(61)
    assert st.core.host_state().try_over


# ── такт ─────────────────────────────────────────────────────────────────────

def test_the_tick_tells_nothing_until_the_accepted_table_is_back(st):
    _spent(st)
    assert st.fw.tick() == [] and st.fw.tick() == []
    assert st.fw.trial() is not None and st.fw.last() is None, "проба закрыта раньше возврата"
    st.core.stuck = False                                # такт службы хоста вернул принятую
    ends = st.fw.tick()
    assert [(e.id, e.outcome, e.told) for e in ends] == [(1, "expired", False)]
    assert st.fw.trial() is None


def test_without_a_failed_return_the_tick_tells_at_once(st):
    st.fw.trial_start([A], 60, "ivan")
    st.tick(61)
    assert [e.outcome for e in st.fw.tick()] == ["expired"]


# ── новая проба поверх ──────────────────────────────────────────────────────

def test_a_new_trial_is_refused_while_the_accepted_table_does_not_come_back(st):
    _spent(st)
    st.core.calls.clear()
    st.core.refuse["host_try_end"] = BUSY
    with pytest.raises(ApiError) as e:
        st.fw.trial_start([B], 60, "ivan")
    assert (e.value.name, e.value.data.get("op"), e.value.data.get("code")) == ("unavailable", "host_try_end", "failed")
    assert "host_try" not in st.core.calls, "проба поставлена поверх невернувшейся принятой"
    assert st.fw.trial() is not None and st.fw.trial().id == 1 and st.fw.last() is None
    assert st.fw.tick() == []


def test_a_new_trial_first_returns_the_accepted_table_and_gets_its_own_term(st):
    _spent(st)
    st.core.calls.clear()
    trial = st.fw.trial_start([B], 60, "ivan")
    assert st.core.calls.index("host_try_end") < st.core.calls.index("host_try")
    assert trial.id == 2 and st.core.until == st.at + timedelta(seconds=60)
    st.core.stuck = False
    ends = st.fw.tick()
    assert [(e.id, e.outcome) for e in ends] == [(1, "expired")], "итог прежней — после возврата, один раз"
    assert st.fw.trial().id == 2


# ── действия человека над такой пробой ──────────────────────────────────────

def _confirm(st):
    return st.fw.confirm(1)


def _rollback(st):
    return st.fw.rollback(1, "ivan").end


def _disable(st):
    return st.fw.disable("ivan").trial


@pytest.mark.parametrize("act", [_confirm, _rollback, _disable], ids=["confirm", "rollback", "disable"])
def test_an_action_on_a_spent_trial_first_returns_the_accepted_table(st, act):
    _spent(st)
    st.core.refuse["host_try_end"] = BUSY
    with pytest.raises(ApiError) as e:
        act(st)
    assert (e.value.name, e.value.data.get("op")) == ("unavailable", "host_try_end")
    assert st.fw.trial() is not None and st.fw.last() is None, "итог сказан раньше возврата"
    end = act(st)
    assert (end.id, end.outcome) == (1, "expired")
    assert st.core.live() == st.core.accepted
    assert st.fw.tick() == [], "итог отдан действием — такт его не повторяет"


# ── постановка соседа в окне старта ─────────────────────────────────────────

@pytest.mark.parametrize("neighbour", [False, True])
def test_a_neighbour_put_in_the_start_window_drops_the_claim_quietly(st, neighbour):
    st.fw.sync()
    real = st.core.host_try

    def try_then_neighbour(spec, seconds):
        real(spec, seconds)
        if neighbour:
            st.src.awg_ports = [51821]                   # состав сети сменился — сосед ставит другую таблицу
            _put.put(st.fw, st.fw.spec().host)
    st.core.host_try = try_then_neighbour
    try:
        st.fw.trial_start([A], 60, "ivan")
        started = True
    except ApiError as e:
        assert e.data.get("why") == m.TRIAL_GONE
        started = False
    st.core.host_try = real
    assert started is not neighbour
    if neighbour:
        assert st.fw.tick() == [], "итог пробы, о начале которой не сказано"
        assert st.fw.trial() is None and st.fw.last() is None
        assert st.fw.trial_start([A], 60, "ivan").id == 1, "номер следующей пробы сдвинулся"
    else:
        assert st.fw.trial().id == 1
