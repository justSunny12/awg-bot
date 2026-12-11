"""Вердикты проверок обвязки в живом обходе (`probe`): таблица, цепочки, изоляция, маскарад в аплинк, пути к
Telegram и GitHub, подсети соседей — каждая со своим кодом, красным вердиктом и пояснением.

Цена ошибки: таблицу обвязки снёс посторонний (служба nftables с `flush ruleset`) или пропали диапазоны Telegram — а
обход говорит «всё стоит»: тревога «обвязка неисправна» не приходит, Telegram на шлюзе недоступен, транзит пользователей
идёт без изоляции, и никто об этом не знает.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.gw.mon import rule
from awgbot.core.fw.model import GwSet, GwTable
from awgbot.core.unit.model import UnitState

from ._make import CLIENT, GH_NETS, PEER_LAN, TG_NETS, UPLINK_IF, Scene, host_stand

# цепочки таблицы `awg_gw_guard`, которые ставит скрипт обвязки (сцена «всё стоит» несёт ровно их)
CHAINS = ("input", "forward", "postrouting", "tunnel_in", "output")


def _one(probe, code):
    found = [c for c in probe.checks if c.code == code]
    assert len(found) == 1, f"проверка {code}: {len(found)} раз среди {[c.code for c in probe.checks]}"
    return found[0]


def _set(scene: Scene, name: str, elems: tuple[str, ...]) -> None:
    """Набор `name` таблицы обвязки — с элементами `elems`, остальные как стояли."""
    scene.table = replace(scene.table, sets=tuple(GwSet(name=s.name, elems=elems) if s.name == name else s
                                                  for s in scene.table.sets))


def test_with_everything_in_place_the_table_checks_are_green(tmp_path):
    """Опора для красных случаев ниже: на сцене «всё стоит» каждая проверка таблицы зелёная — иначе красный вердикт
    ниже ничего бы не доказывал."""
    st, _ = host_stand(tmp_path)
    p = st.api.probe()
    for code in ("chains", "masq_isolation", "uplink_masq", "tg_route", "gh_route", "peer_nets"):
        c = _one(p, code)
        assert c.ok is True and c.group == "", f"{code}: {c}"
    assert p.stale.tg_missing == (), "все диапазоны Telegram на месте — а такт собирается их лечить"


def test_a_vanished_guard_table_is_a_red_guard_check(tmp_path):
    scene = Scene()
    scene.table = GwTable(present=False, sets=(), chains=(), masq_ifaces=(), router_masq=(), ssh_ports=())
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe()
    assert p.table is None, "таблицы нет — а обход отдаёт её дальше"
    g = _one(p, "guard")
    assert (g.ok, g.group) == (False, ""), f"таблица обвязки пропала — а проверка {g}"
    assert g.note is not None and g.note.code == "absent", g.note
    tg = _one(p, "tg_route")
    assert tg.ok is False, "таблицы нет — а путь к Telegram назван целым"


@pytest.mark.parametrize("lost", CHAINS)
def test_a_missing_chain_is_red_and_named(tmp_path, lost):
    scene = Scene()
    scene.table = replace(scene.table, chains=tuple(c for c in scene.table.chains if c != lost))
    st, _ = host_stand(tmp_path, scene)
    c = _one(st.api.probe(), "chains")
    assert c.ok is False, f"цепочки {lost} нет — а проверка цепочек {c.ok}"
    assert c.note is not None and c.note.code == "missing" and lost in c.note.names, c.note


def test_the_user_subnet_missing_from_the_tunnel_set_breaks_isolation(tmp_path):
    scene = Scene()
    _set(scene, "tunnel_nets4", tuple(n for n in next(s.elems for s in scene.table.sets if s.name == "tunnel_nets4")
                                      if n != CLIENT))
    st, _ = host_stand(tmp_path, scene)
    c = _one(st.api.probe(), "masq_isolation")
    assert c.ok is False, "подсети пользователей нет среди туннельных — а изоляция названа целой"
    assert c.note is not None and c.note.code == "subnet_missing" and c.note.names == (CLIENT,), c.note


def test_no_masquerade_into_the_uplink_is_red_and_names_the_uplink(tmp_path):
    scene = Scene()
    scene.table = replace(scene.table, masq_ifaces=tuple(i for i in scene.table.masq_ifaces if i != UPLINK_IF))
    st, _ = host_stand(tmp_path, scene)
    c = _one(st.api.probe(), "uplink_masq")
    assert c.ok is False, "маскарада в аплинк нет — а проверка зелёная"
    assert c.note is not None and c.note.code == "missing" and c.note.names == (UPLINK_IF,), c.note


def test_missing_telegram_ranges_are_red_counted_and_left_to_the_tick_to_heal(tmp_path):
    """Диапазоны Telegram такт лечит сам перевыставлением (`heal`) — проверка жёлтая, а недостающее названо такту."""
    scene = Scene()
    lost = TG_NETS[:2]
    _set(scene, "tg_nets4", TG_NETS[2:])
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe()
    c = _one(p, "tg_route")
    assert (c.ok, c.heal) == (False, True), f"двух диапазонов Telegram нет — а проверка {c}"
    assert c.note is not None and c.note.code == "missing" and c.note.number == len(lost), c.note
    assert tuple(str(n) for n in p.stale.tg_missing) == lost, "такту не названы пропавшие диапазоны"


def test_a_missing_github_range_is_red_and_not_healed_by_the_tick(tmp_path):
    scene = Scene()
    _set(scene, "gh_nets4", GH_NETS[1:])
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe()
    c = _one(p, "gh_route")
    assert (c.ok, c.heal) == (False, False), f"диапазона GitHub нет — а проверка {c}"
    assert c.note is not None and c.note.code == "missing" and c.note.number == 1, c.note
    assert p.stale.tg_missing == (), "диапазон GitHub попал в лечение диапазонов Telegram"


def test_a_peer_subnet_missing_from_the_table_is_red_and_named(tmp_path):
    scene = Scene()
    _set(scene, "peer_nets4", ())
    st, _ = host_stand(tmp_path, scene)
    c = _one(st.api.probe(), "peer_nets")
    assert c.ok is False, "подсети другого шлюза нет в таблице — а проверка зелёная"
    assert c.note is not None and c.note.code == "missing" and c.note.names == (PEER_LAN,), c.note


def test_an_unread_guard_table_is_healed_as_a_lost_one_and_not_counted_for_telegram(tmp_path):
    """Служба хоста не отдала таблицу — путь к Telegram судится как пропавший целиком: проверка жёлтая (такт лечит
    сам, человеку жать «🚑 Восстановить» незачем), такту названы все диапазоны, и он перевыставляет обвязку. Фильтр
    шлюза и маршрут к GitHub при этом остаются проблемами: их такт не лечит."""
    scene = Scene()
    scene.fail("fw.gw_table", times=5)
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe()
    tg = _one(p, "tg_route")
    assert (tg.ok, tg.heal) == (False, True), f"таблица не прочиталась — а путь к Telegram {tg}"
    assert not rule.problem(tg), "путь к Telegram, который такт лечит сам, попал в счёт проблем"
    assert tg.note is not None and tg.note.code == "missing" and tg.note.number == len(TG_NETS), tg.note
    assert tuple(str(n) for n in p.stale.tg_missing) == TG_NETS, "такту названы не все диапазоны Telegram"
    for code in ("guard", "gh_route"):
        assert rule.problem(_one(p, code)), f"{code} при непрочитанной таблице выпал из счёта проблем"
    assert "tg_ranges" in st.api.heal(p.stale).reasserted, "непрочитанная таблица не перевыставлена"
    assert scene.ops().count("link.gw_reassert") == 1


@pytest.mark.parametrize("state", [UnitState("failed", "enabled", "exit-code"),
                                   UnitState("active", "enabled", "timeout"),
                                   UnitState("activating", "enabled", "exit-code"),
                                   UnitState("activating", "enabled", "timeout")])
def test_a_standing_table_after_a_failed_plumbing_run_is_a_red_guard_naming_the_unit(tmp_path, state):
    """При старте системы таблицу до сети грузит файл прошлого прогона: она стоит и тогда, когда скрипт обвязки
    упал, — диагноз «прогон не удался» прежний, без «таблицы нет». Юнит обвязки после отказа перезапускается сам:
    упавший прогон ждёт паузу `activating` без задания с итогом отказа — это не «запускается», а тот же отказ."""
    scene = Scene()
    scene.host.reset("unit.state").answer_with("unit.state", lambda name: state)
    st, _ = host_stand(tmp_path, scene)
    g = _one(st.api.probe(), "guard")
    assert g.ok is False and g.note is not None and g.note.code == "failed", g
    assert tuple(str(n) for n in g.note.names) == ("awg-link-gw.service",), g.note
    assert rule.problem(g)


@pytest.mark.parametrize("state", [UnitState("active", "enabled", "success"),
                                   UnitState("activating", "enabled", "success"),
                                   UnitState("activating", "enabled", "exit-code", job=True),
                                   UnitState("failed", "enabled", "exit-code", job=True),
                                   UnitState("deactivating", "enabled", "exit-code")])
def test_a_standing_table_with_the_plumbing_done_or_starting_has_no_guard_line(tmp_path, state):
    scene = Scene()
    scene.host.reset("unit.state").answer_with("unit.state", lambda name: state)
    st, _ = host_stand(tmp_path, scene)
    assert not [c for c in st.api.probe().checks if c.code == "guard"]
