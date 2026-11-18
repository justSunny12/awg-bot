"""Проба таблицы (проверка входа): постановка на срок, подтверждение, откат, срок, «прервано другим действием»,
проба, оборванная перезапуском службы хоста, итог одним событием и такт по сроку.

Цена ошибки: администратор сузил список с терминала, связь пропала — а проба не откатилась и SSH закрыт
насовсем; итог пришёл дважды или не пришёл; чужая кнопка «Подтвердить» прошлой пробы подтверждает идущую;
список правили во время пробы, а подтверждение записало пробный список поверх правки; «срок вышел, возвращено
прежнее» сказано, когда прежние правила не встали; такт без пробы дёргает службу хоста каждые 10 секунд.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from awgbot.proto.errors import ApiError

from ._make import CHAT, TERMINAL, fw_stand, last_put, nets, on, rebuild, tick

START, CONFIRMED, ROLLED = "evt_firewall_applied_unconfirmed", "evt_firewall_change_confirmed", \
    "evt_firewall_rolled_back"
WAS = ("192.0.2.10", "198.51.100.7")


def _why(e: pytest.ExceptionInfo[ApiError]) -> tuple[str, object]:
    return e.value.name, e.value.data.get("why")


def _stand(tmp_path, *allow: str):
    st, w = fw_stand(tmp_path, settings=on(*(allow or WAS)))
    st.api.sync()                                   # принятая таблица есть
    st.events.clear()
    return st, w


def _start(st, allow=("192.0.2.10",), seconds=60, user="root"):
    st.act_as(TERMINAL)
    return st.api.trial_start(list(allow), seconds, user)


def test_a_trial_puts_the_table_for_its_term_and_leaves_the_settings(tmp_path):
    st, w = _stand(tmp_path)
    trial = _start(st)
    spec, seconds = w.scene.tries()[-1]
    assert seconds == 60 and spec.filter is True and nets(spec.ssh_allow4) == nets(["192.0.2.10"])
    assert spec.tunnel_admin4, "пробная таблица без правила входа из туннеля"
    assert st.api.filter().allow == list(WAS), "проба изменила настройки до подтверждения"
    assert st.api.trial() == trial and (trial.kind, trial.was, trial.by.channel, trial.by.user) == \
        ("list", list(WAS), "terminal", "root")
    assert abs((_moment(trial.until) - (st.clock.now() + timedelta(seconds=60))).total_seconds()) <= 1, \
        "срок пробы не по её секундам"


def test_the_start_is_one_event_with_the_live_key_and_the_buttons(tmp_path):
    st, _ = _stand(tmp_path)
    trial = _start(st)
    assert st.events.kinds() == [(START, "")]
    ev = st.events.of(START)[0]
    assert ev.fields["trial"] == trial.id and ev.fields["seconds"] == 60 and ev.fields["by_channel"] == "terminal"
    assert ev.fields["allow"] == ["192.0.2.10"] and ev.fields["was"] == list(WAS)


def test_the_start_event_carries_a_host_name_and_v6_of_the_list(tmp_path):
    """Список пробы с именем хоста и адресом IPv6 выпускается событием, как любой: иначе проба идёт без
    сообщения с кнопками и откатывается сама."""
    st, _ = _stand(tmp_path)
    _start(st, allow=("vpn.example.org", "2001:db8::10", "192.0.2.10"))
    assert st.events.of(START)[0].fields["allow"] == ["vpn.example.org", "2001:db8::10", "192.0.2.10"]


def test_a_second_trial_while_one_runs_is_refused(tmp_path):
    st, w = _stand(tmp_path)
    _start(st)
    with pytest.raises(ApiError) as e:
        _start(st, allow=("198.51.100.7",))
    assert _why(e) == ("failed", "trial_running")
    assert len(w.scene.tries()) == 1


def test_a_trial_without_an_accepted_table_syncs_first(tmp_path):
    st, w = fw_stand(tmp_path, settings=on(*WAS))
    _start(st)
    ops = w.scene.ops("fw.host_")
    assert ops.index("fw.host_put") < ops.index("fw.host_try"), "проба поставлена раньше принятой таблицы"


def test_a_refused_start_leaves_no_record_and_no_event(tmp_path):
    st, w = _stand(tmp_path)
    w.scene.refuse("fw.host_try")
    with pytest.raises(Exception):
        _start(st)
    assert st.api.trial() is None and st.events.kinds() == []


def test_confirm_writes_the_settings_accepts_the_table_and_says_it_once(tmp_path):
    st, w = _stand(tmp_path)
    trial = _start(st)
    st.act_as(CHAT)
    end = st.api.confirm(trial.id)
    assert (end.id, end.outcome, end.now) == (trial.id, "confirmed", ["192.0.2.10"])
    assert st.api.filter().allow == ["192.0.2.10"] and st.api.filter().enabled is True
    assert nets(w.scene.accepted.ssh_allow4) == nets(["192.0.2.10"]), "пробная таблица не принята"
    assert st.api.trial() is None and st.api.last() == end
    assert st.events.kinds() == [(START, ""), (CONFIRMED, "")]
    assert st.events.of(CONFIRMED)[0].fields["trial"] == trial.id
    tick(st, "firewall.trial")
    assert st.events.kinds() == [(START, ""), (CONFIRMED, "")], "итог сказан второй раз тактом"


def test_a_foreign_number_touches_neither_the_trial_nor_the_settings(tmp_path):
    st, w = _stand(tmp_path)
    trial = _start(st)
    st.act_as(CHAT)
    with pytest.raises(ApiError) as e:
        st.api.confirm(trial.id + 5)
    assert _why(e) == ("failed", "trial_gone")
    assert st.api.trial() == trial and st.api.filter().allow == list(WAS)


def test_confirm_after_the_term_gives_the_outcome_and_changes_nothing(tmp_path):
    st, w = _stand(tmp_path)
    trial = _start(st)
    st.clock.shift(seconds=61)
    st.act_as(CHAT)
    end = st.api.confirm(trial.id)
    assert end.outcome == "expired"
    assert st.api.filter().allow == list(WAS), "подтверждение после срока записало пробный список"


def test_a_list_edited_during_the_trial_cuts_it_at_confirm(tmp_path):
    st, w = _stand(tmp_path)
    trial = _start(st)
    st.conf.change("app.firewall.ssh_allow", ["203.0.113.5"])
    st.act_as(CHAT)
    end = st.api.confirm(trial.id)
    assert end.outcome == "cut"
    assert st.api.filter().allow == ["203.0.113.5"], "подтверждение записало пробный список поверх правки"


def test_a_refused_accept_at_confirm_keeps_the_trial_and_the_settings(tmp_path):
    st, w = _stand(tmp_path)
    trial = _start(st)
    w.scene.refuse("fw.host_put")
    st.act_as(CHAT)
    with pytest.raises(ApiError) as e:
        st.api.confirm(trial.id)
    assert _why(e) == ("failed", "not_accepted")
    assert (e.value.data.get("op"), e.value.data.get("code"), e.value.data.get("host_why")) == \
        ("fw.host_put", "failed", "exit"), "отказ не несёт поля отказа службы хоста (причина — `host_why`)"
    assert st.api.trial() is not None, "проба снята, хотя таблица не принята"
    assert st.api.filter().allow == list(WAS), "настройки не возвращены"
    w.scene.allow("fw.host_put")
    assert st.api.confirm(trial.id).outcome == "confirmed", "повтор подтверждения не прошёл"


def test_rollback_ends_the_trial_names_who_did_it_and_says_it_once(tmp_path):
    st, w = _stand(tmp_path)
    trial = _start(st)
    st.act_as(CHAT)
    end = st.api.rollback(trial.id)
    assert end.outcome == "rolled" and end.ended_by is not None and end.ended_by.channel == "chat"
    assert "fw.host_try_end" in w.scene.ops() and w.scene.trial is None
    assert st.api.filter().allow == list(WAS)
    rolled = st.events.of(ROLLED)
    assert [(e.variant, e.fields["trial"], e.fields.get("ended_by")) for e in rolled] == \
        [("cancelled", trial.id, "chat")]


def test_rollback_of_an_ended_trial_gives_its_outcome_and_rolls_nothing_back(tmp_path):
    st, w = _stand(tmp_path)
    trial = _start(st)
    st.act_as(CHAT)
    st.api.confirm(trial.id)
    ends = len(w.scene.ops("fw.host_try_end"))
    assert st.api.rollback(trial.id).outcome == "confirmed"
    assert len(w.scene.ops("fw.host_try_end")) == ends, "откат после подтверждения что-то откатывал"
    assert st.api.filter().allow == ["192.0.2.10"]


def test_rollback_without_any_trial_ever_is_refused(tmp_path):
    st, _ = _stand(tmp_path)
    st.act_as(CHAT)
    with pytest.raises(ApiError) as e:
        st.api.rollback(1)
    assert _why(e) == ("failed", "trial_gone")


def test_the_term_runs_out_and_the_tick_says_it_once(tmp_path):
    st, w = _stand(tmp_path)
    trial = _start(st)
    st.clock.shift(seconds=61)
    tick(st, "firewall.trial")
    tick(st, "firewall.trial")
    assert [(e.variant, e.fields["trial"]) for e in st.events.of(ROLLED)] == [("expired", trial.id)]
    assert st.api.trial() is None and st.api.last().outcome == "expired"


def test_the_trial_tick_asks_to_be_woken_two_seconds_after_the_term(tmp_path):
    st, _ = _stand(tmp_path)
    trial = _start(st)
    at = tick(st, "firewall.trial")
    want = (st.clock.now() + timedelta(seconds=62))
    assert at is not None and abs((_moment(at) - want).total_seconds()) <= 1, \
        "такт пробы не просит разбудить его по сроку + 2 с"
    assert trial.seconds == 60


def _moment(at):
    from datetime import datetime
    return datetime.fromisoformat(str(at))


def test_a_spent_trial_whose_accepted_table_did_not_come_back_says_nothing_until_it_does(tmp_path):
    """Намеренное изменение: «возвращено прежнее» — только когда прежние правила действительно встали."""
    st, w = _stand(tmp_path)
    trial = _start(st)
    w.scene.stuck = True
    st.clock.shift(seconds=61)
    tick(st, "firewall.trial")
    assert st.events.of(ROLLED) == [], "итог сказан, хотя принятая таблица не вернулась"
    assert st.api.trial() is not None, "запись пробы закрыта до возврата принятой"
    w.scene.stuck = False
    tick(st, "firewall.trial")
    assert [(e.variant, e.fields["trial"]) for e in st.events.of(ROLLED)] == [("expired", trial.id)]


def test_a_trial_cut_short_by_a_restart_of_the_host_service_is_closed_by_the_next_tick(tmp_path):
    st, w = _stand(tmp_path)
    trial = _start(st)
    w.scene.cut_by_restart()
    tick(st, "firewall.trial")
    rolled = st.events.of(ROLLED)
    assert [(e.variant, e.fields["trial"]) for e in rolled] == [("cut", trial.id)], \
        "оборванная проба не закрыта ближайшим тактом (или закрыта не как оборванная)"
    assert st.api.trial() is None and st.api.last().id == trial.id and st.api.last().outcome == "cut"


def test_the_trial_tick_without_a_trial_record_asks_the_host_service_nothing(tmp_path):
    st, w = _stand(tmp_path)
    before = len(w.scene.journal)
    tick(st, "firewall.trial")
    assert w.scene.journal[before:] == [], "такт без записи пробы спрашивал службу хоста"
    assert st.events.kinds() == []


def test_a_silent_host_service_at_the_tick_decides_nothing_and_the_next_tick_decides(tmp_path):
    st, w = _stand(tmp_path)
    trial = _start(st)
    st.clock.shift(seconds=61)
    w.scene.refuse("fw.host_state", "unavailable", "connect")
    tick(st, "firewall.trial")
    assert st.events.of(ROLLED) == [] and st.api.trial() is not None, "молчание службы хоста сочтено итогом"
    w.scene.allow("fw.host_state")
    tick(st, "firewall.trial")
    assert [e.fields["trial"] for e in st.events.of(ROLLED)] == [trial.id]


def test_a_placement_by_another_action_cuts_the_trial_once(tmp_path):
    """Сверка с другим набором администратора ставит принятую таблицу — проба оборвана, итог `cut` один."""
    st, w = _stand(tmp_path)
    trial = _start(st)
    w.admins = w.admins + ["10.8.1.40"]
    st.api.sync()
    tick(st, "firewall.trial")
    rolled = st.events.of(ROLLED)
    assert [(e.variant, e.fields["trial"]) for e in rolled] == [("cut", trial.id)]
    assert st.api.trial() is None and st.api.last().outcome == "cut"


def test_a_placement_of_the_same_table_leaves_the_trial_running(tmp_path):
    st, w = _stand(tmp_path)
    trial = _start(st)
    st.api.sync()
    assert st.api.trial() == trial and st.events.of(ROLLED) == []


def test_disable_ends_the_running_trial_first_as_cancelled(tmp_path):
    st, w = _stand(tmp_path)
    trial = _start(st)
    st.act_as(CHAT)
    got = st.api.disable()
    assert got.trial is not None and got.trial.id == trial.id
    assert [(e.variant, e.fields["trial"]) for e in st.events.of(ROLLED)] == [("cancelled", trial.id)]
    assert last_put(w).filter is False


def test_the_outcome_of_the_previous_trial_comes_before_the_start_of_the_next(tmp_path):
    st, w = _stand(tmp_path)
    first = _start(st)
    st.clock.shift(seconds=61)                            # срок вышел, такт ещё не приходил
    second = _start(st, allow=("198.51.100.7",))
    kinds = [(e.kind, e.fields["trial"]) for e in st.events.emitted]
    assert kinds == [(START, first.id), (ROLLED, first.id), (START, second.id)], \
        "итог прошлой пробы не раньше начала новой"
    assert second.id > first.id


def test_a_restarted_process_sees_the_running_trial_and_confirms_it(tmp_path):
    st, w = _stand(tmp_path)
    trial = _start(st)
    api = rebuild(st, w)
    assert api.trial() == trial, "новый процесс не видит идущую пробу"
    st.act_as(CHAT)
    assert api.confirm(trial.id).outcome == "confirmed"
