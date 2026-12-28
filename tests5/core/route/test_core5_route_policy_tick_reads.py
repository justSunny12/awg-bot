"""Чтения такта у политики маршрутизации: маршруты всех таблиц образа — одним чтением. Оно только подтверждает «маршрут
стоит»; таблица, о которой оно этого не сказало, читается сама — прямо перед постановкой.

Цена ошибки: отказ или неполный ответ, принятый за «маршрута нет», — такт раз в минуту переставляет стоящие маршруты;
принятый за «всё на месте» — маршрут слота, снятый вместе с линком, не возвращается, и адреса в туннеле без пути.
"""
from __future__ import annotations

import json

import pytest

from tests5.core.route import _make
from tests5.core.route._make import MARK, T

ALL = ["-j", "-4", "route", "show", "table", "all", "default"]
TABLES = (T, T + 1, T + 2)


def one(table):
    return ["-j", "route", "show", "table", str(table)]


@pytest.fixture()
def ip(core_system, core_as):
    _nft, world = _make.host(core_system)
    agent = core_as("agent")
    agent.call("route.rule_put", table=T, mark=MARK)
    agent.call("route.active_put", table=T, link="awggw1")
    agent.call("route.slot_put", table=T, slot=1, link="awggw1", via=None)
    agent.call("route.slot_put", table=T, slot=2, link="awggw2", via="10.255.2.2")
    return world


@pytest.fixture()
def routes(core_system, core_tick):
    """Такт — и какие команды `ip route` он запустил, по порядку."""
    def tick():
        before = len(core_system.calls("ip"))
        core_tick()
        return [list(c.args) for c in core_system.calls("ip")[before:] if "route" in c.args]
    return tick


def _held(ip):
    return {t: ip.table_routes(t) for t in TABLES}


def _take(ip, *tables):
    """Маршруты таблиц ушли вместе с линком: для ядра таблиц больше нет."""
    from tests5.core.route import _ip
    with _ip._locked(ip.state) as w:
        for table in tables:
            w["routes"].pop(str(table))


def test_at_rest_one_read_is_enough_for_every_table(ip, routes):
    assert routes() == [ALL]


def test_a_refused_common_read_falls_back_to_each_table_and_replaces_nothing(ip, routes):
    ip.fail("table all")
    assert routes() == [ALL, *map(one, TABLES)]


def test_a_refused_common_read_does_not_hide_a_lost_route(ip, routes):
    want = _held(ip)
    ip.fail("table all")
    _take(ip, T + 2)
    routes()
    assert _held(ip) == want


def test_a_kernel_that_refuses_every_route_read_replaces_nothing(ip, routes):
    ip.fail("route show", code=1, err="Cannot open netlink socket: Operation not permitted\n")
    assert routes() == [ALL, *map(one, TABLES)], "«не прочитать» принято за «маршрута нет»"


@pytest.mark.parametrize("gone", [(T,), (T + 1, T + 2), TABLES])
def test_tables_the_kernel_does_not_have_get_their_routes_back(ip, routes, gone):
    want = _held(ip)
    _take(ip, *gone)
    ran = routes()
    assert _held(ip) == want
    assert [c for c in ran if "show" in c] == [ALL, *map(one, gone)], "прочитаны не только неподтверждённые таблицы"


@pytest.mark.parametrize("edit", [{"dev": "awggw2"}, {"gateway": "10.255.1.9"}])
def test_a_route_edited_by_hand_is_put_back(ip, routes, edit):
    from tests5.core.route import _ip
    want = _held(ip)
    with _ip._locked(ip.state) as w:
        w["routes"][str(T + 1)][0].update(edit)
    routes()
    assert _held(ip) == want


def test_a_foreign_default_above_ours_is_not_confirmed_by_ours(ip, routes):
    """Маршрутов по умолчанию в таблице два, и трафик берёт первый: свой, стоящий ниже, его не подтверждает."""
    from tests5.core.route import _ip
    want = _held(ip)
    with _ip._locked(ip.state) as w:
        w["routes"][str(T + 1)].insert(0, {"dst": "default", "dev": "awglink", "flags": []})
    routes()
    assert _held(ip) == want


def test_a_default_route_of_the_main_table_confirms_nothing(ip, routes):
    """Основная таблица в общем ответе — без имени: её маршрут в тот же линк за таблицу слота не считается."""
    want = _held(ip)
    ip.route("default", "awggw1")
    _take(ip, T + 1)
    routes()
    assert _held(ip) == want


@pytest.mark.parametrize("out", [
    "[]", "[", '{"dst": "default"}', '["default"]',
    json.dumps([{"dst": "default", "dev": "awggw1", "table": "transit", "flags": []}]),
], ids=["пусто", "обрыв", "не список", "не маршрут", "таблица под именем"])
def test_an_answer_that_names_no_table_of_the_image_is_checked_one_by_one(core_system, ip, routes, out):
    core_system.program("ip", out=out, args=ALL)
    assert routes() == [ALL, *map(one, TABLES)], "неполный ответ принят за расхождение или за подтверждение"


def test_a_route_put_back_by_someone_between_the_reads_is_not_replaced(core_system, ip, routes):
    """Общее чтение застало чужой маршрут, а к чтению таблицы он уже принятый: ставить нечего."""
    core_system.program("ip", args=ALL, out=json.dumps(
        [{"dst": "default", "dev": "awggw9", "table": str(t), "flags": []} for t in TABLES]))
    assert routes() == [ALL, *map(one, TABLES)]


def test_a_single_table_is_read_as_before(core_system, core_as, core_tick):
    _nft, _ip = _make.host(core_system)
    core_as("agent").call("route.active_put", table=T, link="awggw1")
    before = len(core_system.calls("ip"))
    core_tick()
    assert [list(c.args) for c in core_system.calls("ip")[before:]] == [["-j", "rule", "show"], one(T)]


def test_an_edit_reads_each_table_itself(core_system, core_as, ip):
    before = len(core_system.calls("ip"))
    core_as("agent").call("route.slot_put", table=T, slot=2, link="awggw2", via="10.255.2.2")
    ran = [list(c.args) for c in core_system.calls("ip")[before:] if "route" in c.args]
    assert ran == [one(t) for t in TABLES], "правка приняла решение по общему чтению такта"
