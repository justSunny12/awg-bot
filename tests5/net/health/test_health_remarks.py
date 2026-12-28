"""«Больше не показывать» под замечаниями при запуске (`Built.sift` модуля health, `health.remarks_mute`).

Цена ошибки: заглушённое приходит при каждом старте; вместе с ним молчит новое, о котором человек не знает; исправленное и
сломавшееся снова не сказано; нажатие под старым сообщением глушит то, чего в нём не было.
"""
from __future__ import annotations

from . import _make

SSH, DISK = "filter_off", "disk_low"


def _both(st):
    return st.api, st.built.sift


def test_the_muted_stay_silent_and_the_new_is_told(tmp_path):
    api, sift = _both(_make.health_stand(tmp_path))
    said = sift((SSH,), True)
    assert said.told == {SSH} and api.remarks_mute(said.mark) is True
    assert sift((SSH,), True).told == frozenset()
    assert sift((SSH, DISK), True).told == {DISK}


def test_the_decision_outlives_the_process(tmp_path):
    st = _make.health_stand(tmp_path)
    api, sift = _both(st)
    api.remarks_mute(sift((SSH,), True).mark)
    assert _make.rebuild(st).sift((SSH,), True).told == frozenset()


def test_what_was_fixed_and_came_back_is_told_again(tmp_path):
    api, sift = _both(_make.health_stand(tmp_path))
    api.remarks_mute(sift((SSH,), True).mark)
    sift((), False)
    assert sift((SSH,), True).told == frozenset(), "не прочитано — не исправлено"
    sift((), True)
    assert sift((SSH,), True).told == {SSH}


def test_an_old_button_mutes_only_what_its_message_named(tmp_path):
    api, sift = _both(_make.health_stand(tmp_path))
    old = sift((SSH,), True).mark
    now = sift((DISK, SSH), True)
    assert api.remarks_mute(old) is False and sift((DISK, SSH), True).told == {SSH, DISK}
    assert now.mark == sift((SSH, DISK), True).mark, "тот же набор — та же отметка"
    assert api.remarks_mute(now.mark) is True
    sift((DISK, SSH), True)
    assert api.remarks_mute(now.mark) is True, "повтор под тем же сообщением — не «сменились»"


def test_nothing_told_yet_is_nothing_to_mute(tmp_path):
    api, sift = _both(_make.health_stand(tmp_path))
    assert api.remarks_mute(sift((), True).mark) is False
