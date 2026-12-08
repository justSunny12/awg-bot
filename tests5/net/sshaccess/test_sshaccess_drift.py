"""Такт расхождения порта `sshaccess.drift`: следовать только при владельце конфига, предупреждать раз на значение,
молчать при выключенном фильтре, ничего не писать, пока порт sshd не узнан.

Цена ошибки: таблица следует за sshd, которого «не удалось узнать», — на догадку закрывается настоящий порт;
отметка снимается на незнании, и администратор получает одно и то же предупреждение каждые пять минут; при
выключенном фильтре (вход снаружи открыт всем) приходит тревога «вход закрыт»; OMV переписал порт, а таблица
держит прежний — SSH снаружи закрыт до ручного вмешательства.
"""
from __future__ import annotations

from awgbot.agent.kernel.sched import Period

from ._make import Scene, sshaccess_stand

FOLLOWED, LOCKED = "evt_firewall_ssh_port_followed", "evt_firewall_ssh_port_locked"


def test_the_drift_tick_is_a_monitor_period_woken_by_the_firewall(tmp_path):
    st, _ = sshaccess_stand(tmp_path)
    jobs = {j.name: j for j in st.built.jobs}
    assert set(jobs) == {"sshaccess.drift", "sshaccess.change"}, "такты модуля не те"
    job = jobs["sshaccess.drift"]
    when = job.when() if callable(job.when) else job.when
    assert when == Period("monitor") and set(job.wake) == {"firewall"}


def test_no_drift_says_nothing_and_writes_nothing(tmp_path):
    st, scene = sshaccess_stand(tmp_path, Scene(table=22, listening=(22,)))
    st.tick("sshaccess.drift")
    assert st.events.kinds() == [] and scene.writes() == []


def test_a_drift_without_owner_warns_once_per_value_with_both_ports(tmp_path):
    st, scene = sshaccess_stand(tmp_path, Scene(table=22, listening=(2222,), owner=""))
    st.tick("sshaccess.drift")
    st.tick("sshaccess.drift")
    assert st.events.kinds() == [(LOCKED, "")], "предупреждение не одно на значение"
    assert dict(st.events.of(LOCKED)[0].fields) == {"listening": 2222, "conf": 22}
    assert scene.writes() == [], "без владельца таблица последовала за sshd"


def test_a_new_value_of_the_drift_warns_again(tmp_path):
    st, scene = sshaccess_stand(tmp_path, Scene(table=22, listening=(2222,), owner=""))
    st.tick("sshaccess.drift")
    scene.listening = (2223,)
    st.tick("sshaccess.drift")
    assert [e.fields["listening"] for e in st.events.of(LOCKED)] == [2222, 2223]


def test_with_the_filter_off_there_is_nothing_to_warn_about(tmp_path):
    st, scene = sshaccess_stand(tmp_path, Scene(table=22, listening=(2222,), owner="", filter_on=False))
    st.tick("sshaccess.drift")
    assert st.events.kinds() == [] and scene.writes() == []


def test_a_foreign_owner_is_followed_by_the_table_and_said_once(tmp_path):
    st, scene = sshaccess_stand(tmp_path, Scene(table=22, listening=(2222,), owner="omv"))
    st.tick("sshaccess.drift")
    st.tick("sshaccess.drift")
    assert scene.writes() == [("firewall.ssh_port_put", 2222)], "таблица не последовала за sshd владельца"
    assert st.events.kinds() == [(FOLLOWED, "server")], "о следовании сказано не один раз"
    assert dict(st.events.of(FOLLOWED)[0].fields) == {"before": 22, "after": 2222, "owner": "omv"}
    assert "host.sshd_port_put" not in scene.ops(), "такт полез менять sshd"


def test_a_follow_puts_the_table_as_settled_on_the_port_of_sshd(tmp_path):
    """sshd на этом порту по факту: настройка `firewall` остаётся им и при отказе постановки — слово говорится сразу."""
    scene = Scene(table=22, listening=(2222,), owner="omv")
    scene.put_refused = {2222}
    st, _ = sshaccess_stand(tmp_path, scene)
    st.tick("sshaccess.drift")
    assert scene.settled() == [(2222, True)], "следование за sshd не названо установленным портом"
    assert st.events.kinds() == [(FOLLOWED, "server")] and scene.table == 2222


def test_a_follow_whose_port_moved_while_the_table_did_not_stand_is_said_once(tmp_path):
    """Порт таблицы уже за sshd (таблицу доведёт сверка `firewall`): следующий такт расхождения не увидит — слово
    говорится сейчас, один раз."""
    scene = Scene(table=22, listening=(2222,), owner="omv")
    scene.put_refused, scene.put_kept = {2222}, True
    st, _ = sshaccess_stand(tmp_path, scene)
    st.tick("sshaccess.drift")
    st.tick("sshaccess.drift")
    assert st.events.kinds() == [(FOLLOWED, "server")]
    assert dict(st.events.of(FOLLOWED)[0].fields) == {"before": 22, "after": 2222, "owner": "omv"}


def test_an_unknown_port_writes_nothing_and_keeps_the_mark(tmp_path):
    """Сказали о 2222, затем порт не узнан, затем снова 2222: второго предупреждения нет — отметка не снята."""
    st, scene = sshaccess_stand(tmp_path, Scene(table=22, listening=(2222,), owner=""))
    st.tick("sshaccess.drift")
    scene.listening = None
    st.tick("sshaccess.drift")
    scene.listening = (2222,)
    st.tick("sshaccess.drift")
    assert st.events.kinds() == [(LOCKED, "")], "незнание сняло отметку «уже сказано»"
    assert scene.writes() == []


def test_a_stopped_sshd_writes_nothing_and_keeps_the_mark(tmp_path):
    st, scene = sshaccess_stand(tmp_path, Scene(table=22, listening=(2222,), owner=""))
    st.tick("sshaccess.drift")
    scene.listening = ()
    st.tick("sshaccess.drift")
    scene.listening = (2222,)
    st.tick("sshaccess.drift")
    assert st.events.kinds() == [(LOCKED, "")]
    assert scene.writes() == []


def test_an_unknown_port_with_a_foreign_owner_is_not_followed(tmp_path):
    st, scene = sshaccess_stand(tmp_path, Scene(table=22, listening=None, owner="omv"))
    st.tick("sshaccess.drift")
    assert scene.writes() == [] and st.events.kinds() == [], "таблица переставлена на догадку"


def test_an_unknown_owner_postpones_the_decision_without_a_mark(tmp_path):
    """Владельца не узнать — не решать: ни следования, ни предупреждения; узнали — решили один раз."""
    st, scene = sshaccess_stand(tmp_path, Scene(table=22, listening=(2222,), owner=None))
    st.tick("sshaccess.drift")
    assert scene.writes() == [] and st.events.kinds() == []
    scene.owner = ""
    st.tick("sshaccess.drift")
    assert st.events.kinds() == [(LOCKED, "")]


def test_the_firewall_commit_wakes_the_drift_tick(tmp_path):
    st, _ = sshaccess_stand(tmp_path)
    st.commit_of("firewall")
    assert st.sched.woken() == ("sshaccess.drift",)
