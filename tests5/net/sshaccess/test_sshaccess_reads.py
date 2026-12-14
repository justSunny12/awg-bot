"""Чтения `sshaccess`: порт sshd тремя исходами, владелец конфига, занятость порта, порт `firewall.Sshd`.

Цена ошибки: служба хоста не ответила, а панель пишет «sshd не запущен» (администратор чинит то, что работает)
или «расхождения нет» (порт sshd открыт из туннеля всем); «владельца не узнать» становится «владельца нет» и
бот меняет порт в конфиге, который через минуту перепишет OMV; занятый порт показан свободным и смена порта
обрывает чужую службу; постоянное правило входа из туннеля по незнанию сужается на порт по умолчанию.
"""
from __future__ import annotations

import pytest

from awgbot.agent.sshaccess.model import Busy, PortFact, SshdOwner
from awgbot.proto.errors import HostRefusal
from tests5.kit import refused

from ._make import Scene, sshaccess_stand, sshd_port


def test_sshd_listening_on_the_table_port_is_no_drift(tmp_path):
    st, _ = sshaccess_stand(tmp_path, Scene(table=22, listening=(22,)))
    assert st.api.port() == PortFact(table=22, sshd="listening", listening=[22], why=None, drift=False)


def test_sshd_listening_elsewhere_is_a_drift(tmp_path):
    st, _ = sshaccess_stand(tmp_path, Scene(table=22, listening=(2222,)))
    got = st.api.port()
    assert (got.sshd, got.listening, got.drift) == ("listening", [2222], True)


def test_sshd_listening_on_two_ports_one_of_them_the_table_port_is_no_drift(tmp_path):
    """`Port 22` и `Port 2222` разом: таблица держит один из них — расхождения нет."""
    st, _ = sshaccess_stand(tmp_path, Scene(table=22, listening=(22, 2222)))
    got = st.api.port()
    assert (got.sshd, got.listening, got.drift) == ("listening", [22, 2222], False)


def test_an_empty_answer_is_a_stopped_sshd_without_drift(tmp_path):
    st, _ = sshaccess_stand(tmp_path, Scene(table=22, listening=()))
    assert st.api.port() == PortFact(table=22, sshd="stopped", listening=[], why=None, drift=False)


def test_a_refused_answer_is_unknown_with_the_refusal_not_stopped_and_not_an_error(tmp_path):
    """Порт таблицы известен всегда: операция не отказывает, а называет «не удалось узнать» с причиной."""
    st, _ = sshaccess_stand(tmp_path, Scene(table=2200, listening=None))
    got = st.api.port()
    assert got.sshd == "unknown", "отказ службы хоста принят за ответ о sshd"
    assert (got.table, got.listening, got.drift) == (2200, [], False)
    assert isinstance(got.why, HostRefusal) and (got.why.op, got.why.code, got.why.why) == \
        ("host.sshd_listening", "failed", "timeout"), "причина «не удалось узнать» потеряна"


def test_the_owner_is_none_when_nobody_owns_the_config(tmp_path):
    st, _ = sshaccess_stand(tmp_path, Scene(owner=""))
    got = st.api.owner()
    assert isinstance(got, SshdOwner) and (got.kind, got.detail) == ("none", "")


@pytest.mark.parametrize("kind", ["omv", "generator"])
def test_a_foreign_owner_is_named_with_its_files(tmp_path, kind):
    st, scene = sshaccess_stand(tmp_path, Scene(owner=kind))
    scene.owner_detail = "Managed by configuration generator"
    got = st.api.owner()
    assert (got.kind, got.files, got.detail) == (kind, ["/etc/ssh/sshd_config"], scene.owner_detail)


def test_an_unknown_owner_is_a_refusal_not_no_owner(tmp_path):
    st, _ = sshaccess_stand(tmp_path, Scene(owner=None))
    e = refused(st.api.owner)
    assert (e.name, e.data.get("via"), e.data.get("op")) == ("unavailable", "core", "host.sshd_owner"), \
        "«не узнать» владельца стало ответом"


def test_a_free_port_is_none_and_a_held_one_names_the_process(tmp_path):
    scene = Scene()
    scene.busy = {8080: "nginx", 8443: None}
    st, _ = sshaccess_stand(tmp_path, scene)
    assert st.api.port_busy(2222) is None
    assert st.api.port_busy(8080) == Busy(port=8080, by="nginx")
    assert st.api.port_busy(8443) == Busy(port=8443, by=None), "сокет без имени процесса показан свободным"


def test_the_own_current_port_is_busy(tmp_path):
    st, _ = sshaccess_stand(tmp_path, Scene(listening=(22,)))
    assert st.api.port_busy(22) == Busy(port=22, by="sshd")


def test_an_unknown_busy_answer_is_a_refusal(tmp_path):
    scene = Scene()
    scene.busy_unknown = True
    st, _ = sshaccess_stand(tmp_path, scene)
    e = refused(st.api.port_busy, 2222)
    assert (e.name, e.data.get("via")) == ("unavailable", "core"), "отказ службы хоста стал «порт свободен»"


@pytest.mark.parametrize(("listening", "want"), [((22, 2222), [22, 2222]), ((), []), (None, None)])
def test_the_sshd_port_of_the_firewall_tells_ports_stopped_and_unknown_apart(tmp_path, listening, want):
    """Порт `firewall.Sshd`: пусто — sshd не запущен (правило — на порту таблицы), `None` — не узнать (правило
    держит прежние порты). Смешай их — и при незнании правило входа из туннеля сужается."""
    st, _ = sshaccess_stand(tmp_path, Scene(listening=listening))
    assert sshd_port(st).listening() == want
