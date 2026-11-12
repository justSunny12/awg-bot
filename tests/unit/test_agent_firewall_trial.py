"""Проба и постановка таблицы у модуля файервола агента (`agent/firewall`):
настройки не меняются до подтверждения, постановка в окне пробы закрывает её
запись, отметка подтверждения отличает «подтверждена» от «оборвана», итог
сообщается один раз.

Цена ошибки: подтверждённая проба с итогом «оборвана» — человеку сказано «не
применено», а фильтр включён; оборванная проба с итогом «подтверждена» —
наоборот, он считает себя за фильтром, которого нет; итог, закрытый постановкой
другого модуля и не дошедший до такта, — сообщение о пробе висит в чате
вечно; запись настроек до конца пробы — ошибка в адресах запирает сервер.
"""
from __future__ import annotations

import json

import pytest

from awgbot.agent.firewall import model as m
from awgbot.agent.firewall.ops import Refused
from awgbot.agent.firewall.store import LAST, TRIAL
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
    """Фильтр включён со списком `allow`, таблица принята."""
    st.settings.list, st.settings.on = list(allow), True
    assert st.fw.sync() == "applied"


# ── проба: настройки и ядро ─────────────────────────────────────────────────

def test_a_trial_puts_the_table_for_a_term_and_leaves_the_settings(st):
    trial = st.fw.trial_start([A], 60, "ivan")
    assert (st.settings.list, st.settings.on) == ([], False), "проба записала настройки"
    assert st.core.live().filter and list(st.core.live().ssh_allow4) == [f"{A}/32"]
    assert st.core.accepted is not None and not st.core.accepted.filter, "без принятой таблицы пробе некуда возвращаться"
    assert (trial.id, trial.kind, trial.was, trial.by) == (1, "on", None, m.By("terminal", "ivan"))
    assert st.fw.trial() == trial and st.fw.due() is not None and st.fw.last() is None


def test_a_second_trial_is_refused_while_the_first_runs(st):
    st.fw.trial_start([A], 60)
    with pytest.raises(ApiError) as e:
        st.fw.trial_start([B], 60)
    assert _why(e) == m.TRIAL_RUNNING and st.fw.trial().allow == [A]


def test_an_entry_out_of_shape_starts_nothing(st):
    with pytest.raises(ApiError) as e:
        st.fw.trial_start(["not an address"], 60)
    assert _why(e) == m.ENTRY and st.fw.trial() is None and "host_try" not in st.core.calls


def test_confirm_writes_the_settings_and_accepts_the_table(st):
    trial = st.fw.trial_start([A], 60)
    end = st.fw.confirm(trial.id)
    assert (end.outcome, end.now, end.told) == ("confirmed", [A], True), "итог в ответе сообщает вызывающий"
    assert st.fw.tick() == [], "такт повторил итог, уже отданный в ответе"
    assert (st.settings.list, st.settings.on) == ([A], True)
    assert st.core.accepted.filter and st.core.live() == st.core.accepted and st.fw.trial() is None


def test_rollback_ends_the_trial_and_names_who_did_it(st):
    trial = st.fw.trial_start([A], 60)
    st.actor = "telegram:7"
    got = st.fw.rollback(trial.id)
    assert got.fresh and (got.end.outcome, got.end.ended_by, got.end.now) == ("rolled", m.By("chat", ""), None)
    assert not st.core.live().filter and st.settings.on is False
    again = st.fw.rollback(trial.id)
    assert not again.fresh and again.end.outcome == "rolled", "повторный откат закрытой пробы — её итог, без действий"


def test_the_term_runs_out_and_the_tick_tells_it_once(st):
    trial = st.fw.trial_start([A], 60)
    st.tick(61)
    [end] = st.fw.tick()
    assert (end.id, end.outcome, end.told) == (trial.id, "expired", False)
    assert [e.id for e in st.fw.tick()] == [trial.id], "недоставленный итог такт отдаёт снова"
    assert st.fw.told(trial.id) and st.fw.tick() == [] and not st.fw.told(trial.id)
    assert st.fw.last().told


def test_confirm_after_the_term_gives_the_outcome_and_changes_nothing(st):
    trial = st.fw.trial_start([A], 60)
    st.tick(61)
    assert st.fw.confirm(trial.id).outcome == "expired" and st.settings.on is False
    with pytest.raises(ApiError) as e:
        st.fw.confirm(trial.id)
    assert _why(e) == m.TRIAL_GONE and e.value.data.get("outcome") == "expired"


