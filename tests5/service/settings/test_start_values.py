"""Значения старта: ключ без `hot`, которого при старте в файле не было, держит умолчание против правки руками до
перезапуска, а запись операцией действует сразу (и у ключа, лежавшего в файле при старте — П-202); первая сверка без замечаний снимает событие о непринятом,
оставшееся от прежнего процесса; откат копии настроек возвращает ключ, лежавший пустым, пустым.

Цена ошибки: пояс расписаний, раскомментированный без перезапуска, действует у экранов и писем, а исполнитель
расписания идёт по прежнему поясу; администратору висит событие о непринятом, которого в файлах уже нет; откат
копии записывает умолчание, и шлюз везёт его серверу как заданное значение.
"""
from __future__ import annotations

from awgbot.agent.kernel.conf import place
from awgbot.agent.notify.eventq import model as eventq_model
from awgbot.agent.settings.model import Held
from awgbot.agent.settings.starts import THREAD

from . import _make

START, END = eventq_model.QUIET_START, eventq_model.QUIET_END


def test_a_cold_setting_absent_at_start_and_added_by_hand_keeps_the_default_until_restart(tmp_path):
    st = _make.stand(tmp_path, values={_make.STEP: 30})
    st.watch()
    _make.write(st.root, {_make.COLD: 6, _make.STEP: 40})
    assert st.wait_changed(_make.STEP.key)
    assert st.files.get(_make.COLD) == _make.COLD.default, "ключ без hot, добавленный после старта, вступил в силу"


def test_a_cold_setting_present_at_start_still_keeps_its_start_value(tmp_path):
    st = _make.stand(tmp_path, values={_make.COLD: 6})
    assert st.files.get(_make.COLD) == 6


def test_a_cold_setting_absent_at_start_and_set_by_the_operation_is_in_force_at_once(tmp_path):
    st = _make.stand(tmp_path, values={_make.STEP: 30})
    st.api.set(_make.COLD.key, "6")
    assert st.files.get(_make.COLD) == 6, "запись операцией ключа без hot, которого при старте не было, ждёт перезапуска"


def test_a_cold_setting_added_by_hand_and_then_set_by_the_operation_is_in_force_at_once(tmp_path):
    st = _make.stand(tmp_path, values={_make.STEP: 30})
    st.watch()
    _make.write(st.root, {_make.COLD: 6, _make.STEP: 40})
    assert st.wait_changed(_make.STEP.key)
    st.api.set(_make.COLD.key, "8")
    assert st.files.get(_make.COLD) == 8, "правка руками до записи операцией заперла умолчание старта"


def test_a_cold_setting_present_at_start_and_set_by_the_operation_takes_effect_at_once(tmp_path):
    st = _make.stand(tmp_path, values={_make.COLD: 6})
    st.api.set(_make.COLD.key, "8")
    assert st.files.get(_make.COLD) == 8, "запись операцией ключа без `hot`, лежавшего в файле при старте, ждёт перезапуска"


def test_the_first_clean_load_takes_off_what_a_previous_process_said_was_not_accepted(tmp_path):
    st = _make.stand(tmp_path, values={_make.STEP: 30})
    assert [t for t, _ in st.events.withdrawn] == [THREAD], "событие о непринятом прежнего процесса не снято"


def test_a_failure_in_the_middle_leaves_a_key_that_lay_empty_empty(tmp_path):
    st = _make.stand(tmp_path, values={START: None, END: 8}, fed=(START.key, END.key))
    got = st.api.fed_put([Held(START.key, "21"), Held(END.key, "99")])
    assert got.failed == END.key
    held = st.files.files()[place(START)[0]]
    assert START.key in held and held[START.key] is None, "откат записал на место пустого ключа значение"
    assert st.files.get(START) == START.default and st.files.get(END) == 8
