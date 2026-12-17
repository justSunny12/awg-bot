"""Настройки, которые на хосте задаёт сервер AWG: `values` (действующие значения) и `fed_put` (запись присланного),
`set` таких ключей не пишет.

Механизм модуля: какие ключи «от сервера», называет сборка роли (`build(fed=…)`; у шлюза — настройки наблюдения
документа). Ключи здесь — любые объявленные: модулю всё равно, чьи они.

Цена ошибки: на шлюзе ключ, который задаёт сервер, правится операцией и расходится с сервером до следующего
документа; запись посреди отказа оставляет половину значений новыми; значение вне правил ключа ложится в файл;
отпечаток стоящего считается по файлу, а не по действующему — сервер шлёт раздел без конца.
"""
from __future__ import annotations

import json

import pytest

from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.notify.eventq import model as eventq_model
from awgbot.agent.notify.mail import model as mail_model
from awgbot.agent.settings import model as settings_model
from awgbot.agent.settings.model import FED, Held
from awgbot.proto.errors import ApiError

from . import _make
from ._make import CHANGED

START, END, ON = eventq_model.QUIET_START, eventq_model.QUIET_END, eventq_model.QUIET_ON
FALLBACK = mail_model.FALLBACK
KEYS = (START.key, END.key, ON.key, FALLBACK.key)


def test_values_give_the_working_values_of_declared_keys(tmp_path):
    """Ключа в файле нет — умолчание; не объявлен — в ответ не идёт; значение — JSON-словом."""
    st = _make.stand(tmp_path, values={START: 22})
    got = {h.key: json.loads(h.value) for h in st.api.values([START.key, END.key, ON.key, "app.nowhere.key"])}
    assert got == {START.key: 22, END.key: END.default, ON.key: ON.default}


def test_values_give_the_working_value_not_the_refused_one_of_the_file(tmp_path):
    st = _make.stand(tmp_path, values={START: 25})
    assert json.loads(st.api.values([START.key])[0].value) == START.default, "отдано непринятое значение файла"


def test_fed_put_writes_the_fed_keys_and_tells_the_owners_and_interfaces(tmp_path):
    st = _make.stand(tmp_path, fed=KEYS)
    got = st.api.fed_put([Held(START.key, "21"), Held(END.key, "6")])
    assert set(got.written) == {START.key, END.key} and got.failed == "" and got.why == ""
    assert (st.files.get(START), st.files.get(END)) == (21, 6)
    assert set(st.changed) == {START.key, END.key}, "владельцы не узнали о записи"
    assert CHANGED in st.events.signals()
    assert set(st.planned) >= {START.key, END.key}, "планировщику не сказано: период такта не пересчитан бы"


def test_a_failure_in_the_middle_returns_the_written_ones_to_the_previous_values(tmp_path):
    st = _make.stand(tmp_path, values={START: 22, END: 8}, fed=KEYS)
    got = st.api.fed_put([Held(START.key, "21"), Held(END.key, "99")])
    assert (got.failed, got.why) == (END.key, "value"), "не назван ключ, на котором запись отказала"
    assert got.written == (), "после отката названы записанными ключи, которые возвращены к прежним значениям"
    assert (st.files.get(START), st.files.get(END)) == (22, 8), "присланное легло наполовину"
    assert st.changed == [], "владельцам названо изменение, которое откачено"
    assert st.api.get([START.key])[0].text == "22", "в файле осталось значение отвергнутой пачки"


def test_a_value_out_of_the_limits_of_its_key_is_not_written(tmp_path):
    st = _make.stand(tmp_path, values={START: 22}, fed=KEYS)
    got = st.api.fed_put([Held(START.key, "24")])
    assert (got.failed, got.why) == (START.key, "value") and st.files.get(START) == 22, "легло значение вне пределов"


def test_a_key_the_server_does_not_set_here_is_refused(tmp_path):
    st = _make.stand(tmp_path, values={settings_model.MONITOR_MINUTES: 5}, fed=KEYS)
    got = st.api.fed_put([Held(settings_model.MONITOR_MINUTES.key, "9")])
    assert got.failed == settings_model.MONITOR_MINUTES.key, "сервер переписал ключ, который ему не отдан"
    assert st.files.get(settings_model.MONITOR_MINUTES) == 5


def test_on_a_host_without_fed_keys_nothing_is_written(tmp_path):
    st = _make.stand(tmp_path, values={START: 22})
    assert st.api.fed_put([Held(START.key, "21")]).failed == START.key and st.files.get(START) == 22


def test_the_owner_check_applies_to_the_fed_values_too(tmp_path):
    def no_box(text: str) -> object:
        raise ApiError("failed", {"why": mail_model.NO_MAILBOX})

    st = _make.stand(tmp_path, checks={FALLBACK.key: no_box}, fed=KEYS)
    got = st.api.fed_put([Held(FALLBACK.key, "true")])
    assert got.failed == FALLBACK.key and st.files.get(FALLBACK) is False, "включены аварии на e-mail без ящика"


def test_a_file_that_cannot_be_written_is_named_as_write(tmp_path, monkeypatch):
    st = _make.stand(tmp_path, values={START: 22}, fed=KEYS)

    def broken(*args, **kwargs):
        raise OSError("read-only file system")

    monkeypatch.setattr(st.files, "put", broken)
    got = st.api.fed_put([Held(START.key, "21")])
    assert (got.failed, got.why) == (START.key, "write"), "отказ записи файла назван непринятым значением"


def test_a_failure_in_the_middle_takes_off_again_a_key_that_was_not_in_the_file(tmp_path):
    """Ключа прежде в файле не было — после отката его снова нет, а не умолчание: такой ключ и дальше берёт
    умолчание своего выпуска."""
    st = _make.stand(tmp_path, values={END: 8}, fed=KEYS)
    got = st.api.fed_put([Held(START.key, "21"), Held(END.key, "99")])
    assert got.failed == END.key
    assert all(START.key not in keys for keys in st.files.files().values()), "откат оставил ключ, которого не было"
    assert st.files.get(START) == START.default and st.files.get(END) == 8


def test_set_does_not_write_a_key_the_server_sets_here(tmp_path):
    st = _make.stand(tmp_path, values={START: 22}, fed=KEYS)
    with pytest.raises(ApiError) as e:
        st.api.set(START.key, "21")
    assert e.value.name == "invalid" and e.value.data == {"why": FED, "key": START.key}
    assert st.files.get(START) == 22
    assert [r.writable for r in st.api.rules([START.key])] == [False], "ключ сервера показан доступным для правки"


def test_set_still_writes_the_same_key_where_the_server_does_not_set_it(tmp_path):
    st = _make.stand(tmp_path, values={START: 22})
    assert st.api.set(START.key, "21").text == "21"
    assert [r.writable for r in st.api.rules([START.key])] == [True]


def test_a_fed_key_the_role_does_not_declare_stops_the_assembly(tmp_path):
    with pytest.raises(AssemblyError):
        _make.stand(tmp_path, fed=("app.gateway.nowhere",))
