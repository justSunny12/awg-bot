"""Шаг такта монитора `follow`: таблица обвязки следует за портом sshd, событие раз на значение, три положения sshd.

Цена ошибки: OMV перевёл sshd на другой порт, а таблица обвязки осталась на старом — администратор теряет SSH на
шлюз; об одном и том же переводе приходит уведомление каждые три минуты; служба хоста не ответила — и шлюз
переписывает `firewall.env` и перевыставляет обвязку по догадке, а панель говорит «sshd не запущен».
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.host.model import Reasserted
from awgbot.agent.gw.sshaccess.model import Followed

from ._make import Scene, check, gw_ssh_stand, ssh, table

EVT = "evt_gateway_ssh_port_followed"


def test_sshd_moved_by_omv_is_written_then_reasserted_at_once_and_told_once(tmp_path):
    scene = Scene(file={"ssh_port": 22}, listening=(2222,), owner="omv")
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    followed, checks = st.api.follow(scene.probe(table(ports=(22,))))
    assert followed == Followed(before=22, after=2222, ok=True, owner="omv")
    assert scene.file.get("ssh_port") == 2222, "порт sshd не записан в firewall.env"
    assert scene.port_writes()[:2] == [("file", 2222), ("reassert", "ssh_port")], \
        "обвязку перевыставили раньше, чем записали новый порт (или не перевыставили сразу)"
    assert st.events.kinds() == [(EVT, "followed")]
    assert dict(st.events.of(EVT)[0].fields) == {"before": 22, "after": 2222, "owner": "omv"}
    assert all(c.group == "ssh" for c in checks), "follow отдал проверки не своей группы"

    again, _ = st.api.follow(scene.probe(table(ports=(2222,))))
    assert again is None, "повторный такт на том же порту снова «последовал»"
    assert scene.reasserted() == ["ssh_port"], "обвязку перевыставили второй раз без повода"
    assert len(st.events.of(EVT)) == 1, "о том же порте сказано второй раз"


def test_a_new_value_is_told_again(tmp_path):
    scene = Scene(file={"ssh_port": 22}, listening=(2222,), owner="omv")
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    st.api.follow(scene.probe(table(ports=(22,))))
    scene.listening = (2200,)
    followed, _ = st.api.follow(scene.probe(table(ports=(2222,))))
    assert followed is not None and (followed.before, followed.after) == (2222, 2200)
    assert [dict(e.fields)["after"] for e in st.events.of(EVT)] == [2222, 2200], "новое значение промолчали"


def test_the_once_name_is_declared_by_the_module(tmp_path):
    st, _, _ = gw_ssh_stand(tmp_path)
    assert "gw.sshaccess.port_told" in st.built.once, "логическое имя «уже сказано» каталога не объявлено"


@pytest.mark.parametrize(("seen", "code"), [("", "none"), ("omv", "omv"), ("generator", "generator")])
def test_the_owner_of_the_config_is_named_by_code(tmp_path, seen, code):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}, listening=(2222,), owner=seen))
    followed, _ = st.api.follow(scene.probe(table(ports=(22,))))
    assert followed is not None and followed.owner == code
    assert dict(st.events.of(EVT)[0].fields).get("owner") == code, "владелец конфига не назван кодом"


def test_an_unknown_owner_is_not_told_as_nobody(tmp_path):
    """Владельца не узнали — это не «никто»: уведомление не называет «правит агент», когда OMV мог вернуть порт."""
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}, listening=(2222,), owner=None))
    followed, _ = st.api.follow(scene.probe(table(ports=(22,))))
    assert dict(st.events.of(EVT)[0].fields).get("owner") is None, "неизвестный владелец сказан как «никто»"
    assert followed is not None and followed.owner is None, "в ответе шага неизвестный владелец стал «никто»"


def test_several_ports_keep_the_one_in_the_file(tmp_path):
    """Порядок, в котором программа называет порты, не договор: держим записанный — без перестановок и уведомлений."""
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 2222}, listening=(22, 2222)))
    followed, checks = st.api.follow(scene.probe(table(ports=(2222,))))
    assert followed is None and scene.local_puts() == [] and scene.reasserted() == []
    assert st.events.kinds() == []
    assert check(checks, "ssh_port").ok is True


def test_several_ports_without_the_one_in_the_file_take_the_smaller(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 2100}, listening=(2300, 2222)))
    followed, _ = st.api.follow(scene.probe(table(ports=(2100,))))
    assert followed is not None and followed.after == 2222, "из нескольких портов взят не меньший"
    assert scene.file.get("ssh_port") == 2222


def test_a_port_that_could_not_be_read_writes_and_reasserts_nothing(tmp_path):
    """Г-15: «не удалось узнать» — своё положение: ни записи, ни перевыставления, ни события; проверка —
    «нечем проверить» с пояснением `unread`, а не «sshd не запущен»."""
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}, listening=None))
    followed, checks = st.api.follow(scene.probe(table(ports=(22,))))
    assert followed is None
    assert scene.local_puts() == [], "firewall.env переписан по догадке"
    assert scene.reasserted() == [], "обвязка перевыставлена по догадке"
    assert st.events.kinds() == []
    c = check(checks, "ssh_port")
    assert (c.ok, c.off, c.group) == (None, False, "ssh"), "«не узнать» стало «не запущен» или «работает»"
    assert c.note is not None and c.note.code == "unread"
    assert scene.file == {"ssh_port": 22}
    assert scene.ops("fw.gw_set_put") == [], "наборы переписаны при неузнанном порте sshd"


def test_a_stopped_sshd_is_switched_off_and_writes_nothing(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}, listening=()))
    followed, checks = st.api.follow(scene.probe(table(ports=(22,))))
    assert followed is None and scene.local_puts() == [] and scene.reasserted() == []
    c = check(checks, "ssh_port")
    assert c.off is True and c.note is not None and c.note.code == "sshd_down"
    assert st.events.kinds() == []


def test_unknown_after_known_keeps_the_written_port(tmp_path):
    """Служба хоста ответила, затем замолчала: «не узнать» не сбрасывает записанное и не будит второго события."""
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}, listening=(2222,)))
    st.api.follow(scene.probe(table(ports=(22,))))
    scene.listening = None
    puts = len(scene.local_puts())
    st.api.follow(scene.probe(table(ports=(2222,))))
    assert len(scene.local_puts()) == puts and scene.file.get("ssh_port") == 2222
    assert len(st.events.of(EVT)) == 1


def test_a_failed_reassert_is_told_as_such_and_once(tmp_path):
    scene = Scene(file={"ssh_port": 22}, listening=(2222,))
    scene.reasserts = [Reasserted(state="failed", why="nft", detail="DUMMY")]
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    followed, _ = st.api.follow(scene.probe(table(ports=(22,))))
    assert followed is not None and followed.ok is False and followed.after == 2222
    assert st.events.kinds() == [(EVT, "reassert_failed")]
    st.api.follow(scene.probe(table(ports=(22,))))
    assert len(st.events.of(EVT)) == 1, "срыв перевыставления на том же порту сказан второй раз"


def test_a_fresh_machine_on_the_table_port_is_quiet(tmp_path):
    """Файл пуст, sshd и таблица на 22 — менять нечего: ни перевыставления, ни уведомления."""
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={}, listening=(22,)))
    followed, checks = st.api.follow(scene.probe(table(ports=(22,))))
    assert scene.reasserted() == [] and st.events.kinds() == []
    assert followed is None
    assert all(p.ssh_port in (None, 22) for p in scene.local_puts()), "записан порт, которого sshd не слушает"


def test_the_port_check_is_green_only_when_the_table_holds_the_sshd_port(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 2222}, listening=(2222,)))
    _, checks = st.api.follow(scene.probe(table(ports=(2222,))))
    assert check(checks, "ssh_port").ok is True
    _, checks = st.api.follow(scene.probe(table(ports=(22,))))
    assert check(checks, "ssh_port").ok is not True, "таблица не на порту sshd, а проверка зелёная"


def test_a_filter_without_its_chain_is_not_green(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22, "ssh_filter": True, "ssh_allow": ("192.0.2.10",)}))
    _, checks = st.api.follow(scene.probe(table(ports=(22,), ssh_filter=False, chains=("input", "tunnel_in"))))
    c = check(checks, "ssh_filter")
    assert c.ok is not True and c.group == "ssh", "фильтр включён, цепочки ssh_in нет — а проверка зелёная"


def test_a_retry_that_did_not_take_leaves_the_port_check_red(tmp_path):
    """Повтор перевыставления не прошёл — таблица прежняя, снимок такта судит как обычно: «не на порту sshd»."""
    scene = Scene(file={"ssh_port": 2222}, listening=(2222,))
    scene.reasserts = [Reasserted(state="failed", why="nft", detail="DUMMY")]
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    _, checks = st.api.follow(scene.probe(table(ports=(22,))))
    assert scene.reasserted() == ["ssh_port"]
    c = check(checks, "ssh_port")
    assert c.ok is False and c.note is not None and (c.note.code, c.note.number) == ("not_on_port", 2222)


def test_a_retry_is_not_repeated_before_its_time(tmp_path):
    scene = Scene(file={"ssh_port": 2222}, listening=(2222,))
    scene.reasserts = [Reasserted(state="failed", why="nft", detail="DUMMY")]
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    st.api.follow(scene.probe(table(ports=(22,))))
    st.clock.shift(minutes=9)
    st.api.follow(scene.probe(table(ports=(22,))))
    assert scene.reasserted() == ["ssh_port"], "перевыставление повторено раньше срока"
    st.clock.shift(minutes=1)
    st.api.follow(scene.probe(table(ports=(22,))))
    assert scene.reasserted() == ["ssh_port", "ssh_port"], "повтор не пришёл в свой срок"


def test_a_done_reassert_is_not_judged_by_the_older_snapshot(tmp_path):
    """Шаг перевыставил обвязку, скрипт доработал — снимок такта старше таблицы: «перевыставится сама», а не
    «не на порту» по таблице до перевыставления."""
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}, listening=(2222,), owner="omv"))
    _, checks = st.api.follow(scene.probe(table(ports=(22,))))
    c = check(checks, "ssh_port")
    assert (c.ok, c.heal) == (None, True)


@pytest.mark.parametrize("held", [2222, 22], ids=["table-ahead", "table-behind"])
def test_while_a_change_runs_follow_writes_no_port_and_the_check_heals(tmp_path, held):
    """Смена принята, задание идёт: файл на новом порту, sshd ещё на прежнем — шаг монитора за sshd не следует
    (вернул бы таблицу посреди смены), проверка порта — «перевыставится сама», наборы — как обычно."""
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}, listening=(22,)))
    ssh(st).port_change(2222)
    st.clock.shift(minutes=11)                   # и срок повтора перевыставления прошёл
    scene.journal.clear()
    followed, checks = st.api.follow(scene.probe(table(ports=(held,))))
    assert followed is None
    assert scene.local_puts() == [] and scene.reasserted() == [], "шаг монитора тронул порт посреди смены"
    assert scene.file.get("ssh_port") == 2222
    c = check(checks, "ssh_port")
    assert (c.ok, c.heal) == (None, True)
    assert scene.ops("fw.gw_set_put"), "наборы с динамикой не сверены"
    assert st.events.kinds() == []
