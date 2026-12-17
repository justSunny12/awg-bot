"""Откат записи настроек от сервера AWG (`fed_put`): файл — как лежал, действующее — как было до пачки.

Цена ошибки: значение, отвергнутое при старте (вне пределов), после неудачной пачки начинает действовать; ключ,
лежавший пустым, читается как `None` и роняет пересчёт расписания; планировщик и администратор о возврате не
узнают — такт остаётся на записанном пачкой сроке.
"""
from __future__ import annotations

from awgbot.agent.notify.eventq import model as eventq_model
from awgbot.agent.settings.model import Held

from . import _make

START, END = eventq_model.QUIET_START, eventq_model.QUIET_END
FED = (START.key, END.key)


def _fail_on_end(st: _make.SettingsStand) -> None:
    got = st.api.fed_put([Held(START.key, "21"), Held(END.key, "99")])
    assert got.failed == END.key, "пачка не отказала на втором ключе"


def _lying(st: _make.SettingsStand) -> object:
    return st.files.files()[START.file].get(START.key, "нет")


def test_undo_of_a_value_refused_at_start_returns_the_working_value(tmp_path):
    st = _make.stand(tmp_path, values={START: 25, END: 8}, fed=FED)
    before = st.files.get(START)
    assert before != 25, "значение вне пределов принято при старте"
    _fail_on_end(st)
    assert st.files.get(START) == before, "откат положил в действующее отвергнутое значение файла"
    assert _lying(st) == 25, "файл не вернулся"
    keys = [i["key"] for i in _make.items(st)]
    assert START.key in keys, "о непринятом после отката не сказано событием"
    assert [e.variant for e in st.events.of(_make.REFUSED)] == ["start"], "откат повторил тот же перечень непринятого"


def test_undo_of_a_key_lying_empty_never_reads_none_and_tells_the_planner(tmp_path):
    st = _make.stand(tmp_path, values={START: None, END: 8}, fed=FED)
    heard: list[object] = []
    planned: list[object] = []
    st.files.on_put(lambda key: heard.append(st.files.get(START)) if key == START.key else None)
    told = st.sched.setting_changed

    def setting_changed(keys):
        if START.key in keys:
            planned.append(st.files.get(START))
        told(keys)

    st.sched.setting_changed = setting_changed           # type: ignore[method-assign]
    _fail_on_end(st)
    assert None not in heard and None not in planned, "действующее значение побывало пустым"
    assert heard[-1] == START.default, "слушатель не услышал возврат к умолчанию"
    assert planned and planned[-1] == START.default, "планировщику не сказано о возврате"
    assert st.files.get(START) == START.default
    assert _lying(st) is None, "файл не вернулся: ключ лежал пустым"
