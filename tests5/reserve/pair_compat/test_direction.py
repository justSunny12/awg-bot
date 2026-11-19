"""Матрица направлений (`Compat.direction`, `Compat.release`): каждая причина `DirWhy` с данными, порядок причин
`model.ORDER`, пара разных линий — оба направления `release` с одной `need`.

Цена ошибки: направление «готово», когда резерв младше или на другом поколении AWG, — в аварии пользователи
переезжают туда, где не поднимутся; не та причина из двух — администратор чинит тумблер, а нужен выпуск (или
наоборот); `release` с разной `need` или сторонами у двух серверов — каждый ждёт обновления от другого; сторона по
имени, а не по признаку `me`, — у серверов-тёзок «здесь выключено» про чужой сервер.
"""
from __future__ import annotations

import itertools
from dataclasses import replace
from typing import Any, Callable

import pytest

from awgbot.agent.reserve.pair.compat.model import ORDER, Side
from awgbot.agent.reserve.res.model import Direction
from awgbot.agent.reserve.zone.model import Shortage
from awgbot.proto.release import LINE
from tests5.reserve.pair_compat import _make as M
from tests5.reserve.pair_compat._make import side


@pytest.fixture(scope="module")
def compat() -> Any:
    return M.make().compat


ME, PEER = side(me=True), side(me=False)


def test_two_equal_sides_are_ready_both_ways(compat):
    assert compat.direction(ME, PEER) == Direction(ok=True), "одинаковые стороны — не готово «туда»"
    assert compat.direction(PEER, ME) == Direction(ok=True), "одинаковые стороны — не готово «обратно»"


# ── каждая причина — своим случаем ───────────────────────────────────────────

def test_version_unread_when_the_peer_has_not_named_its_release(compat):
    unread = replace(PEER, version="", line="")
    for src, dst in ((ME, unread), (unread, ME)):
        d = compat.direction(src, dst)
        assert (d.ok, d.why) == (False, "version_unread"), f"выпуск второго сервера не назван: {d}"


@pytest.mark.parametrize("peer_line, need, whose", [("6.0.0", "6.0.0", "me"), ("4.0.0", "5.0.0", "peer")],
                         ids=["peer_newer_line", "peer_older_line"])
def test_release_names_the_elder_line_and_who_needs_it_in_both_directions(compat, peer_line, need, whose):
    """Линии разные: оба направления — `release` с одной и той же `need`; `side = me`, если старшая линия не своя."""
    peer = replace(PEER, version=peer_line, line=peer_line)
    out, inn = compat.direction(ME, peer), compat.direction(peer, ME)
    for d in (out, inn):
        assert (d.ok, d.why, d.need, d.side) == (False, "release", need, whose), f"разные линии: {d}"


@pytest.mark.parametrize("src, dst, whose", [
    (replace(ME, ready=False), PEER, "me"),
    (ME, replace(PEER, ready=False), "peer"),
    (replace(PEER, ready=False), ME, "peer"),
    (PEER, replace(ME, ready=False), "me"),
], ids=["my_giving", "peer_taking", "peer_giving", "my_taking"])
def test_not_ready_names_the_side_by_the_own_flag(compat, src, dst, whose):
    d = compat.direction(src, dst)
    assert (d.ok, d.why, d.side) == (False, "not_ready", whose), f"готовность выключена: {d}"


def test_not_ready_of_the_giving_side_comes_before_the_taking_side(compat):
    d = compat.direction(replace(ME, ready=False), replace(PEER, ready=False))
    assert (d.why, d.side) == ("not_ready", "me"), "при обеих выключенных названа принимающая"


def test_namesakes_are_told_apart_by_the_flag(compat):
    """Оба сервера с одним именем: «чья» готовность — по признаку `me`, не по имени."""
    twin = replace(PEER, name="Alpha", ready=False)
    assert compat.direction(ME, twin).side == "peer", "тёзка принят за свою сторону"


@pytest.mark.parametrize("taking_me", [False, True], ids=["peer_takes", "i_take"])
def test_zone_names_what_the_taking_side_lacks(compat, taking_me):
    short = Shortage(why="memory", need_mb=900, free_mb=300)
    src, dst = (PEER, replace(ME, zone=short)) if taking_me else (ME, replace(PEER, zone=short))
    d = compat.direction(src, dst)
    assert (d.ok, d.why, d.zone, d.need_mb, d.free_mb) == (False, "zone", "memory", 900, 300), f"нехватка зоны: {d}"
    assert d.side == ("me" if taking_me else "peer"), "нехватка зоны названа не у той стороны"


def test_the_zone_of_the_giving_side_does_not_matter(compat):
    assert compat.direction(replace(ME, zone=Shortage(why="dnsmasq")), PEER).ok is True


@pytest.mark.parametrize("why", ["plan", "dnsmasq", "python", "webhook_port"])
def test_every_zone_lack_is_named(compat, why):
    d = compat.direction(ME, replace(PEER, zone=Shortage(why=why)))   # type: ignore[arg-type]
    assert (d.why, d.zone) == ("zone", why)


def test_no_gateway_of_the_giving_side(compat):
    d = compat.direction(replace(ME, gw=False), PEER)
    assert (d.ok, d.why) == (False, "no_gateway")
    assert compat.direction(ME, replace(PEER, gw=False)).ok is True, "шлюз принимающей стороны закрыл направление"


