"""Политика маршрутизации транзита после смены номера таблицы в настройках: любая правка с другим номером переносит
образ целиком — правила и маршруты прежней таблицы и её слотов сняты, те же части стоят на новой, образ на диске — с
новым номером; перекрытие номеров (новая таблица фичи — прежняя таблица слота и наоборот) новое не сносит.

Цена ошибки: номер таблицы сменили и перезапустили — каждая правка политики отказывает, переключение на резервный
шлюз не проходит, новому слоту не ставится его таблица, а такт держит правила прежней таблицы, и так до ручной
уборки файла образа; уборка прежнего после постановки нового на перекрытых номерах — маршрут фичи или слота снят
сразу после того, как встал, и трафик транзита уходит мимо шлюза до следующего такта.
"""
from __future__ import annotations

import pytest

from awgbot.core.route.model import SlotState

from tests5.core.route import _make
from tests5.core.route._ip import _locked
from tests5.core.route._make import MARK, T

NEW = 150                     # номер таблицы фичи после смены в настройках


@pytest.fixture()
def ip(core_system):
    _nft, ip = _make.host(core_system)
    return ip


def _deployed(agent):
    """Транзит на таблице `T`: правило фичи, маршрут в несущий линк, слот 1 в своём линке."""
    agent.call("route.rule_put", table=T, mark=MARK)
    agent.call("route.active_put", table=T, link="awggw1")
    agent.call("route.slot_put", table=T, slot=1, link="awggw2", via=None)


def _rules(ip):
    """Правила по метке: (метка, таблица) по порядку."""
    return sorted((int(m.split("/")[0], 16), int(t)) for m, t in ip.fwmark_tables())


def _routes(ip, *tables):
    """Маршруты по умолчанию названных таблиц: таблица → линк (нет маршрута — таблицы в ответе нет)."""
    return {t: dev for t in tables if (dev := ip.default_dev(t)) is not None}


SLOT_BIT = 1 << 1
CASES = {
    "rule_put": (("route.rule_put", {"mark": MARK}),
                 [(MARK, NEW), (SLOT_BIT, NEW + 1)], {NEW: "awggw1", NEW + 1: "awggw2"}),
    "active_put": (("route.active_put", {"link": "awggw1"}),
                   [(MARK, NEW), (SLOT_BIT, NEW + 1)], {NEW: "awggw1", NEW + 1: "awggw2"}),
    "active_put-none": (("route.active_put", {"link": None}),
                        [(MARK, NEW), (SLOT_BIT, NEW + 1)], {NEW + 1: "awggw2"}),
    "slot_put": (("route.slot_put", {"slot": 1, "link": "awggw2", "via": None}),
                 [(MARK, NEW), (SLOT_BIT, NEW + 1)], {NEW: "awggw1", NEW + 1: "awggw2"}),
    "slot_drop": (("route.slot_drop", {"slot": 1}),
                  [(MARK, NEW)], {NEW: "awggw1"}),
}


@pytest.mark.parametrize("case", list(CASES))
def test_any_edit_with_another_table_moves_the_whole_image_to_it(core_system, core_as, ip, case):
    (op, kw), rules, routes = CASES[case]
    agent = core_as("agent")
    _deployed(agent)
    got = agent.call(op, table=NEW, **kw)
    assert got.missed == (), f"перенос на таблицу {NEW} встал не целиком: {got.missed}"
    assert _rules(ip) == rules, f"правила после переноса не те: {ip.rules()}"
    assert _routes(ip, T, T + 1, NEW, NEW + 1) == routes, "маршруты после переноса не те"
    assert not ip.table_routes(T) and not ip.table_routes(T + 1), "прежние таблицы фичи и слота не очищены"


def test_the_moved_image_lies_on_disk_with_the_new_table(core_system, core_env, core_as, ip):
    """После переноса и перезагрузки хоста старт ставит политику по новому номеру — образ на диске переписан."""
    agent = core_as("agent")
    _deployed(agent)
    agent.call("route.rule_put", table=NEW, mark=MARK)
    with _locked(ip.state) as w:                    # перезагрузка: ни правил, ни маршрутов таблиц
        w["rules"] = []
        w["routes"] = {}
    lazy, again = _make.restarted(core_env)
    try:
        state = again.call("route.policy_state")
    finally:
        lazy.close()
    assert _rules(ip) == [(MARK, NEW), (SLOT_BIT, NEW + 1)], f"старт поставил не новый номер: {ip.rules()}"
    assert _routes(ip, T, T + 1, NEW, NEW + 1) == {NEW: "awggw1", NEW + 1: "awggw2"}
    assert (state.rule, state.route, state.slots) == (True, "awggw1", (SlotState(1, True, "awggw2"),)), state


@pytest.mark.parametrize("new, rules, routes", [
    # новая таблица фичи — прежняя таблица слота 1
    (T + 1, [(MARK, T + 1), (SLOT_BIT, T + 2)], {T + 1: "awggw1", T + 2: "awggw2"}),
    # новая таблица слота 1 — прежняя таблица фичи
    (T - 1, [(MARK, T - 1), (SLOT_BIT, T)], {T - 1: "awggw1", T: "awggw2"}),
], ids=["feature-on-old-slot", "slot-on-old-feature"])
def test_overlapping_tables_keep_what_the_move_set(core_system, core_as, ip, new, rules, routes):
    agent = core_as("agent")
    _deployed(agent)
    got = agent.call("route.rule_put", table=new, mark=MARK)
    assert got.missed == (), got.missed
    assert _rules(ip) == rules, f"уборка прежней таблицы сняла новое правило: {ip.rules()}"
    assert _routes(ip, T - 1, T, T + 1, T + 2) == routes, "уборка прежней таблицы сняла новый маршрут"


def test_the_tick_after_a_move_keeps_the_new_table_and_leaves_the_old_one_empty(core_system, core_as, core_tick, ip):
    agent = core_as("agent")
    _deployed(agent)
    agent.call("route.active_put", table=NEW, link="awggw1")
    core_tick()
    assert _rules(ip) == [(MARK, NEW), (SLOT_BIT, NEW + 1)], ip.rules()
    assert _routes(ip, T, T + 1, NEW, NEW + 1) == {NEW: "awggw1", NEW + 1: "awggw2"}
