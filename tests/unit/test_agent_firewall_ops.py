"""Операции модуля файервола агента (`agent/firewall`) по договору: чтения,
сверка, правка списка, прежние ворота, случаи пробы поверх ключевых решений,
отказы службы хоста, кто действует, вид коммита записи о пробе и провод.

Цена ошибки: чтение, которое при отказе службы хоста отвечает «таблицы нет», —
администратор чинит то, что не сломано; предпросмотр, который что-то ставит, —
вход запирается кнопкой «посмотреть»; добавление адреса, не встающее сразу, —
человек, которого добавили, остаётся за дверью; второй итог одной пробы —
сообщение в чате дважды; проба, начатая без записи, — срок выйдет, а такт о
ней не скажет; имя пользователя из чата в итоге — подложное «кто снял»;
запись о пробе как данные установки — лишний пакет резерва на каждый такт;
аргумент не по форме, дошедший до модуля, — срок пробы в час или список, не
влезающий в таблицу.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import timedelta

import pytest

from awgbot.agent.firewall import api as fw_api
from awgbot.agent.firewall import model as m
from awgbot.agent.firewall.ops import Firewall, Refused
from awgbot.agent.firewall.store import GATE, LAST, TRIAL
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.db import COUNTERS, Kernel
from awgbot.agent.kernel.idem import DbIdem
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import Meta, Request
from tests.fwstand import T0, Stand

pytestmark = pytest.mark.unit

A, B, C = "203.0.113.7", "198.51.100.0/24", "192.0.2.1"
V6 = "2001:db8::1"


@pytest.fixture()
def st(tmp_path):
    stand = Stand(tmp_path / "fw.db")
    yield stand
    stand.close()


@pytest.fixture()
def other(st):
    """Второй процесс над той же базой: своё соединение, свой экземпляр модуля."""
    kernel = Kernel(st.path, busy_timeout_ms=50)
    yield st.module(kernel)
    kernel.close()


def _why(e: pytest.ExceptionInfo) -> object:
    return e.value.data.get("why")


def _on(st: Stand, *allow: str) -> None:
    """Фильтр включён со списком `allow`, таблица принята."""
    st.settings.list, st.settings.on = list(allow), True
    assert st.fw.sync() == "applied"


def _host_ops(st: Stand, *names: str) -> list[str]:
    return [c for c in st.core.calls if c in names]


# ── state ────────────────────────────────────────────────────────────────────

def test_state_takes_the_settings_the_spec_and_the_host_answer(st):
    st.src.held_hosts = lambda: {"gone.example.org": ["203.0.113.50/32"]}
    st.host.ufw = lambda: True
    st.host.firewalld = lambda: True
    st.host.in_file = lambda spec: False
    _on(st, A, V6, "gone.example.org", "nowhere.example.org")
    got = st.fw.state()
    assert (got.enabled, got.present, got.nat, got.trial_left_s) == (True, True, True, 0)
    assert got.allow == [A, V6, "gone.example.org", "nowhere.example.org"], "список — как в настройках"
    assert got.allow4 == ["203.0.113.7/32", "203.0.113.50/32"] and got.allow6 == ["2001:db8::1/128"], \
        "встало не то, что собрала спецификация (удержанный адрес имени тоже встаёт)"
    assert got.unresolved == ["gone.example.org", "nowhere.example.org"] and got.held == ["gone.example.org"]
    assert (got.ssh_port, got.admin_addrs) == (2222, ["10.8.1.2"])
    assert (got.ufw, got.firewalld, got.in_file) == (True, True, False), "ответы хоста подменены своими"


def test_state_before_any_table_and_with_the_filter_off(st):
    st.settings.list = [A]
    got = st.fw.state()
    assert (got.enabled, got.present) == (False, False), "таблицы у службы хоста ещё нет"
    assert got.admin_addrs == [], "без фильтра устройства администратора в таблицу не идут"
    assert got.allow4 == ["203.0.113.7/32"], "список входа показывается и при выключенном фильтре"


def test_state_shows_how_long_the_trial_has_left(st):
    st.fw.trial_start([A], 60)
    st.tick(20)
    assert st.fw.state().trial_left_s == 40
    st.tick(41)
    assert st.fw.state().trial_left_s == 0


def test_a_refused_host_state_is_unavailable_not_an_absent_table(st):
    _on(st, A)
    st.core.refuse["host_state"] = Refused("busy", "", "DUMMY-detail")
    with pytest.raises(ApiError) as e:
        st.fw.state()
    assert e.value.name == "unavailable", "отказ чтения превратился в ответ"
    assert e.value.data == {"via": "core", "op": "", "code": "busy", "why": "", "detail": "DUMMY-detail"}


# ── preview ──────────────────────────────────────────────────────────────────

def test_preview_changes_nothing(st):
    _on(st, A)
    trial = st.fw.trial_start([A, B], 60)
    calls, accepted, live, puts = list(st.core.calls), st.core.accepted, st.core.live(), list(st.settings.puts)
    keys = (st.key(TRIAL), st.key(LAST))
    commits = st.kernel.commits
    st.fw.preview([C], filter=False)
    st.fw.preview()
    assert st.core.calls == calls, "предпросмотр позвал службу хоста"
    assert (st.core.accepted, st.core.live()) == (accepted, live) and st.settings.puts == puts
    assert (st.key(TRIAL), st.key(LAST)) == keys and st.kernel.commits == commits
    assert st.fw.trial() == trial


def test_preview_takes_the_list_and_the_filter_instead_of_the_settings(st):
    _on(st, A)
    now = st.fw.preview()
    assert (now.allow4, now.filter) == (["203.0.113.7/32"], True)
    assert now.table == st.host.table(st.core.accepted), "текст таблицы — не тот, что встанет"
    other = st.fw.preview([B, V6, "nowhere.example.org"], filter=False)
    assert (other.allow4, other.allow6, other.unresolved, other.filter) == \
        (["198.51.100.0/24"], ["2001:db8::1/128"], ["nowhere.example.org"], False)
    assert other.table == "table filter=False allow4=['198.51.100.0/24']"
    st.settings.on = False
    assert st.fw.preview(filter=True).filter is True and st.fw.preview().filter is False


def test_preview_refuses_an_entry_out_of_shape_and_names_it(st):
    with pytest.raises(ApiError) as e:
        st.fw.preview([A, "not an address"])
    assert e.value.name == "failed" and _why(e) == m.ENTRY and e.value.data.get("entry") == "not an address"


# ── trial, last, enabled, due ────────────────────────────────────────────────

def test_without_a_trial_the_readings_say_none(st):
    assert (st.fw.trial(), st.fw.last(), st.fw.due(), st.fw.enabled()) == (None, None, None, False)
    st.settings.on = True
    assert st.fw.enabled() is True, "включённость — не из настроек"


def test_the_alarm_is_two_seconds_after_the_term(st):
    trial = st.fw.trial_start([A], 60)
    assert trial.until == st.clock.moment(T0 + timedelta(seconds=60))
    assert st.fw.due() == st.clock.moment(T0 + timedelta(seconds=62)), "будильник такта не «срок плюс 2 с»"
    st.tick(30)
    assert st.fw.due() == st.clock.moment(T0 + timedelta(seconds=62)), "будильник сдвинулся с часами"
    st.fw.rollback(trial.id)
    assert st.fw.due() is None and st.fw.trial() is None and st.fw.last().id == trial.id


# ── sync ─────────────────────────────────────────────────────────────────────

def test_sync_answers_ok_applied_and_nat(st):
    st.settings.list = [A]
    assert st.fw.sync() == "nat", "форма без фильтра — переставлен только NAT"
    assert st.fw.sync() == "ok" and _host_ops(st, "host_put") == ["host_put", "host_put"]
    st.settings.on = True
    assert st.fw.sync() == "applied" and st.core.accepted.filter
    assert st.fw.sync() == "ok"
    st.core.refuse["host_put"] = Refused("unavailable")
    with pytest.raises(ApiError) as e:
        st.fw.sync()
    assert e.value.name == "unavailable" and e.value.data["via"] == "core"


# ── allow_add ────────────────────────────────────────────────────────────────

def test_adding_applies_at_once_and_answers_only_the_new_entries(st):
    _on(st, A)
    st.core.calls.clear()
    got = st.fw.allow_add([A, B, B, C])
    assert got.entries == [B, C] and got.refused is None, "в ответе — уже бывшая запись или повтор"
    assert st.settings.list == [A, B, C]
    assert list(st.core.accepted.ssh_allow4) == ["192.0.2.1/32", "198.51.100.0/24", "203.0.113.7/32"]
    assert "host_try" not in st.core.calls, "добавление пошло пробой"
    assert st.fw.trial() is None


def test_adding_only_known_entries_writes_nothing_but_places_the_table_again(st):
    """Повтор после отказа службы хоста должен доставить таблицу: при включённом фильтре она
    ставится и тогда, когда добавлять нечего (та же таблица — хост не трогается)."""
    _on(st, A, B)
    st.core.calls.clear()
    puts = len(st.settings.puts)
    assert st.fw.allow_add([B, A]).entries == []
    assert st.core.calls == ["host_put"] and len(st.settings.puts) == puts


def test_a_refused_placement_at_adding_keeps_the_setting_and_says_so(st):
    _on(st, A)
    st.core.refuse["host_put"] = Refused("busy", "", "DUMMY-busy", "host_put")
    got = st.fw.allow_add([B])
    assert got.entries == [B] and st.settings.list == [A, B]
    assert got.refused is not None and (got.refused.op, got.refused.code, got.refused.detail) == \
        ("host_put", "busy", "DUMMY-busy")
    again = st.fw.allow_add([B])
    assert again.entries == [] and again.refused is None
    assert list(st.core.accepted.ssh_allow4) == ["198.51.100.0/24", "203.0.113.7/32"], "повтор таблицу не доставил"


def test_adding_with_the_filter_off_writes_the_list_and_places_no_table(st):
    st.settings.list = [A]
    st.fw.sync()
    st.core.calls.clear()
    assert st.fw.allow_add([B]).entries == [B] and st.settings.list == [A, B]
    assert st.core.calls == [], "при выключенном фильтре таблица поставлена"


def test_adding_an_entry_out_of_shape_writes_nothing(st):
    _on(st, A)
    with pytest.raises(ApiError) as e:
        st.fw.allow_add([B, "not an address"])
    assert _why(e) == m.ENTRY and st.settings.list == [A]


# ── trial_attach ─────────────────────────────────────────────────────────────

def test_the_message_is_attached_to_the_running_trial_and_reaches_its_end(st):
    trial = st.fw.trial_start([A], 60)
    assert st.fw.trial_attach(trial.id, 42) is True
    assert st.fw.trial().msg == 42 and json.loads(st.key(TRIAL))["msg"] == 42
    end = st.fw.rollback(trial.id).end
    assert end.msg == 42 and st.fw.last().msg == 42, "к итогу сообщение о начале пробы потерялось"


def test_a_foreign_or_ended_trial_takes_no_message(st):
    trial = st.fw.trial_start([A], 60)
    assert st.fw.trial_attach(trial.id + 1, 42) is False and st.fw.trial().msg == 0, "чужой номер принят"
    st.fw.rollback(trial.id)
    assert st.fw.trial_attach(trial.id, 43) is False, "сообщение привязано к кончившейся пробе"
    assert st.fw.last().msg == 0, "закрытая запись переписана"


def test_a_trial_past_its_term_but_not_closed_yet_still_takes_the_message(st):
    """Срок вышел, такт ещё не приходил: запись есть. Сообщение привязывается — итог придёт с ним,
    и сообщение о начале уберут; службу хоста ради привязки не спрашивают."""
    trial = st.fw.trial_start([A], 60)
    st.tick(61)
    asked = len(st.core.calls)
    assert st.fw.trial_attach(trial.id, 42) is True and len(st.core.calls) == asked
    [end] = st.fw.tick()
    assert (end.outcome, end.msg) == ("expired", 42)


# ── legacy_gate_retire ───────────────────────────────────────────────────────

def test_the_gate_is_not_retired_while_the_filter_is_off(st):
    st.settings.list = [A]
    assert st.fw.legacy_gate_retire() is False
    assert st.host.gate_left and st.key(GATE) is None, "ворота сняты без таблицы, держащей вход"


def test_the_gate_is_retired_once(st):
    _on(st, A)
    assert st.fw.legacy_gate_retire() is True and not st.host.gate_left and st.key(GATE) == "1"
    st.host.gate_left = True                             # ворота вернули руками — повторно не снимаются
    assert st.fw.legacy_gate_retire() is False and st.host.gate_left, "снятие прежних ворот повторилось"


def test_a_refused_retire_sets_no_mark_and_the_next_call_tries_again(st):
    _on(st, A)
    st.host.gate_refuse = "DUMMY-busy"
    with pytest.raises(ApiError) as e:
        st.fw.legacy_gate_retire()
    assert e.value.name == "unavailable" and e.value.data["via"] == "core"
    assert st.key(GATE) is None and st.host.gate_left, "отметка поставлена без снятия"
    st.host.gate_refuse = ""
    assert st.fw.legacy_gate_retire() is True and st.key(GATE) == "1"


# ── случаи пробы ─────────────────────────────────────────────────────────────

def test_rolling_back_an_ended_unclosed_trial_closes_it_and_the_tick_tells_it_once(st):
    trial = st.fw.trial_start([A], 60)
    st.tick(61)                                          # срок вышел, такта ещё не было
    got = st.fw.rollback(trial.id)
    assert got.fresh and (got.end.id, got.end.outcome, got.end.ended_by) == (trial.id, "expired", None)
    assert st.fw.trial() is None and st.fw.last().outcome == "expired"
    assert got.end.told and st.fw.tick() == [] and st.fw.tick() == [], "итог ушёл в ответе — такт его повторил"
    assert not st.fw.told(trial.id)


def test_a_placement_by_another_process_in_the_window_cuts_the_trial_once(st, other):
    trial = st.fw.trial_start([A], 60)
    st.src.awg_ports.append(51821)                       # другой модуль сменил состав сети
    assert other.sync() == "nat"
    assert st.fw.trial() is None and other.trial() is None, "запись осталась после снятия пробы"
    assert [(e.id, e.outcome) for e in st.fw.tick()] == [(trial.id, "cut")]
    assert [(e.id, e.outcome) for e in other.tick()] == [(trial.id, "cut")], "у второго процесса итог другой"
    assert other.told(trial.id) and st.fw.tick() == [] and other.tick() == [], "итог пришёл второй раз"
    assert not st.fw.told(trial.id)


def _cut_early(st: Stand) -> None:
    """Служба хоста потеряла пробу раньше срока (перезапуск): в ядре принятая."""
    st.core.trying, st.core.until = None, None


def test_a_trial_lost_early_ends_cut_whoever_learns_it(st, tmp_path):
    outcomes = {}
    for how in ("tick", "confirm", "start", "placement"):
        stand = Stand(tmp_path / f"{how}.db")
        try:
            _on(stand, A, B)
            trial = stand.fw.trial_start([A], 180)
            stand.tick(30)
            _cut_early(stand)
            if how == "confirm":
                end = stand.fw.confirm(trial.id)         # итог — в ответе: такт его не повторяет
                assert stand.settings.list == [A, B], "подтверждение кончившейся пробы записало настройки"
                assert end.told and stand.fw.tick() == []
                outcomes[how] = end.outcome
                continue
            elif how == "start":
                stand.fw.trial_start([B], 60)
            elif how == "placement":
                stand.src.awg_ports.append(51821)
                assert stand.fw.sync() == "applied"
            ends = [e for e in stand.fw.tick() if e.id == trial.id]
            assert len(ends) == 1, f"{how}: итогов {len(ends)}"
            outcomes[how] = ends[0].outcome
            assert stand.fw.told(trial.id) and [e for e in stand.fw.tick() if e.id == trial.id] == []
        finally:
            stand.close()
    assert outcomes == dict.fromkeys(("tick", "confirm", "start", "placement"), "cut"), outcomes


def test_a_restarted_process_sees_the_running_trial_and_confirms_it(st, other):
    trial = st.fw.trial_start([A], 60)
    st.fw.trial_attach(trial.id, 7)
    assert other.trial() == st.fw.trial() and other.due() == st.fw.due()
    end = other.confirm(trial.id)
    assert (end.id, end.outcome, end.msg) == (trial.id, "confirmed", 7)
    assert (st.settings.list, st.settings.on) == ([A], True) and st.core.accepted.filter
    assert st.fw.last().outcome == "confirmed"


def test_a_restarted_process_rolls_the_running_trial_back(st, other):
    _on(st, A, B)
    trial = st.fw.trial_start([A], 60)
    got = other.rollback(trial.id, "ivan")
    assert got.fresh and got.end.outcome == "rolled" and got.end.ended_by == m.By("terminal", "ivan")
    assert list(st.core.live().ssh_allow4) == ["198.51.100.0/24", "203.0.113.7/32"] and st.settings.list == [A, B]
    assert st.fw.trial() is None


def test_a_second_trial_by_api_key_is_refused(st):
    trial = st.fw.trial_start([A], 60)
    st.actor = "apikey:k1"
    with pytest.raises(ApiError) as e:
        st.fw.trial_start([B], 60)
    assert _why(e) == m.TRIAL_RUNNING and st.fw.trial() == trial
    assert _host_ops(st, "host_try") == ["host_try"], "вторая проба дошла до службы хоста"


def test_narrowing_by_api_key_goes_by_a_trial_like_from_the_terminal(st):
    _on(st, A, B)
    st.actor = "apikey:k1"
    got = st.fw.allow_remove([B], 45, "ivan")
    assert got.trial is not None and got.allow == [A], "по ключу API сужение записано сразу"
    assert (got.trial.seconds, got.trial.kind, got.trial.by) == (45, "list", m.By("api", ""))
    assert st.settings.list == [A, B] and list(st.core.live().ssh_allow4) == ["203.0.113.7/32"]
    assert list(st.core.accepted.ssh_allow4) == ["198.51.100.0/24", "203.0.113.7/32"], "принятая таблица сменилась"


def test_disabling_without_a_trial_gives_no_outcome(st):
    _on(st, A)
    assert st.fw.disable().trial is None
    assert st.fw.tick() == [] and st.fw.last() is None and st.key(LAST) is None


def test_now_is_by_the_settings_at_the_end_not_before_the_trial(st):
    _on(st, A, B)
    trial = st.fw.trial_start([A], 60)
    st.actor = "telegram:7"
    st.fw.allow_add([C])                                 # правка из чата в окне: другая таблица снимает пробу
    [end] = st.fw.tick()
    assert (end.id, end.outcome, end.was) == (trial.id, "cut", [A, B])
    assert end.now == [A, B, C], "«вернулись» — к списку до пробы, а не к тому, что стоит"


def test_now_after_the_term_is_the_list_edited_during_the_trial(st):
    _on(st, A, B)
    trial = st.fw.trial_start([A], 60)
    st.settings.list = [A, B, C]                         # правка, не сменившая таблицу (имя ещё не встало)
    st.tick(61)
    [end] = st.fw.tick()
    assert (end.id, end.outcome, end.was, end.now) == (trial.id, "expired", [A, B], [A, B, C])


# ── отказы службы хоста ──────────────────────────────────────────────────────

@pytest.mark.parametrize("op", ["host_try", "host_state"])
def test_a_refused_trial_start_leaves_no_record(st, op):
    _on(st, A, B)
    st.core.refuse[op] = Refused("unavailable", "", "DUMMY-down")
    with pytest.raises(ApiError) as e:
        st.fw.trial_start([A], 60)
    assert e.value.name == "unavailable" and e.value.data["via"] == "core" and e.value.data["code"] == "unavailable"
    assert st.fw.trial() is None and not st.key(TRIAL), "запись о пробе без пробы в ядре"
    assert st.core.live() == st.core.accepted and st.settings.list == [A, B]
    assert st.fw.trial_start([A], 60).id == 1, "после отказа номер пробы сдвинулся"


def test_a_refused_end_at_rollback_keeps_the_trial(st):
    trial = st.fw.trial_start([A], 60)
    st.core.refuse["host_try_end"] = Refused("busy")
    with pytest.raises(ApiError) as e:
        st.fw.rollback(trial.id)
    assert e.value.name == "unavailable" and e.value.data["code"] == "busy"
    assert st.fw.trial() == trial and st.fw.last() is None and st.core.live().filter, "проба закрыта без отката"
    assert st.fw.rollback(trial.id).end.outcome == "rolled"


def test_a_refused_end_at_disable_keeps_the_trial(st):
    _on(st, A, B)
    trial = st.fw.trial_start([A], 60)
    st.core.refuse["host_try_end"] = Refused("busy")
    with pytest.raises(ApiError) as e:
        st.fw.disable()
    assert e.value.name == "unavailable"
    assert st.fw.trial() == trial and st.fw.last() is None, "проба закрыта, а в ядре стоит"


def test_a_refused_state_at_the_tick_decides_nothing_and_the_next_tick_decides(st):
    trial = st.fw.trial_start([A], 60)
    st.tick(61)
    st.core.refuse["host_state"] = Refused("unavailable")
    assert st.fw.tick() == [], "не узнать — не «кончилась»"
    assert st.fw.trial() == trial and st.fw.last() is None
    [end] = st.fw.tick()
    assert (end.id, end.outcome) == (trial.id, "expired")


def test_a_refused_placement_at_disable_still_switches_the_setting_off(st):
    _on(st, A)
    st.core.refuse["host_put"] = Refused("unavailable", "", "DUMMY-down", "host_put")
    off = st.fw.disable()
    assert off.refused is not None and (off.refused.op, off.refused.code, off.refused.detail) == \
        ("host_put", "unavailable", "DUMMY-down")
    assert st.settings.on is False, "решение человека выключить фильтр потеряно"
    assert st.fw.sync() == "nat" and not st.core.accepted.filter, "форму без фильтра сверка не доставила"


# ── кто действует ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("actor, by, stored", [
    ("cli:root", m.By("terminal", "ivan"), {"channel": "ssh", "user": "ivan"}),
    ("telegram:7", m.By("chat", ""), {"channel": "bot"}),
    ("apikey:k1", m.By("api", ""), {"channel": "api"}),
    (None, m.By("terminal", "ivan"), {"channel": "ssh", "user": "ivan"}),   # актор не назван — безопасная ветка
    ("system:legacy", m.By("terminal", "ivan"), {"channel": "ssh", "user": "ivan"}),
])
def test_the_channel_is_by_the_actor_and_the_name_only_from_the_terminal(st, actor, by, stored):
    st.actor = actor
    trial = st.fw.trial_start([A], 60, "ivan")
    assert trial.by == by and st.fw.trial().by == by
    assert json.loads(st.key(TRIAL))["by"] == stored, "в записи — не тот канал или чужое имя"
    end = st.fw.rollback(trial.id, "petr").end
    assert end.ended_by == m.By(by.channel, "petr" if by.channel == "terminal" else "")


def test_a_long_user_name_is_cut_to_32(st):
    name = "u" * 40
    trial = st.fw.trial_start([A], 60, name)
    assert trial.by.user == "u" * 32 and json.loads(st.key(TRIAL))["by"]["user"] == "u" * 32


# ── вид коммита ──────────────────────────────────────────────────────────────

def test_the_trial_record_is_counters_and_the_same_value_costs_no_commit(st):
    _on(st, A)
    kinds: list[str] = []
    st.kernel.on_commit(kinds.append)
    trial = st.fw.trial_start([A, B], 60)
    assert st.fw.trial_attach(trial.id, 5)
    st.fw.rollback(trial.id)
    st.fw.told(trial.id)
    st.fw.legacy_gate_retire()
    assert kinds and set(kinds) == {COUNTERS}, f"запись о пробе — данные установки: {kinds}"
    trial = st.fw.trial_start([A, B], 60)
    st.fw.trial_attach(trial.id, 5)
    n0, k0 = st.kernel.commits, len(kinds)
    assert st.fw.trial_attach(trial.id, 5) is True
    assert not st.fw.told(trial.id) and st.fw.tick() == [] and st.fw.legacy_gate_retire() is False
    assert st.kernel.commits == n0 and len(kinds) == k0, "запись того же значения дала коммит"


def test_after_a_refused_write_lock_the_thread_commits_as_before(st, other):
    trial = st.fw.trial_start([A], 60)
    st.tick(61)
    assert st.fw.tick(), "подготовка: такт не закрыл пробу по сроку"
    holder = Kernel(st.path, busy_timeout_ms=50)
    try:
        with holder.tx(immediate=True):
            holder.conn().execute("SELECT 1")
            with pytest.raises(sqlite3.OperationalError):
                st.fw.told(trial.id)
        assert st.fw.told(trial.id), "после отказа замка запись не прошла"
        assert other.tick() == [] and other.last().told, "отметка не закоммичена — второй процесс её не видит"
    finally:
        holder.close()


# ── провод ───────────────────────────────────────────────────────────────────

def _wire(st: Stand):
    """Диспетчер с кодеком и модуль с актором из вызова, как в процессе агента."""
    d = Dispatcher(classes=frozenset({"bot", "cli"}), primary=frozenset({"bot", "cli"}), greeter=None,
                   actor_rules={"bot": ("telegram:",), "cli": ("cli:root",)}, idem=DbIdem(st.kernel),
                   on_act=ActionLog(st.kernel).on_act, read_scope=st.kernel.snapshot)
    fw = Firewall(st.kernel, clock=st.clock, ports=st.fw.p)
    d.add("firewall", fw_api.Api, fw)
    seq = iter(range(1, 10_000))

    def call(session: Session, actor: str, method: str, **params):
        n = next(seq)
        return d.handle(session, Request(f"firewall.{method}", params, Meta(actor, idem=f"k{n}"), n))[0]
    return call


def test_every_operation_answers_over_the_wire(st):
    call = _wire(st)
    cli, bot = Session("cli"), Session("bot")
    T, R = "telegram:100", "cli:root"
    steps = [
        (bot, T, "allow_add", {"entries": [A, B]}),
        (bot, T, "enable", {}),
        (bot, T, "state", {}),
        (bot, T, "preview", {"allow": [A], "filter": True}),
        (bot, T, "enabled", {}),
        (bot, T, "sync", {}),
        (cli, R, "trial_start", {"allow": [A], "seconds": 60, "user": "ivan"}),
        (bot, T, "trial", {}),
        (bot, T, "due", {}),
        (bot, T, "trial_attach", {"trial": 1, "msg": 9}),
        (bot, T, "confirm", {"trial": 1}),
        (bot, T, "last", {}),
        (bot, T, "tick", {}),
        (bot, T, "told", {"trial": 1}),
        (bot, T, "allow_add", {"entries": [B]}),
        (cli, R, "allow_remove", {"entries": [B], "seconds": 30, "user": "ivan"}),
        (bot, T, "rollback", {"trial": 2}),
        (bot, T, "legacy_gate_retire", {}),
        (bot, T, "disable", {}),
    ]
    got = {}
    for session, actor, method, params in steps:
        a = call(session, actor, method, **params)
        assert a is not None and a.error is None, (method, a)
        got.setdefault(method, []).append(a.result)
    assert got["state"][0]["enabled"] is True and got["state"][0]["ssh_port"] == 2222
    assert got["preview"][0]["filter"] is True and got["enabled"] == [True] and got["sync"] == ["ok"]
    assert got["trial_start"][0]["by"] == {"channel": "terminal", "user": "ivan"}, "актор вызова не дошёл до модуля"
    assert got["trial"][0]["id"] == 1 and got["due"] == [st.clock.moment(T0 + timedelta(seconds=62))]
    assert got["trial_attach"] == [True] and got["confirm"][0]["outcome"] == "confirmed"
    # итог подтверждения ушёл в его ответе — такт его не повторяет, отмечать доставку нечего
    assert got["confirm"][0]["told"] is True and got["last"][0]["msg"] == 9
    assert got["tick"] == [[]] and got["told"] == [False]
    assert got["allow_add"][0] == {"entries": [A, B], "refused": None} and got["enable"] == [None]
    assert got["allow_remove"][0]["trial"]["id"] == 2 and got["rollback"][0]["fresh"] is True
    assert got["rollback"][0]["end"]["ended_by"] == {"channel": "chat", "user": ""}
    assert got["legacy_gate_retire"] == [True] and got["disable"][0]["trial"] is None
    assert st.settings.on is False


def test_the_channel_over_the_wire_follows_the_actor_of_the_call(st):
    call = _wire(st)
    keyed = Session("bot")
    keyed.key_actor = "apikey:k1"
    a = call(keyed, "apikey:k1", "trial_start", allow=[A], seconds=60, user="ivan")
    assert a.error is None and a.result["by"] == {"channel": "api", "user": ""}
    a = call(Session("bot"), "telegram:100", "rollback", trial=1, user="ivan")
    assert a.error is None and a.result["end"]["ended_by"] == {"channel": "chat", "user": ""}


@pytest.mark.parametrize("method, params", [
    ("trial_start", {"allow": [A], "seconds": 29}),
    ("trial_start", {"allow": [A], "seconds": 901}),
    ("trial_start", {"allow": ["a" * 254], "seconds": 60}),
    ("trial_start", {"allow": [""], "seconds": 60}),
    ("trial_start", {"allow": [f"192.0.2.{n}" for n in range(65)], "seconds": 60}),
    ("trial_start", {"allow": [A], "seconds": 60, "user": "u" * 33}),
    ("allow_remove", {"entries": [A], "seconds": 901}),
    ("allow_add", {"entries": [f"192.0.2.{n}" for n in range(65)]}),
    ("preview", {"allow": ["a" * 254]}),
    ("trial_attach", {"trial": -1, "msg": 1}),
    ("confirm", {"trial": -1}),
])
def test_arguments_out_of_shape_are_invalid_before_the_module(st, method, params):
    _on(st, A, B)
    st.core.calls.clear()
    puts = len(st.settings.puts)
    a = _wire(st)(Session("cli"), "cli:root", method, **params)
    assert a is not None and a.error is not None and a.error.name == "invalid", (method, params, a)
    assert st.core.calls == [] and len(st.settings.puts) == puts and st.fw.trial() is None, "аргумент дошёл до модуля"


@pytest.mark.parametrize("seconds, allow", [
    (30, ["a" * 249 + ".org"]),
    (900, [f"192.0.2.{n}" for n in range(64)]),
])
def test_arguments_on_the_bounds_reach_the_module(st, seconds, allow):
    """Пары к отказам выше: на самих пределах вызов проходит — отказ «invalid» не от чего-то другого."""
    _on(st, A, B)
    a = _wire(st)(Session("cli"), "cli:root", "trial_start", allow=allow, seconds=seconds, user="u" * 32)
    assert a is not None and a.error is None, a
    assert a.result["seconds"] == seconds and st.fw.trial().allow == allow and a.result["by"]["user"] == "u" * 32
