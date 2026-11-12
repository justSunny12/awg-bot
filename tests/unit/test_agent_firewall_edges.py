"""Края политики пробы у модуля файервола агента (`agent/firewall/_trial.py`):
повтор подтверждения после падения, отказ службы хоста после принятой таблицы,
запись, закрытая другим в окне подтверждения, неотданные итоги нескольких проб,
проба в ядре без записи, номер «идущая, какая есть», канал без актора.

Цена ошибки: подтверждённая проба с возвращёнными настройками — фильтр стоит,
а настройки говорят «выключен», и ближайшая сверка его снимает молча; откат
после сорвавшегося подтверждения, оставивший настройки новыми, — «отменено»
при включённом фильтре; итог пробы, затёртый следующей, — сообщение с кнопкой
отката висит в чате навсегда; сужение списка с терминала без пробы — ошибка в
адресе запирает сервер.
"""
from __future__ import annotations

import pytest

from awgbot.agent.firewall import model as m
from awgbot.agent.firewall.ops import Refused
from awgbot.proto.errors import ApiError
from tests.fwstand import Stand

pytestmark = pytest.mark.unit

A, B = "203.0.113.7", "198.51.100.0/24"


@pytest.fixture()
def st(tmp_path):
    stand = Stand(tmp_path / "fw.db")
    yield stand
    stand.close()


def _why(e: pytest.ExceptionInfo) -> object:
    return e.value.data.get("why")


def _on(st: Stand, *allow: str) -> None:
    st.settings.list, st.settings.on = list(allow), True
    assert st.fw.sync() == "applied"


def _crash_after_settings(st: Stand, trial: int) -> None:
    """Подтверждение оборвано сразу после записи настроек: отметка стоит, таблица не принята."""
    def crash() -> None:
        if st.settings.on:
            raise KeyboardInterrupt
    st.settings.watch = crash
    with pytest.raises(KeyboardInterrupt):
        st.fw.confirm(trial)
    st.settings.watch = None


# ── подтверждение: отказы и повторы ──────────────────────────────────────────

def test_a_refused_end_of_the_trial_after_the_accepted_table_is_still_a_confirmation(st):
    trial = st.fw.trial_start([A], 60)
    st.core.refuse["host_try_end"] = Refused("busy", "", "", "host_try_end")
    end = st.fw.confirm(trial.id)
    assert end.outcome == "confirmed" and (st.settings.list, st.settings.on) == ([A], True), \
        "таблица принята, а настройки возвращены"
    assert st.core.accepted.filter and st.fw.sync() == "ok"


def test_a_confirm_repeated_after_a_crash_goes_straight_to_the_placement(st):
    _on(st, A, B)
    trial = st.fw.trial_start([A], 60)
    _crash_after_settings(st, trial.id)
    again = st.module(st.kernel)
    end = again.confirm(trial.id)
    assert end.outcome == "confirmed", "повтор подтверждения после падения дал не «подтверждена»"
    assert st.settings.list == [A] and list(st.core.accepted.ssh_allow4) == [f"{A}/32"]


def test_a_refused_repeat_after_a_crash_returns_the_settings_of_before_the_trial(st):
    _on(st, A, B)
    trial = st.fw.trial_start([A], 60)
    _crash_after_settings(st, trial.id)
    st.core.refuse["host_put"] = Refused("failed", "check", "DUMMY", "host_put")
    with pytest.raises(ApiError) as e:
        st.fw.confirm(trial.id)
    assert _why(e) == m.NOT_ACCEPTED and e.value.data["op"] == "host_put"
    assert (st.settings.list, st.settings.on) == ([A, B], True), "настройки не вернулись к тем, что были до пробы"
    assert st.fw.trial() is not None and st.fw.confirm(trial.id).outcome == "confirmed"


def test_a_rollback_after_a_crashed_confirm_returns_the_settings(st):
    trial = st.fw.trial_start([A], 60)                   # фильтра не было
    _crash_after_settings(st, trial.id)
    got = st.fw.rollback(trial.id)
    assert got.fresh and got.end.outcome == "rolled"
    assert (st.settings.list, st.settings.on) == ([], False), "откат оставил настройки сорвавшегося подтверждения"
    assert not st.core.live().filter and got.end.now is None


def test_switching_off_after_a_crashed_confirm_returns_the_list(st):
    _on(st, A, B)
    trial = st.fw.trial_start([A], 60)
    _crash_after_settings(st, trial.id)
    off = st.fw.disable()
    assert off.trial is not None and off.trial.outcome == "rolled" and off.refused is None
    assert (st.settings.list, st.settings.on) == ([A, B], False), "выключение оставило список сорвавшегося подтверждения"


