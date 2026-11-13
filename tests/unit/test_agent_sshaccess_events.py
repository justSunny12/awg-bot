"""Слова такта модуля порта входа — событиями очереди, которые выпускает сам
модуль: расхождение порта (последовали за владельцем или предупредили), «вход
открыт всем»; событие и отметка «сказано» — одним шагом.

Цена ошибки: такт, вызванный мимо прежней обёртки (провод), ставит отметку и
молчит — администратор заперт и не знает; отметка без события после обрыва —
слово не повторится никогда; второе событие на тот же порт — шум.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.events import EmitError, Events
from awgbot.agent.sshaccess import store as ssh_store
from awgbot.agent.sshaccess.ops import Allowed, Ports, SshAccess
from awgbot.proto import events as ev
from tests import eventkit
from tests.sshstand import OMV, Stand

pytestmark = pytest.mark.unit

SILENT = Allowed(allow=("dyn.example.org",), unresolved=("dyn.example.org",))


@pytest.fixture
def st(tmp_path):
    s = Stand(tmp_path / "a.db")
    yield s
    s.close()


def _mod(st: Stand, events: Events) -> SshAccess:
    return SshAccess(st.kernel, ports=Ports(sshd=st.sshd, settings=st.settings, filter=st.filter), events=events)


@pytest.fixture
def q(st) -> Events:
    return Events(st.kernel, strict=True)


def test_a_locked_port_is_one_event_with_both_ports(st, q):
    st.filter.on = True
    st.sshd.ports = [2222]
    ssh = _mod(st, q)
    assert len(ssh.drift_tick()) == 1
    (note,) = eventkit.queued(q)
    assert (note.kind, note.variant, note.role) == (ev.evt_firewall_ssh_port_locked, "", "admin")
    assert note.fields == {"listening": 2222, "conf": 22}
    assert ssh.drift_tick() == [] and len(eventkit.queued(q)) == 1, "тот же порт — второго события нет"


def test_a_followed_port_names_the_owner_after_the_setting_is_written(st, q):
    st.filter.on = True
    st.sshd.who = OMV
    st.sshd.ports = [2222]
    _mod(st, q).drift_tick()
    (note,) = eventkit.queued(q)
    assert (note.kind, note.variant) == (ev.evt_firewall_ssh_port_followed, "server")
    assert note.fields == {"before": 22, "after": 2222, "owner": "omv"} and st.settings.port == 2222


def test_open_to_all_is_one_event_per_set_of_names(st, q):
    st.filter.on = True
    st.filter.got = SILENT
    ssh = _mod(st, q)
    ssh.open_tick()
    ssh.open_tick()
    assert eventkit.said_names(q) == [ev.evt_firewall_ssh_open_to_all]
    assert eventkit.queued(q)[0].fields == {"names": ["dyn.example.org"]}


def test_the_contract_tick_speaks_too(st, q):
    st.filter.on = True
    st.sshd.ports = [2222]
    st.filter.got = SILENT
    assert len(_mod(st, q).tick()) == 2
    assert eventkit.said_names(q) == [ev.evt_firewall_ssh_port_locked, ev.evt_firewall_ssh_open_to_all]


def test_a_word_that_cannot_be_queued_leaves_no_mark(st):
    """Очередь отказала (событие не по её каталогу) — отметка «сказано» не осталась:
    следующий такт скажет снова."""
    st.filter.on = True
    st.sshd.ports = [2222]
    st.filter.got = SILENT
    ssh = _mod(st, Events(st.kernel, strict=True, catalog={}))
    with pytest.raises(EmitError):
        ssh.drift_tick()
    with pytest.raises(EmitError):
        ssh.open_tick()
    assert st.key(ssh_store.DRIFT_SEEN) is None and st.key(ssh_store.OPEN_SEEN) is None
