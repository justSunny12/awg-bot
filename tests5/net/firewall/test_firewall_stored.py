"""Принятая таблица не прочитана службой хоста (`fw.host_accepted` — `failed{read}`: образ битый): сверка и правки
собирают таблицу как без принятой и ставят её — образ заменяется, состояние «не прочитана» не конечное. Прочие
отказы чтения принятой по-прежнему останавливают сборку. Первая сверка — на старте агента.

Цена ошибки: битый образ никто не заменяет — таблица хоста застывает до ручного удаления файла, правки списка
входа отказывают; отказ «служба хоста недоступна», принятый за «принятой нет», ставит таблицу без удержанных
адресов имён; сверка только через период монитора — после возврата базы без агента таблица минуты стоит прежняя.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.agent.kernel.host import HostRefused

from ._make import CHAT, TERMINAL, fw_stand, last_put, off, on, tick

ACCEPTED = "fw.host_accepted"


def test_the_sync_puts_the_table_anew_when_the_accepted_one_is_not_read(tmp_path, caplog):
    st, w = fw_stand(tmp_path, settings=on("192.0.2.10"))
    w.scene.refuse(ACCEPTED, "failed", "read")
    with caplog.at_level(logging.WARNING, logger="awgbot.agent.firewall"):
        tick(st)
    assert w.scene.ops("fw.host_put"), "сверка не поставила таблицу вместо непрочитанной"
    told = [r for r in caplog.records if r.name == "awgbot.agent.firewall" and ACCEPTED in r.getMessage()]
    assert len(told) == 1, f"строк журнала об отказе чтения принятой: {len(told)}"


def test_an_edit_passes_when_the_accepted_table_is_not_read(tmp_path):
    st, w = fw_stand(tmp_path, settings=off("192.0.2.10"))
    w.scene.refuse(ACCEPTED, "failed", "read")
    st.act_as(CHAT)
    st.api.enable()
    assert st.api.enabled() is True
    assert last_put(w) is not None
    added = st.api.allow_add(["192.0.2.20"])
    assert added.applied is True, "правка списка при непрочитанной принятой не поставила таблицу"


@pytest.mark.parametrize("code, why", [("failed", "exit"), ("unavailable", "absent"), ("timeout", "")])
def test_other_refusals_of_the_accepted_table_still_stop_the_build(tmp_path, code, why):
    st, w = fw_stand(tmp_path, settings=on("192.0.2.10"))
    w.scene.refuse(ACCEPTED, code, why)
    tick(st)
    assert w.scene.ops("fw.host_put") == [], f"отказ {code}/{why} принят за «принятой нет»"
    st.act_as(CHAT)
    with pytest.raises(HostRefused):
        st.api.sync()


def test_the_sync_runs_first_at_the_start_and_the_trial_tick_does_not(tmp_path):
    st, _ = fw_stand(tmp_path, settings=on("192.0.2.10"))
    assert st.sched.jobs["firewall.sync"].at_start is True, "первая сверка таблицы — не на старте агента"
    assert st.sched.jobs["firewall.trial"].at_start is False


def test_a_trial_starts_when_the_accepted_table_is_not_read(tmp_path):
    """Битый образ принятой: служба хоста отвечает «принятой нет» в состоянии и `failed{read}` на чтение. Проба с
    терминала сначала ставит таблицу (образ заменяется), потом начинается — а не застревает на непрочитанной."""
    st, w = fw_stand(tmp_path, settings=off("192.0.2.10"))
    w.scene.refuse(ACCEPTED, "failed", "read")
    w.scene.accepted = None
    st.act_as(TERMINAL)
    trial = st.api.trial_start(["192.0.2.10"], 60, "root")
    ops = w.scene.ops("fw.host_")
    assert "fw.host_try" in ops and "fw.host_put" in ops[:ops.index("fw.host_try")], \
        f"проба при непрочитанной принятой не поставила таблицу до пробной: {ops}"
    assert st.api.trial() == trial