def test_a_record_closed_by_the_watcher_keeps_its_settings_when_the_own_placement_is_refused(st):
    """Наблюдатель настроек поставил таблицу и закрыл запись «подтверждена»; своя постановка
    подтверждения после этого получила отказ. Настройки — подтверждённые, ответ — её итогом."""
    trial = st.fw.trial_start([A], 60)

    def watcher() -> None:
        if st.settings.on and st.fw.trial() is not None:
            st.fw.sync()
            st.core.refuse["host_put"] = Refused("busy", "", "", "host_put")
    st.settings.watch = watcher
    end = st.fw.confirm(trial.id)
    st.settings.watch = None
    assert end.outcome == "confirmed" and (st.settings.list, st.settings.on) == ([A], True), \
        "настройки возвращены при записи «подтверждена»"
    assert st.core.accepted.filter


# ── неотданные итоги ─────────────────────────────────────────────────────────

def test_the_outcome_of_the_previous_trial_is_not_lost_under_the_next_one(st):
    first = st.fw.trial_start([A], 60)
    st.tick(61)                                          # срок вышел, такта не было
    second = st.fw.trial_start([A, B], 60)               # закрывает прежнюю: её итог никто не получил
    assert st.fw.confirm(second.id).outcome == "confirmed"
    assert [(e.id, e.outcome) for e in st.fw.tick()] == [(first.id, "expired")], "итог прежней пробы затёрт следующей"
    assert st.fw.told(first.id) and st.fw.tick() == [] and not st.fw.told(first.id)


def test_two_untold_outcomes_are_both_given_by_the_tick(st):
    first = st.fw.trial_start([A], 60)
    st.tick(61)
    second = st.fw.trial_start([A, B], 60)
    st.src.awg_ports.append(51821)
    st.fw.sync()                                         # постановка в окне: вторая оборвана, итог никому
    assert [(e.id, e.outcome) for e in st.fw.tick()] == [(first.id, "expired"), (second.id, "cut")]
    assert st.fw.told(second.id) and [e.id for e in st.fw.tick()] == [first.id]
    assert st.fw.told(first.id) and st.fw.tick() == []


def test_an_untold_outcome_taken_by_a_rollback_is_not_given_twice(st):
    trial = st.fw.trial_start([A], 60)
    st.src.awg_ports.append(51821)
    st.fw.sync()                                         # оборвана постановкой: итог ждёт такта
    got = st.fw.rollback(trial.id)
    assert got.fresh and got.end.outcome == "cut", "итог, которого никто не получил, откат счёл сообщённым"
    assert st.fw.tick() == [], "итог отдан и откатом, и тактом"
    assert not st.fw.rollback(trial.id).fresh


# ── начало пробы ─────────────────────────────────────────────────────────────

def test_a_trial_running_in_the_host_without_a_record_refuses_a_second_one(st):
    st.fw.sync()
    st.core.host_try(st.fw.spec(allow=[A], filter=True).host, 60)   # другой процесс: запись ещё не легла
    was = st.core.trying
    with pytest.raises(ApiError) as e:
        st.fw.trial_start([B], 60)
    assert _why(e) == m.TRIAL_RUNNING and st.core.trying == was, "вторая постановка подменила чужую пробную таблицу"
    assert st.fw.trial() is None


# ── номер «идущая, какая есть» ───────────────────────────────────────────────

def test_zero_means_the_running_trial_for_confirm_and_rollback(st):
    st.fw.trial_start([A], 60)
    assert st.fw.confirm(0).outcome == "confirmed"
    st.fw.trial_start([A, B], 60)
    assert st.fw.rollback(0).end.outcome == "rolled"
    back = st.fw.rollback(0)
    assert not back.fresh and back.end.outcome == "rolled", "без идущей пробы откат без номера — итог прошлой"
    with pytest.raises(ApiError) as e:
        st.fw.confirm(0)
    assert _why(e) == m.TRIAL_GONE and "outcome" not in e.value.data


def test_a_rollback_without_any_trial_ever_is_refused(st):
    for number in (0, 7):
        with pytest.raises(ApiError) as e:
            st.fw.rollback(number)
        assert _why(e) == m.TRIAL_GONE
    assert not st.fw.trial_attach(0, 5)


# ── канал и сужение списка ───────────────────────────────────────────────────

@pytest.mark.parametrize("actor", [None, "system:legacy", "cli:root", "apikey:k1"])
def test_narrowing_goes_by_a_trial_unless_the_call_is_from_the_chat(st, actor):
    _on(st, A, B)
    st.actor = actor
    got = st.fw.allow_remove([B])
    assert got.trial is not None and st.settings.list == [A, B], f"сужение от {actor} записано сразу, без пробы"


@pytest.mark.parametrize("actor", ["cli:root", "telegram:7"])
def test_with_the_filter_off_removing_is_at_once_and_the_last_address_may_go(st, actor):
    st.settings.list = [A]
    st.fw.sync()
    st.actor = actor
    got = st.fw.allow_remove([A])
    assert got.trial is None and got.allow == [] and st.settings.list == []
    assert "host_try" not in st.core.calls
