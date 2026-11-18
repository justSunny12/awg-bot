"""Формы сборки (`kernel/wiring.py`): места портов `Bind`/`Plug`, положение без пары `Solo`, `Built`.

Цена ошибки: порт, привязанный дважды, тихо подменяет исполнение верхнего модуля другим; порт без
привязки отвечает `None` вместо отказа сборки — модуль решает по «пустому» ответу; соседа по
соединению нет, а модуль получает старое исполнение отключившегося бота.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.wiring import AssemblyError, Bind, Built, Plug, Remark, Solo, Start


class _Impl:
    pass


def test_a_port_is_taken_only_after_it_is_put():
    place: Bind[_Impl] = Bind("updates.hold")
    assert place.bound is False
    with pytest.raises(AssemblyError, match="updates.hold"):
        place.get()
    impl = _Impl()
    place.put(impl)
    assert place.bound is True and place.get() is impl


def test_a_port_is_put_once():
    place: Bind[_Impl] = Bind("updates.hold")
    first = _Impl()
    place.put(first)
    with pytest.raises(AssemblyError, match="дважды"):
        place.put(_Impl())
    assert place.get() is first, "вторая привязка подменила первую"


def test_a_plug_answers_with_absent_until_the_neighbour_connects_and_after_it_leaves():
    absent, bot = _Impl(), _Impl()
    place: Plug[_Impl] = Plug(absent)
    assert place.get() is absent
    place.plug(bot)
    assert place.get() is bot
    place.plug(None)
    assert place.get() is absent, "после ухода соседа осталось его исполнение"


def test_without_a_pair_this_process_writes_nothing_is_barred_and_held_is_not_asked():
    solo = Solo()
    assert solo.here() is True and solo.barred() is False
    with pytest.raises(AssemblyError):
        solo.held()


def test_a_built_declares_nothing_beyond_its_api_by_default():
    b: Built[object] = Built(name="updates", contract=object, api=object())
    assert (b.jobs, b.tasks, b.starts, b.remarks, dict(b.acks), b.once) == ((), (), (), None, {}, frozenset())
    assert dict(b.setting_checks) == {} and dict(b.setting_reacts) == {}


def test_a_start_step_is_before_listen_and_not_fatal_by_default():
    step = Start("settings.load", lambda: None)
    assert (step.fatal, step.after_listen) == (False, False)
    assert Remark("disk_low", 40).data == {}
