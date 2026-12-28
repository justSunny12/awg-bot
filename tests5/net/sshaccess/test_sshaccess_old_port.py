"""Прежний порт в правиле входа из туннеля после смены: уходит вместе с исходом, а не ближайшей сверкой, — и только
если sshd прочитан и на прежнем порту его нет. Модули `sshaccess` и `firewall` — настоящие, связаны портом `Sshd`.

Цена ошибки: после «порт сменён» таблица ещё такт монитора держит прежний порт; либо прежний порт снят, пока sshd его
слушает или его не узнать, — устройства администратора теряют вход из туннеля.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefused
from tests5.net.firewall._make import fw_stand, last_put, off, on, ports_of
from tests5.net.firewall._make import tick as sync

from ._make import Scene, sshaccess_stand, sshd_port

TICK, EVT = "sshaccess.change", "evt_firewall_ssh_port_change"


def _pair(tmp_path, settings):
    """Два стенда: таблица — у настоящего `firewall`, порты sshd ему отвечает настоящий `sshaccess`."""
    fw, w = fw_stand(tmp_path / "table", settings=settings)
    scene = Scene(table=22, listening=(22,))
    scene.firewall = fw.api
    st, _ = sshaccess_stand(tmp_path / "access", scene)
    port = sshd_port(st)
    w.sshd.answer_with("listening", port.listening)
    w.sshd.answer_with("changing", port.changing)
    fw.api.sync()
    return st, scene, fw, w


@pytest.mark.parametrize("settings", [on("192.0.2.10"), off()], ids=["filter", "nat-only"])
def test_the_old_port_leaves_the_table_with_the_outcome(tmp_path, settings):
    st, _, _, w = _pair(tmp_path, settings)
    st.api.port_change(2222)
    assert ports_of(w.scene.accepted) == {22, 2222}, "sshd ещё на прежнем порту, а вход к нему закрыт"
    st.tick(TICK)
    assert st.events.kinds() == [(EVT, "done")]
    assert ports_of(w.scene.accepted) == {2222} and w.scene.accepted.ssh_port == 2222, "прежний порт ждёт сверки"


def test_ports_that_cannot_be_read_after_the_change_keep_both_until_the_sync(tmp_path):
    st, scene, fw, w = _pair(tmp_path, on("192.0.2.10"))
    st.api.port_change(2222)
    waited = scene._wait

    def wait_then_silent(**args):
        got = waited(**args)
        scene.listening = None                   # задание удалось, а порты sshd службой хоста уже не прочитать
        return got
    scene.host.reset("job.wait")
    scene.host.answer_with("job.wait", wait_then_silent)
    st.tick(TICK)
    assert st.events.kinds() == [(EVT, "done")]
    assert ports_of(last_put(w)) == {22, 2222}, "прежний порт снят по незнанию"
    scene.listening = (2222,)
    sync(fw)
    assert ports_of(w.scene.accepted) == {2222}


def test_a_table_that_did_not_stand_does_not_hold_the_outcome(tmp_path):
    st, _, fw, w = _pair(tmp_path, on("192.0.2.10"))
    st.api.port_change(2222)
    w.scene.refuse("fw.host_put")
    st.tick(TICK)
    assert st.events.kinds() == [(EVT, "done")] and fw.api.filter().ssh_port == 2222
    assert ports_of(w.scene.accepted) == {22, 2222}
    w.scene.allow("fw.host_put")
    sync(fw)
    assert ports_of(w.scene.accepted) == {2222}


def test_a_lost_result_with_unread_ports_leaves_both(tmp_path):
    st, scene, _, w = _pair(tmp_path, on("192.0.2.10"))
    st.api.port_change(2222)
    scene.wait_unknown, scene.listening = True, None
    with pytest.raises(HostRefused):
        st.tick(TICK)
    assert ports_of(w.scene.accepted) == {22, 2222} and st.events.kinds() == []
