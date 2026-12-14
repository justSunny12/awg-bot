"""Общий договор `sshaccess` на шлюзе: порт входа, владелец конфига, занятость порта, смена порта.

Цена ошибки: sshd переведён на порт, который таблица обвязки ещё не открыла, — администратор теряет SSH на шлюз;
sshd порт не принял, а таблица держит новый — вход закрыт; порт меняют в конфиге, которым владеет OMV, и OMV
возвращает его; «не удалось узнать» показано как «sshd не запущен» (Г-15).
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError
from tests5.kit import refused

from ._make import Scene, gw_ssh_stand, ssh, table


def _why(e: pytest.ExceptionInfo[ApiError]) -> tuple[str, object]:
    return e.value.name, e.value.data.get("why")


def test_the_port_fact_has_three_positions(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}, listening=(22,)))
    got = ssh(st).port()
    assert (got.table, got.sshd, got.listening, got.why, got.drift) == (22, "listening", [22], None, False)
    scene.listening = (2222,)
    got = ssh(st).port()
    assert (got.sshd, got.listening, got.drift) == ("listening", [2222], True)
    scene.listening = ()
    got = ssh(st).port()
    assert (got.sshd, got.listening, got.drift) == ("stopped", [], False)
    scene.listening = None
    got = ssh(st).port()
    assert (got.sshd, got.listening, got.drift) == ("unknown", [], False), "«не узнать» стало «не запущен»"
    assert got.why is not None and got.why.op == "host.sshd_listening"
    assert got.table == 22, "порт таблицы известен всегда"


def test_the_owner_is_read_and_an_unknown_owner_is_a_refusal(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(owner="omv"))
    scene.owner_detail = "Managed by OpenMediaVault"
    got = ssh(st).owner()
    assert (got.kind, got.detail) == ("omv", scene.owner_detail)
    scene.owner = None
    e = refused(ssh(st).owner)
    assert (e.name, e.data.get("via"), e.data.get("op")) == ("unavailable", "core", "host.sshd_owner"), \
        "«не узнать» стало «владельца нет»"


def test_port_busy_names_the_process_and_a_free_port_is_none(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path)
    scene.busy = {8080: "nginx"}
    got = ssh(st).port_busy(8080)
    assert (got.port, got.by) == (8080, "nginx")
    assert ssh(st).port_busy(2222) is None


def test_the_table_opens_the_new_port_before_sshd_moves(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}, listening=(22,)))
    got = ssh(st).port_change(2222)
    assert got.table == 2222 and got.change is not None, "ответ — не состояние принятой смены"
    assert scene.port_writes() == [("file", 2222), ("reassert", "ssh_port"), ("sshd", 2222)], \
        "sshd переведён раньше, чем таблица обвязки открыла новый порт"
    st.tick("gw.sshaccess.change")
    got = ssh(st).port()
    assert (got.table, got.sshd, got.listening, got.drift, got.change) == (2222, "listening", [2222], False, None)


def test_an_own_port_change_is_not_told_as_following_sshd(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}, listening=(22,)))
    ssh(st).port_change(2222)
    followed, _ = st.api.follow(scene.probe(table(ports=(2222,))))
    assert followed is None and st.events.kinds() == [], "своя смена порта сказана как «таблица последовала за sshd»"


def test_a_port_refused_by_sshd_returns_the_table(tmp_path):
    scene = Scene(file={"ssh_port": 22}, listening=(22,))
    scene.job_end = ("refused", "sshd_check")
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    ssh(st).port_change(2222)
    st.tick("gw.sshaccess.change")
    assert [(k, v) for k, v in st.events.kinds()] == [("evt_gateway_ssh_port_change", "failed")]
    assert st.events.of("evt_gateway_ssh_port_change")[0].fields["reason"] == "check"
    writes = scene.port_writes()
    assert writes[:3] == [("file", 2222), ("reassert", "ssh_port"), ("sshd", 2222)]
    assert writes[3:] == [("file", 22), ("reassert", "ssh_port")], "таблица не возвращена на прежний порт"
    assert scene.file.get("ssh_port") == 22


def test_a_stopped_sshd_is_refused_as_down_and_writes_nothing(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}, listening=()))
    with pytest.raises(ApiError) as e:
        ssh(st).port_change(2222)
    assert _why(e) == ("failed", "sshd_down")
    assert scene.port_writes() == []


def test_an_unread_listening_port_is_a_host_refusal_not_sshd_down(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}, listening=None))
    e = refused(ssh(st).port_change, 2222)
    assert (e.name, e.data.get("via"), e.data.get("op")) == ("unavailable", "core", "host.sshd_listening"), \
        "«не удалось узнать» выдано за «sshd не запущен»"
    assert scene.port_writes() == []


def test_the_same_port_is_refused_and_writes_nothing(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}, listening=(22,)))
    with pytest.raises(ApiError) as e:
        ssh(st).port_change(22)
    assert _why(e) == ("failed", "same") and e.value.data.get("port") == 22
    assert scene.port_writes() == []


def test_a_busy_port_is_refused_with_its_process_and_writes_nothing(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}, listening=(22,)))
    scene.busy = {8080: "nginx"}
    with pytest.raises(ApiError) as e:
        ssh(st).port_change(8080)
    assert _why(e) == ("failed", "port_taken") and (e.value.data.get("port"), e.value.data.get("by")) == (8080, "nginx")
    assert scene.port_writes() == []


@pytest.mark.parametrize("kind", ["omv", "generator"])
def test_a_foreign_owner_is_refused_and_writes_nothing(tmp_path, kind):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}, listening=(2200, 2201), owner=kind))
    with pytest.raises(ApiError) as e:
        ssh(st).port_change(2222)
    assert _why(e) == ("failed", "foreign_owner")
    assert (e.value.data.get("kind"), e.value.data.get("listening")) == (kind, 2200)
    assert scene.port_writes() == []


def test_an_unknown_owner_changes_nothing(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}, listening=(22,), owner=None))
    e = refused(ssh(st).port_change, 2222)
    assert (e.name, e.data.get("via"), e.data.get("op")) == ("unavailable", "core", "host.sshd_owner")
    assert scene.port_writes() == []


def test_an_accepted_change_whose_reread_is_refused_is_still_the_accepted_change(tmp_path):
    """Смена принята (задание запущено, исход доведёт такт); отказ чтения файла после — не отказ приёма."""
    st, scene = _stand_for_reread(tmp_path)
    got = ssh(st).port_change(2222)
    assert got.table == 2222 and got.change is not None and (got.change.before, got.change.after) == (22, 2222)


def _stand_for_reread(tmp_path):
    """Шлюз, у которого после запуска задания смены порта отказывает чтение `firewall.env`."""
    scene = Scene(file={"ssh_port": 22}, listening=(22,))
    start = scene._start

    def then_refuse(port: int):
        got = start(port)
        scene.refuse("fw.gw_local")
        return got
    scene.host.reset("host.sshd_port_put").answer_with("host.sshd_port_put",
                                                       scene._logged("host.sshd_port_put", then_refuse))
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    return st, scene
