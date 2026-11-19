"""Сверка лишних точек кворума (`Boxes.odd_shares`): какие точки не сошлись с многочленом, которым открылся ящик, —
только номера, без секретов.

Цена ошибки: точка шлюза испортилась (сменился слот, битая запись), ключ всё равно собирается по остальным, а
процесс открытия об этом молчит — при следующем переезде без этого шлюза кворума может не хватить, и никто не знает,
чью точку чинить; либо сверка выдаёт за «битую» исправную точку — администратор чинит не тот шлюз.
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.pair.keys.model import KeysError, RESERVE_X
from tests5.reserve.pair_keys import _make as M


@pytest.fixture
def paired(tmp_path) -> M.Rig:
    rig = M.make(tmp_path)
    rig.init()
    return rig


def _points(sh, spoil: frozenset[int] = frozenset()) -> tuple[tuple[int, bytes], ...]:
    out = []
    for p in sh.points:
        y = bytes.fromhex(p.y)
        if p.x in spoil:
            y = bytes(b ^ 0x5A for b in y)
        out.append((p.x, y))
    return tuple(out)


def test_all_points_of_one_polynomial_give_no_odd_ones(paired):
    sh = paired.keys.shares((RESERVE_X, 2, 3, 4, 5), 3)
    assert M.boxes().odd_shares(_points(sh), bytes.fromhex(sh.box), 3) == ()


@pytest.mark.parametrize("spoil", [frozenset({5}), frozenset({3}), frozenset({RESERVE_X}), frozenset({2, 4})])
def test_spoiled_extra_points_are_named_and_the_key_still_opens(paired, spoil):
    sh = paired.keys.shares((RESERVE_X, 2, 3, 4, 5), 3)
    points, box = _points(sh, spoil), bytes.fromhex(sh.box)
    assert M.boxes().by_shares(points, box, 3) == paired.keys.m(), "ключ не собрался по исправным точкам"
    odd = M.boxes().odd_shares(points, box, 3)
    assert isinstance(odd, tuple) and all(type(x) is int for x in odd), f"не номера точек: {odd!r}"
    assert sorted(odd) == sorted(spoil), f"названы не те точки: {odd} вместо {sorted(spoil)}"


def test_exactly_t_points_or_unknown_threshold_have_nothing_to_compare(paired):
    sh = paired.keys.shares((RESERVE_X, 2, 3), 3)
    box = bytes.fromhex(sh.box)
    assert M.boxes().odd_shares(_points(sh), box, 3) == ()
    sh4 = paired.keys.shares((RESERVE_X, 2, 3, 4), 4)
    assert M.boxes().odd_shares(_points(sh4), bytes.fromhex(sh4.box), None) == ()


def test_refusals_are_those_of_by_shares(paired, tmp_path):
    sh = paired.keys.shares((RESERVE_X, 2, 3, 4), 3)
    points = _points(sh)
    with pytest.raises(KeysError) as e:
        M.boxes().odd_shares(points[:2], bytes.fromhex(sh.box), 3)
    assert e.value.fault == "form"
    other = M.make(tmp_path, name="other.db")
    other.init()
    foreign = other.keys.shares((RESERVE_X, 2, 3, 4), 3)
    with pytest.raises(KeysError) as e:
        M.boxes().odd_shares(points, bytes.fromhex(foreign.box), 3)
    assert e.value.fault == "seal"
