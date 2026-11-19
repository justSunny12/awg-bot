"""Смена порта входа: «таблица → sshd → откат», проверки до смены и что при каждом отказе осталось записанным.

Цена ошибки: sshd переведён на порт, который таблица ещё не открыла, — администратор теряет SSH; sshd порт не
принял, а таблица держит новый — вход закрыт снаружи; порт меняется в конфиге, которым владеет OMV, и OMV
возвращает его при следующем применении — таблица и sshd расходятся; отказ до смены всё же что-то записал.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError
from tests5.kit import refused

from ._make import Scene, sshaccess_stand


def _why(e: pytest.ExceptionInfo[ApiError]) -> tuple[str, object]:
    return e.value.name, e.value.data.get("why")


def test_the_table_opens_the_new_port_before_sshd_moves_and_the_answer_is_the_old_port(tmp_path):
    st, scene = sshaccess_stand(tmp_path, Scene(table=22, listening=(22,)))
    assert st.api.port_change(2222) == 22, "ответ — не прежний порт"
    assert scene.writes() == [("firewall.ssh_port_put", 2222), ("host.sshd_port_put", 2222)], \
        "sshd переведён раньше, чем таблица открыла новый порт"
    assert "job.wait" in scene.ops(), "исход задания смены порта не дождались"


def test_a_port_refused_by_sshd_returns_the_table_and_names_how(tmp_path):
    scene = Scene(table=22, listening=(22,))
    scene.job_end = ("refused", "sshd_check")
    st, _ = sshaccess_stand(tmp_path, scene)
    with pytest.raises(ApiError) as e:
        st.api.port_change(2222)
    assert _why(e) == ("failed", "sshd")
    assert e.value.data.get("how") == "check", "причина задания не переведена в слово PutHow без приставки"
    assert "path" in e.value.data and "detail" in e.value.data
    assert scene.writes() == [("firewall.ssh_port_put", 2222), ("host.sshd_port_put", 2222),
                              ("firewall.ssh_port_put", 22)], "таблица не возвращена на прежний порт"
    assert scene.table == 22


@pytest.mark.parametrize(("why", "how"), [("sshd_read", "read"), ("sshd_listen", "listen"), ("sshd_write", "write"),
                                          ("sshd_effective", "effective"), ("sshd_restart", "restart"),
                                          ("sshd_silent", "silent"), ("sshd_slow", "slow"),
                                          ("sshd_program", "program")])
def test_every_refusal_of_the_job_is_named_without_the_prefix(tmp_path, why, how):
    scene = Scene()
    scene.job_end = ("refused", why)
    st, _ = sshaccess_stand(tmp_path, scene)
    with pytest.raises(ApiError) as e:
        st.api.port_change(2222)
    assert (_why(e), e.value.data.get("how")) == (("failed", "sshd"), how)


def test_a_job_out_of_time_returns_the_table_too(tmp_path):
    """Срока отката нет намеренно, но задание, не уложившееся в свой потолок, — тоже «sshd не принял»."""
    scene = Scene()
    scene.job_end = ("timeout", None)
    st, _ = sshaccess_stand(tmp_path, scene)
    with pytest.raises(ApiError):
        st.api.port_change(2222)
    assert scene.writes()[-1] == ("firewall.ssh_port_put", 22), "таблица осталась на новом порту"


def test_the_same_port_is_refused_before_the_busy_check_and_writes_nothing(tmp_path):
    st, scene = sshaccess_stand(tmp_path, Scene(table=22, listening=(22,)))
    with pytest.raises(ApiError) as e:
        st.api.port_change(22)
    assert _why(e) == ("failed", "same") and e.value.data.get("port") == 22
    assert "host.port_busy" not in scene.ops(), "свой порт сочтён занятым раньше, чем «тот же»"
    assert scene.writes() == []


def test_a_busy_port_is_refused_with_its_process_and_writes_nothing(tmp_path):
    scene = Scene()
    scene.busy = {8080: "nginx"}
    st, _ = sshaccess_stand(tmp_path, scene)
    with pytest.raises(ApiError) as e:
        st.api.port_change(8080)
    assert _why(e) == ("failed", "busy") and (e.value.data.get("port"), e.value.data.get("by")) == (8080, "nginx")
    assert scene.writes() == []


def test_an_unknown_busy_answer_changes_nothing(tmp_path):
    scene = Scene()
    scene.busy_unknown = True
    st, _ = sshaccess_stand(tmp_path, scene)
    e = refused(st.api.port_change, 2222)
    assert (e.name, e.data.get("via")) == ("unavailable", "core"), "«не узнать, занят ли» стало «свободен»"
    assert scene.writes() == []


@pytest.mark.parametrize("kind", ["omv", "generator"])
def test_a_foreign_owner_is_refused_with_its_kind_and_the_first_listening_port(tmp_path, kind):
    st, scene = sshaccess_stand(tmp_path, Scene(owner=kind, listening=(2200, 2201)))
    with pytest.raises(ApiError) as e:
        st.api.port_change(2222)
    assert _why(e) == ("failed", "foreign_owner")
    assert (e.value.data.get("kind"), e.value.data.get("listening")) == (kind, 2200)
    assert scene.writes() == []


def test_a_foreign_owner_with_unknown_ports_names_no_listening_port(tmp_path):
    st, scene = sshaccess_stand(tmp_path, Scene(owner="omv", listening=None))
    with pytest.raises(ApiError) as e:
        st.api.port_change(2222)
    assert _why(e) == ("failed", "foreign_owner")
    assert e.value.data.get("listening") is None, "незнание порта показано догадкой"
    assert scene.writes() == []


def test_an_unknown_owner_changes_nothing(tmp_path):
    st, scene = sshaccess_stand(tmp_path, Scene(owner=None))
    e = refused(st.api.port_change, 2222)
    assert (e.name, e.data.get("via"), e.data.get("op")) == ("unavailable", "core", "host.sshd_owner")
    assert scene.writes() == [], "владельца не узнали, а порт всё же меняли"


def test_a_changed_port_is_a_settled_port_for_the_next_read(tmp_path):
    st, scene = sshaccess_stand(tmp_path, Scene(table=22, listening=(22,)))
    st.api.port_change(2222)
    got = st.api.port()
    assert (got.table, got.sshd, got.listening, got.drift) == (2222, "listening", [2222], False)


def test_a_return_of_the_table_port_that_did_not_stand_keeps_the_refusal_of_sshd(tmp_path):
    """sshd порт не принял, а возврат таблицы отказал: ответ — по-прежнему отказ sshd; порт таблицы назад
    (`firewall.ssh_port_put` возвращает настройку всегда — тест `firewall`), таблицу доведёт сверка."""
    scene = Scene(table=22, listening=(22,))
    scene.job_end = ("refused", "sshd_check")
    scene.put_refused, scene.put_kept = {22}, True
    st, _ = sshaccess_stand(tmp_path, scene)
    with pytest.raises(ApiError) as e:
        st.api.port_change(2222)
    assert (_why(e), e.value.data.get("how")) == (("failed", "sshd"), "check")
    assert scene.writes()[-1] == ("firewall.ssh_port_put", 22) and scene.table == 22


def _wait_lost(scene: Scene, moved: bool):
    """Ответ о задании смены порта не дошёл (служба хоста перезапущена посреди): sshd перейти успел или нет."""
    def lost(id: str, seconds: int):
        if moved:
            scene.listening = (scene.journal_port(),)
        raise scene.refusal("job.wait", "timeout")
    scene.host.reset("job.wait").answer_with("job.wait", scene._logged("job.wait", lost))


def test_a_lost_answer_with_sshd_already_on_the_new_port_keeps_the_table_there(tmp_path):
    """Исход задания не известен, а sshd слушает новый порт — возврат таблицы закрыл бы вход снаружи: таблица
    остаётся, смена состоялась."""
    scene = Scene(table=22, listening=(22,))
    st, _ = sshaccess_stand(tmp_path, scene)
    _wait_lost(scene, moved=True)
    assert st.api.port_change(2222) == 22
    assert scene.writes() == [("firewall.ssh_port_put", 2222), ("host.sshd_port_put", 2222)]
    assert scene.table == 2222


@pytest.mark.parametrize("listening", [(22,), None], ids=["old", "unknown"])
def test_a_lost_answer_with_sshd_not_on_the_new_port_returns_the_table(tmp_path, listening):
    """sshd на прежнем порту либо узнать не удалось (служба хоста лежит — скорее всего ничего не менялось):
    таблица к прежнему порту, отказ — как есть."""
    scene = Scene(table=22, listening=(22,))
    st, _ = sshaccess_stand(tmp_path, scene)
    _wait_lost(scene, moved=False)
    if listening is None:
        scene.host.reset("host.sshd_listening").answer_with(
            "host.sshd_listening", scene._logged("host.sshd_listening", _refuse_after(scene, 0)))
    e = refused(st.api.port_change, 2222)
    assert e.name == "unavailable"
    assert scene.writes()[-1] == ("firewall.ssh_port_put", 22) and scene.table == 22


def _refuse_after(scene: Scene, calls: int):
    seen = [0]

    def run():
        seen[0] += 1
        if seen[0] > calls:
            raise scene.refusal("host.sshd_listening", "timeout")
        return tuple(scene.listening or ())
    return run