def test_a_foreign_number_touches_neither_the_running_trial_nor_the_settings(st):
    st.fw.trial_start([A], 60)
    with pytest.raises(ApiError) as e:
        st.fw.confirm(99)
    assert _why(e) == m.TRIAL_GONE and st.fw.trial() is not None and st.settings.on is False
    with pytest.raises(ApiError) as e:
        st.fw.rollback(99)
    assert _why(e) == m.TRIAL_GONE and st.fw.trial() is not None


# ── одна постановка закрывает пробу ──────────────────────────────────────────

def test_a_placement_by_another_module_in_the_window_cuts_the_trial_and_closes_its_record(st):
    trial = st.fw.trial_start([A], 60)
    st.src.awg_ports.append(51821)                       # состав сети сменился: сверка ставит другую таблицу
    assert st.fw.sync() == "nat"
    assert st.fw.trial() is None, "постановка сняла пробу в ядре, а запись осталась"
    assert "host_state" not in st.core.calls[-1:], "итог узнан не постановкой, а опросом"
    [end] = st.fw.tick()
    assert (end.id, end.outcome, end.now) == (trial.id, "cut", None)
    with pytest.raises(ApiError) as e:
        st.fw.confirm(trial.id)
    assert _why(e) == m.TRIAL_GONE and e.value.data.get("outcome") == "cut", "оборванную пробу можно подтвердить"


def test_a_placement_of_the_same_table_leaves_the_trial_running(st):
    trial = st.fw.trial_start([A], 60)
    assert st.fw.sync() == "ok" and st.fw.trial() == trial and st.core.live().filter


def test_the_settings_watcher_placing_the_table_in_the_window_of_a_confirm_does_not_cut_it(st):
    """Наблюдатель настроек бота ставит таблицу сразу после записи настроек — раньше самой
    подтверждающей постановки. Она снимает пробу в ядре; запись закрывается «подтверждена»."""
    trial = st.fw.trial_start([A], 60)
    seen: list[str] = []

    def watcher() -> None:
        if st.settings.on:                               # настройки записаны целиком — как после записи файла
            seen.append(st.fw.sync())
    st.settings.watch = watcher
    end = st.fw.confirm(trial.id)
    assert "applied" in seen, "подготовка: наблюдатель не поставил таблицу в окне"
    assert end.outcome == "confirmed" and st.fw.last().outcome == "confirmed"
    assert st.fw.tick() == [], "запись закрыл наблюдатель, итог ушёл в ответе — такт его повторил"


def test_a_crash_between_the_settings_and_the_placement_ends_confirmed_by_the_next_sync(st):
    trial = st.fw.trial_start([A], 60)
    st.core.refuse["host_put"] = Refused("unavailable")

    def crash() -> None:
        if st.settings.on:
            raise KeyboardInterrupt                      # процесс убит сразу после записи настроек
    st.settings.watch = crash
    with pytest.raises(KeyboardInterrupt):
        st.fw.confirm(trial.id)
    st.settings.watch = None
    st.core.refuse.clear()
    assert json.loads(st.key(TRIAL))["phase"] == "confirming" and st.settings.on
    again = st.module(st.kernel)                         # новый процесс: сверка на старте
    assert again.sync() == "applied"
    assert again.last().outcome == "confirmed", "проба подтверждена, а записана оборванной"


def test_a_crash_in_the_window_and_the_term_running_out_before_the_restart_is_still_confirmed(st):
    trial = st.fw.trial_start([A], 60)

    def crash() -> None:
        if st.settings.on:
            raise KeyboardInterrupt
    st.settings.watch = crash
    with pytest.raises(KeyboardInterrupt):
        st.fw.confirm(trial.id)
    st.settings.watch = None
    st.tick(120)                                         # срок вышел: служба хоста вернула прежнюю принятую
    again = st.module(st.kernel)
    assert again.sync() == "applied" and again.trial() is not None, "постановка без пробы в ядре записи не закрывает"
    assert [e.outcome for e in again.tick()] == ["confirmed"]