def test_older_reserve_names_the_taking_and_the_giving_release(compat):
    """Принимающая младше отдающей по X.Y.Z: «новый принимает старого», обратно — нет."""
    newer = replace(ME, version="5.1.0")
    d = compat.direction(newer, PEER)
    assert (d.ok, d.why, d.version, d.other) == (False, "older_reserve", "5.0.0", "5.1.0"), \
        f"младшая принимающая: {d}"
    assert compat.direction(PEER, newer).ok is True, "новый не принял пользователей старого"


@pytest.mark.parametrize("src_v, dst_v", [("5.0.0.3", "5.0.0"), ("5.0.0", "5.0.0.3"), ("5.0.1", "5.0.1.9")])
def test_a_hotfix_digit_does_not_make_a_reserve_older(compat, src_v, dst_v):
    d = compat.direction(replace(ME, version=src_v), replace(PEER, version=dst_v))
    assert d.ok is True, f"хотфикс {src_v} → {dst_v} сочтён младшим резервом: {d}"


def test_awg_generations_differ(compat):
    d = compat.direction(ME, replace(PEER, gen=2))
    assert (d.ok, d.why) == (False, "awg_gen")


@pytest.mark.parametrize("src_gen, dst_gen", [(0, 2), (2, 0), (0, 0)])
def test_an_unknown_awg_generation_is_not_judged(compat, src_gen, dst_gen):
    d = compat.direction(replace(ME, gen=src_gen), replace(PEER, gen=dst_gen))
    assert d.ok is True, f"поколение «не узнать» ({src_gen}, {dst_gen}) закрыло направление"


def test_port_clash_names_the_port_taken_on_both(compat):
    d = compat.direction(replace(ME, ports=(51820, 8443)), replace(PEER, ports=(443, 8443)))
    assert (d.ok, d.why, d.port) == (False, "port_clash", 8443)


def test_stale_package_data(compat):
    d = compat.direction(ME, PEER, pkg_fresh=False)
    assert (d.ok, d.why) == (False, "pkg_stale")


# ── порядок причин ───────────────────────────────────────────────────────────

# каждая порча ломает ровно одну причину и не трогает поля других: (src, dst, pkg_fresh) → новое
Break = Callable[[Side, Side, bool], tuple[Side, Side, bool]]
BREAKS: dict[str, Break] = {
    "version_unread": lambda s, d, f: (s, replace(d, version=""), f),
    "release": lambda s, d, f: (s, replace(d, line="6.0.0"), f),
    "not_ready": lambda s, d, f: (replace(s, ready=False), d, f),
    "zone": lambda s, d, f: (s, replace(d, zone=Shortage(why="memory", need_mb=900, free_mb=300)), f),
    "no_gateway": lambda s, d, f: (replace(s, gw=False), d, f),
    "older_reserve": lambda s, d, f: (replace(s, version="5.1.0"), d, f),
    "awg_gen": lambda s, d, f: (s, replace(d, gen=2), f),
    "port_clash": lambda s, d, f: (s, replace(d, ports=(51820,)), f),
    "pkg_stale": lambda s, d, f: (s, d, False),
}
PAIRS = list(itertools.combinations(range(len(ORDER)), 2))


def test_the_order_is_the_contract_order():
    assert ORDER == ("version_unread", "release", "not_ready", "zone", "no_gateway", "older_reserve", "awg_gen",
                     "port_clash", "pkg_stale")
    assert set(BREAKS) == set(ORDER), "порча есть не на каждую причину"


@pytest.mark.parametrize("why", ORDER)
def test_each_break_alone_gives_its_reason(compat, why):
    src, dst, fresh = BREAKS[why](ME, PEER, True)
    assert compat.direction(src, dst, fresh).why == why, f"порча «{why}» дала другую причину"


@pytest.mark.parametrize("i, j", PAIRS, ids=[f"{ORDER[i]}+{ORDER[j]}" for i, j in PAIRS])
def test_of_two_reasons_the_elder_by_order_is_given(compat, i, j):
    src, dst, fresh = BREAKS[ORDER[j]](ME, PEER, True)
    src, dst, fresh = BREAKS[ORDER[i]](src, dst, fresh)
    d = compat.direction(src, dst, fresh)
    assert d.ok is False and d.why == ORDER[i], f"{ORDER[i]} и {ORDER[j]} сразу — ответ {d.why}"


# ── release(peer_line) ───────────────────────────────────────────────────────

def _next_line(line: str) -> str:
    return f"{int(line.split('.')[0]) + 1}.0.0"


def _prev_line(line: str) -> str:
    return f"{int(line.split('.')[0]) - 1}.0.0"


def test_release_of_the_same_line_or_an_unnamed_one_is_none(compat):
    assert compat.release(LINE) is None, "одна линия — расхождение"
    assert compat.release("") is None, "линия не названа — расхождение"


def test_release_when_the_peer_line_is_elder_needs_it_here(compat):
    assert compat.release(_next_line(LINE)) == (_next_line(LINE), "me")


def test_release_when_my_line_is_elder_needs_it_there(compat):
    assert compat.release(_prev_line(LINE)) == (LINE, "peer")


def test_release_agrees_with_the_direction_on_both_servers(compat):
    """Тот же ответ, что выводит вторая сторона: у младшей — `me`, у старшей — `peer`, `need` одна."""
    elder = _next_line(LINE)
    here = compat.release(elder)
    assert here is not None
    peer = replace(PEER, version=elder, line=elder)
    mine = replace(ME, line=LINE)
    d = compat.direction(mine, peer)
    assert (d.need, d.side) == here, f"release и матрица расходятся: {here} против {(d.need, d.side)}"
