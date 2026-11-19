"""Чистые ящики ключа переезда (`Boxes`) и доли ключа кворума (`Keys.shares`): форма кода, `M` из кода с точкой
второго сервера, `M` из точек кворума, отказы кодами.

Цена ошибки: код, принятый не по форме, — процесс открытия запускается на опечатке и тратит попытку из трёх в
час; одна точка или точки одного держателя, собравшие `M`, — второй сервер открывает пакет без кворума; чужой ящик,
«открывшийся» без отказа, — гость поднимается на мусоре вместо данных основы; доли с повтором `x` или порогом вне
1 < t ≤ n — держатели получают точки, из которых ключ не соберётся никогда.
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.pair.keys.model import KeysError, M_LEN, RESERVE_X, Shares
from tests5.reserve.pair_keys import _make as M


@pytest.fixture
def paired(tmp_path) -> M.Rig:
    rig = M.make(tmp_path)
    rig.init()
    return rig


@pytest.fixture
def other(tmp_path) -> M.Rig:
    """Ключи другой пары (другая основа) — их ящики не наши."""
    rig = M.make(tmp_path, name="other.db")
    rig.init()
    return rig


def _box(rig: M.Rig) -> tuple[bytes, bytes]:
    box = rig.keys.code_box()
    assert box is not None, "подготовка: ящика кода нет"
    return bytes.fromhex(box.point), bytes.fromhex(box.box)


# ── форма кода ───────────────────────────────────────────────────────────────

def test_the_shown_code_is_well_formed(paired):
    assert M.boxes().code_ok(paired.keys.code()) is True


def test_the_code_input_forgives_case_spaces_dashes_dots_and_underscores(paired):
    flat = M.squeeze(paired.keys.code())
    variants = [flat.lower(), " ".join(M.groups(paired.keys.code())), "-".join(M.groups(paired.keys.code())),
                ".".join(M.groups(paired.keys.code())), "_".join(M.groups(paired.keys.code())), f"  {flat}  "]
    for text in variants:
        assert M.boxes().code_ok(text) is True, f"код в записи {text!r} не принят"


def test_lookalike_letters_read_as_digits(paired):
    flat = M.squeeze(paired.keys.code()).upper()
    swapped = flat.replace("0", "O").replace("1", "I")
    assert M.boxes().code_ok(swapped) is True, "O вместо 0 и I вместо 1 не прощены"
    swapped = flat.replace("1", "L")
    assert M.boxes().code_ok(swapped) is True, "L вместо 1 не прощена"


def test_a_single_wrong_symbol_is_caught_by_the_checksum(paired):
    assert M.boxes().code_ok(M.tampered(paired.keys.code())) is False


@pytest.mark.parametrize("text", ["", "DUMMY", "0" * 27, "0" * 29, "U" * 28, "!" * 28])
def test_a_code_of_the_wrong_shape_is_not_ok(text):
    assert M.boxes().code_ok(text) is False, f"{text!r} принят за код"


# ── M из кода ────────────────────────────────────────────────────────────────

def test_the_code_with_the_reserve_point_opens_the_code_box(paired):
    point, box = _box(paired)
    assert M.boxes().by_code(paired.keys.code(), point, box) == paired.keys.m()


def test_the_code_typed_loosely_still_opens_the_box(paired):
    point, box = _box(paired)
    typed = " ".join(M.groups(paired.keys.code())).lower()
    assert M.boxes().by_code(typed, point, box) == paired.keys.m()


def test_a_malformed_code_refuses_with_form(paired):
    point, box = _box(paired)
    with pytest.raises(KeysError) as e:
        M.boxes().by_code(M.tampered(paired.keys.code()), point, box)
    assert e.value.fault == "form"


def test_a_foreign_code_box_refuses_with_seal(paired, other):
    """Ящик кода другой основы с нашим кодом и нашей точкой — не открылся."""
    point, _ = _box(paired)
    _, foreign_box = _box(other)
    with pytest.raises(KeysError) as e:
        M.boxes().by_code(paired.keys.code(), point, foreign_box)
    assert e.value.fault == "seal"


def test_a_foreign_code_does_not_open_our_box(paired, other):
    point, box = _box(paired)
    with pytest.raises(KeysError) as e:
        M.boxes().by_code(other.keys.code(), point, box)
    assert e.value.fault == "seal", "код другой основы открыл наш ящик"


def test_a_damaged_box_refuses_with_seal(paired):
    point, box = _box(paired)
    damaged = box[:-1] + bytes([box[-1] ^ 0x01])
    with pytest.raises(KeysError) as e:
        M.boxes().by_code(paired.keys.code(), point, damaged)
    assert e.value.fault == "seal"


# ── доли ключа кворума ───────────────────────────────────────────────────────

def test_shares_give_one_point_per_holder_and_the_threshold(paired):
    xs = (RESERVE_X, 2, 3, 4)
    sh = paired.keys.shares(xs, 3)
    assert isinstance(sh, Shares) and sh.t == 3 and sh.gen == paired.keys.info().m
    assert sorted(p.x for p in sh.points) == sorted(xs), "не по точке на держателя"
    assert sh.box and 0 < len(sh.qf) <= 16


@pytest.mark.parametrize("pick", [(0, 1, 2), (1, 2, 3), (0, 2, 3), (3, 0, 1), (0, 1, 2, 3)])
def test_any_t_points_with_the_box_give_m(paired, pick):
    sh = paired.keys.shares((RESERVE_X, 2, 3, 4), 3)
    points = tuple((sh.points[i].x, bytes.fromhex(sh.points[i].y)) for i in pick)
    m = M.boxes().by_shares(points, bytes.fromhex(sh.box), 3)
    assert m == paired.keys.m() and len(m) == M_LEN


def test_fewer_points_than_the_threshold_refuse_with_form(paired):
    sh = paired.keys.shares((RESERVE_X, 2, 3, 4), 3)
    points = tuple((p.x, bytes.fromhex(p.y)) for p in sh.points[:2])
    with pytest.raises(KeysError) as e:
        M.boxes().by_shares(points, bytes.fromhex(sh.box), 3)
    assert e.value.fault == "form"


def test_one_point_twice_refuses_with_form(paired):
    sh = paired.keys.shares((RESERVE_X, 2), 2)
    one = (sh.points[0].x, bytes.fromhex(sh.points[0].y))
    with pytest.raises(KeysError) as e:
        M.boxes().by_shares((one, one), bytes.fromhex(sh.box), 2)
    assert e.value.fault == "form", "две копии одной точки сошли за кворум"


def test_a_single_point_refuses_with_form(paired):
    sh = paired.keys.shares((RESERVE_X, 2), 2)
    with pytest.raises(KeysError) as e:
        M.boxes().by_shares(((sh.points[0].x, bytes.fromhex(sh.points[0].y)),), bytes.fromhex(sh.box))
    assert e.value.fault == "form"


def test_points_with_a_foreign_quorum_box_refuse_with_seal(paired, other):
    sh = paired.keys.shares((RESERVE_X, 2), 2)
    foreign = other.keys.shares((RESERVE_X, 2), 2)
    points = tuple((p.x, bytes.fromhex(p.y)) for p in sh.points)
    with pytest.raises(KeysError) as e:
        M.boxes().by_shares(points, bytes.fromhex(foreign.box), 2)
    assert e.value.fault == "seal"


def test_each_call_makes_a_new_polynomial(paired):
    a = paired.keys.shares((RESERVE_X, 2), 2)
    b = paired.keys.shares((RESERVE_X, 2), 2)
    assert a.qf != b.qf, "две раздачи долей — один многочлен"


@pytest.mark.parametrize("xs, t", [((1, 2), 1), ((1, 2), 3), ((0, 2), 2), ((1, 255), 2), ((1, 1, 2), 2),
                                   ((1, 2, 300), 2)],
                         ids=["t_below_2", "t_above_n", "x_zero", "x_255", "x_twice", "x_out_of_range"])
def test_bad_threshold_or_holders_raise_value_error(paired, xs, t):
    with pytest.raises(ValueError):
        paired.keys.shares(xs, t)


# ── отпечаток M у ящиков и у ключей один ─────────────────────────────────────

def test_boxes_and_keys_print_m_the_same_way(paired):
    m = paired.keys.m()
    assert M.boxes().m_print(m) == paired.keys.m_print(m) == paired.keys.info().mf