def test_a_refused_placement_at_confirm_returns_the_settings_and_keeps_the_trial(st):
    trial = st.fw.trial_start([A], 60)
    st.core.refuse["host_put"] = Refused("failed", "check", "nft: syntax error")
    with pytest.raises(ApiError) as e:
        st.fw.confirm(trial.id)
    assert _why(e) == m.NOT_ACCEPTED and "syntax error" in str(e.value.data.get("detail"))
    assert (st.settings.list, st.settings.on) == ([], False) and st.fw.trial() == trial
    assert "phase" not in json.loads(st.key(TRIAL)), "отметка подтверждения осталась после отказа"
    assert st.fw.confirm(trial.id).outcome == "confirmed", "подтверждение нельзя повторить"


def test_a_list_edited_during_the_trial_cuts_it_at_confirm(st):
    _on(st, A, B)
    trial = st.fw.trial_start([A], 60)
    assert trial.kind == "list" and trial.was == [A, B]
    st.settings.list = [A, B, "192.0.2.1"]               # правка из чата в окне пробы
    end = st.fw.confirm(trial.id)
    assert end.outcome == "cut" and st.settings.list == [A, B, "192.0.2.1"], "подтверждение записало список поверх правки"


# ── выключение, список ───────────────────────────────────────────────────────

def test_switching_the_filter_off_ends_the_running_trial_first(st):
    _on(st, A, B)
    trial = st.fw.trial_start([A], 60)
    st.actor = "telegram:7"
    off = st.fw.disable()
    assert off.trial is not None and (off.trial.id, off.trial.outcome, off.trial.ended_by) == \
        (trial.id, "rolled", m.By("chat", ""))
    assert st.settings.on is False and not st.core.live().filter and off.trial.now == [A, B]
    assert st.fw.disable().trial is None, "выключение без пробы назвало пробу"


def test_removing_an_address_goes_at_once_from_the_chat_and_by_a_trial_from_the_terminal(st):
    _on(st, A, B)
    st.actor = "telegram:7"
    got = st.fw.allow_remove([B])
    assert got.trial is None and st.settings.list == [A] and list(st.core.accepted.ssh_allow4) == [f"{A}/32"]
    st.settings.list = [A, B]
    st.fw.sync()
    st.actor = "cli:root"
    got = st.fw.allow_remove([B])
    assert got.trial is not None and got.trial.seconds == 180 and st.settings.list == [A, B], \
        "с терминала сужение записано сразу"
    assert got.allow == [A] and list(st.core.live().ssh_allow4) == [f"{A}/32"]


def test_the_last_address_and_an_absent_one_are_refused(st):
    _on(st, A)
    with pytest.raises(ApiError) as e:
        st.fw.allow_remove([A])
    assert _why(e) == m.LAST_ADDRESS
    with pytest.raises(ApiError) as e:
        st.fw.allow_remove([B])
    assert _why(e) == m.ABSENT and st.settings.list == [A]


def test_enabling_without_addresses_is_refused_and_a_refused_placement_takes_the_setting_back(st):
    with pytest.raises(ApiError) as e:
        st.fw.enable()
    assert _why(e) == m.NO_ADDRESS
    st.settings.list = [A]
    st.core.refuse["host_put"] = Refused("unavailable")
    with pytest.raises(ApiError) as e:
        st.fw.enable()
    assert e.value.name == "unavailable" and st.settings.on is False
    st.fw.enable()
    assert st.settings.on and st.core.accepted.filter


def test_without_the_filter_the_admin_devices_are_not_in_the_table(st):
    st.settings.list = [A]
    st.fw.sync()
    assert list(st.core.accepted.tunnel_admin4) == []
    st.fw.enable()
    assert list(st.core.accepted.tunnel_admin4) == ["10.8.1.2"]


# ── запись прежних сборок ────────────────────────────────────────────────────

def test_a_closed_record_of_a_former_build_is_told_already(st):
    st.plant(LAST, json.dumps({"id": 4, "until": 1.0, "seconds": 60, "allow": [A], "was": None,
                               "by": {"channel": "ssh", "user": "ivan"}, "msg": 9, "outcome": "expired", "now": None}))
    assert st.fw.tick() == [], "итог прежней сборки сообщён второй раз"
    last = st.fw.last()
    assert (last.id, last.outcome, last.told, last.by, last.msg) == (4, "expired", True, m.By("terminal", "ivan"), 9)
    assert st.fw.trial_start([A], 60).id == 5
