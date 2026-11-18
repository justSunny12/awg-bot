"""Копия настроек шлюза: `kept` (что едет серверу) и `kept_put` (приём копии) — только ключи с `keep`.

Цена ошибки: в копию шлюза уезжает чужая настройка (и после восстановления перезаписывает чужое);
приём копии посреди отказа оставляет половину значений новыми, половину старыми; значение копии вне
правил ключа ложится в файл.
"""
from __future__ import annotations

import json

from awgbot.agent.notify.eventq import model as eventq_model
from awgbot.agent.notify.mail import model as mail_model
from awgbot.agent.settings import model as settings_model
from awgbot.agent.settings.model import Kept

from . import _make
from ._make import CHANGED

START, END, ON = eventq_model.QUIET_START, eventq_model.QUIET_END, eventq_model.QUIET_ON


def test_kept_gives_only_keep_keys_present_in_the_files(tmp_path):
    st = _make.stand(tmp_path, values={START: 22, ON: True, settings_model.MONITOR_MINUTES: 5})
    got = {k.key: json.loads(k.value) for k in st.api.kept()}
    assert got == {START.key: 22, ON.key: True}, \
        "в копию шлюза ушла настройка без keep или ключ, которого нет в файле"


def test_kept_put_writes_keep_keys_and_tells_the_owners_and_interfaces(tmp_path):
    st = _make.stand(tmp_path)
    got = st.api.kept_put([Kept(START.key, "21"), Kept(END.key, "6")])
    assert set(got.written) == {START.key, END.key} and got.failed == ""
    assert (st.files.get(START), st.files.get(END)) == (21, 6)
    assert set(st.changed) == {START.key, END.key}, "владельцы не узнали о приёме копии"
    assert CHANGED in st.events.signals()


def test_a_failure_in_the_middle_returns_the_written_ones_to_the_previous_values(tmp_path):
    st = _make.stand(tmp_path, values={START: 22, END: 8})
    got = st.api.kept_put([Kept(START.key, "21"), Kept(END.key, "99")])
    assert got.failed == END.key, "не назван ключ, на котором приём копии отказал"
    assert got.written == (), "после отката названы записанными ключи, которые возвращены к прежним значениям"
    assert (st.files.get(START), st.files.get(END)) == (22, 8), "копия применилась наполовину"
    assert st.changed == [], "владельцам названо изменение, которое откачено"
    assert st.api.get([START.key])[0].text == "22", "в файле осталось значение из отвергнутой копии"


def test_a_key_without_keep_in_the_copy_is_refused(tmp_path):
    st = _make.stand(tmp_path, values={settings_model.MONITOR_MINUTES: 5})
    got = st.api.kept_put([Kept(settings_model.MONITOR_MINUTES.key, "9")])
    assert got.failed == settings_model.MONITOR_MINUTES.key, "копия переписала настройку без keep"
    assert st.files.get(settings_model.MONITOR_MINUTES) == 5


def test_the_owner_check_applies_to_the_copy_too(tmp_path):
    from awgbot.proto.errors import ApiError

    def no_box(text: str) -> object:
        raise ApiError("failed", {"why": mail_model.NO_MAILBOX})

    st = _make.stand(tmp_path, checks={mail_model.FALLBACK.key: no_box})
    got = st.api.kept_put([Kept(mail_model.FALLBACK.key, "true")])
    assert got.failed == mail_model.FALLBACK.key and st.files.get(mail_model.FALLBACK) is False, \
        "копия включила аварии на e-mail без ящика"


def test_a_failure_in_the_middle_takes_off_again_a_key_that_was_not_in_the_file(tmp_path):
    """Ключа прежде в файле не было — после отката его снова нет, а не умолчание: записанное умолчание
    `kept()` повезло бы серверу как заданное, и смена умолчания в новом выпуске до шлюза не дошла бы."""
    st = _make.stand(tmp_path, values={END: 8})
    got = st.api.kept_put([Kept(START.key, "21"), Kept(END.key, "99")])
    assert got.failed == END.key
    assert START.key not in {k.key for k in st.api.kept()}, "откат оставил в файле ключ, которого там не было"
    assert all(START.key not in keys for keys in st.files.files().values())
    assert st.files.get(START) == START.default and st.files.get(END) == 8
