"""Таблицы обвязки в памяти такта нет (такта ещё не было: первый такт после загрузки ждёт обвязку; либо последний
такт её не прочитал) — модуль читает одну таблицу живьём (`gw.host.table()`, без обхода) и запоминает её до
следующего такта, в том числе «таблицы нет». Не прочиталась и живьём — отказ общей формы службы хоста `fw.gw_table`,
в память не идёт, файл не тронут. Экран (`always()`) до первого такта отказывает раньше — по подсетям локальной сети.

Цена ошибки: включение фильтра SSH в первые минуты после загрузки отвечает «служба хоста недоступна», хотя служба
хоста на месте и цепочка стоит; при снятой обвязке каждый показ панели шлюза — новое чтение хоста; «не прочиталась»,
принятое за «нет», — «обвязка старого образца» вместо «не узнать».
"""
from __future__ import annotations

from tests5.kit import refused

from ._make import NEW_CHAINS, OLD_CHAINS, Scene, fw, gw_ssh_stand, table, walk


def _reads(scene: Scene) -> int:
    return len(scene.gw_host.calls_of("table"))


def test_before_the_first_walk_the_filter_goes_on_by_a_live_table(tmp_path):
    scene = Scene(file={"ssh_port": 22, "ssh_filter": False}, lan4=None)
    scene.live_table = table(chains=NEW_CHAINS)
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    fw(st).enable()
    assert scene.file.get("ssh_filter") is True and "ssh_filter" in scene.reasserted()
    assert _reads(scene) == 1 and not scene.gw_host.calls_of("probe"), "живьём — не одно узкое чтение"


def test_a_live_table_without_the_filter_chain_is_old_plumbing(tmp_path):
    scene = Scene(file={"ssh_port": 22, "ssh_filter": False})
    scene.live_table = table(chains=OLD_CHAINS)
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    e = refused(fw(st).enable)
    assert (e.name, e.data.get("why")) == ("failed", "old_plumbing"), e.data
    assert scene.file.get("ssh_filter") is False


def test_an_absent_table_is_remembered_until_the_next_walk(tmp_path):
    """Обвязка снята: «таблицы нет» — знание; следующие показы к хосту не идут."""
    scene = Scene(file={"ssh_port": 22})
    scene.live_table = table(present=False, chains=())
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    assert st.api.always().plumbing == "none"
    assert st.api.always().plumbing == "none"
    assert _reads(scene) == 1, "таблицы нет — а читается на каждом показе"


def test_the_live_table_is_remembered_until_the_next_walk(tmp_path):
    scene = Scene(file={"ssh_port": 22})
    scene.live_table = table(chains=NEW_CHAINS)
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    assert st.api.always().plumbing == "new"
    assert st.api.always().plumbing == "new"
    assert _reads(scene) == 1, "живое чтение при таблице в памяти"


def test_an_unread_table_is_not_absent_and_is_not_remembered(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22, "ssh_filter": False}))
    for _ in range(2):
        e = refused(fw(st).enable)
        assert (e.name, e.data.get("op")) == ("unavailable", "fw.gw_table"), e.data
    assert _reads(scene) == 2 and scene.file.get("ssh_filter") is False and scene.reasserted() == []


def test_the_screen_reaches_the_live_read_after_a_walk_that_missed_the_table(tmp_path):
    """Такт узнал подсети локальной сети, а таблицу не прочитал — экран читает её живьём."""
    scene = Scene(file={"ssh_port": 22})
    scene.live_table = table(chains=NEW_CHAINS)
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    walk(st, scene, None)
    assert st.api.always().plumbing == "new" and _reads(scene) == 1


def test_the_screen_before_the_first_walk_is_refused_by_the_lan_without_a_table_read(tmp_path):
    scene = Scene(file={"ssh_port": 22}, lan4=None)
    scene.live_table = table(chains=NEW_CHAINS)
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    e = refused(st.api.always)
    assert (e.name, e.data.get("op")) == ("unavailable", "route.link_routes"), e.data
    assert _reads(scene) == 0


def test_a_walked_table_needs_no_live_read(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}))
    walk(st, scene, OLD_CHAINS)
    assert st.api.always().plumbing == "old" and _reads(scene) == 0
