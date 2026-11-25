"""Именованные сценарии отказа в мире трёх машин кворума: полуоткрытый канал, обрыв канала пары в окне смены
состава, перезапуски посреди окна, дребезг, потерянное подтверждение, шлюз, увидевший лидера перед подтверждением.

Два первых сценария идут парами: честный потребитель — свойство цело; потребитель-нарушитель с прежними правилами —
мир обязан поймать двух писателей (проверка, что мир вообще видит дыру).
"""
from __future__ import annotations

from typing import Callable

import pytest

from tests5.reserve.quorum import _make as M
from tests5.reserve.quorum._world import TwoWriters, World

T0 = 100.0
SKEW = 0.011


def _step(w: World, done: Callable[[], bool], limit: float, dt: float = 0.1) -> None:
    """Вести мир малыми шагами до события (ожидание события, а не момента)."""
    stop = w.t + limit
    while not done():
        assert w.t < stop, w.report("событие не наступило")
        w.run(w.t + dt)


# ── полуоткрытый канал ───────────────────────────────────────────────────────
def _half_open(rule: str) -> World:
    """Лидер отрезан от всех; шлюзы сказали «нет», потом вернули связь с лидером, а их слова кандидату не
    доходят. Свой голосующий кандидата лидера так и не видит."""
    w = World(61, 3, rule=rule)
    for n in ("b", "a1", "a2"):
        w.plan(T0, "cut_link", n)
    for g in w.gws:
        w.plan(T0 + 40.0, "half", g, "up")
        w.plan(T0 + 40.0, "mend_link", g)
    return w


def test_half_open_channel_gives_no_take_and_leader_returns() -> None:
    w = _half_open("now")
    w.go(T0 + 300.0)
    assert not w.takes and not w.firsts, w.report("решение по устаревшим голосам")
    fenced = [t for t in w.fences if t >= T0]
    assert fenced, w.report("лидер без кворума не ограждён")
    assert any(t > fenced[0] for t in w.unfences) and w.writes, w.report("ограждённый лидер право записи не вернул")
    assert all(w.vt[g].epoch() == M.EPOCH for g in w.gws)


def test_half_open_channel_under_old_rules_is_caught() -> None:
    w = _half_open("old")
    with pytest.raises(TwoWriters):
        w.go(T0 + 300.0)
    assert w.takes, "нарушитель до решения не дошёл: мир поймал не ту дыру"


# ── обрыв канала пары в окне смены состава ───────────────────────────────────
NEXT = ("b", "a3", "a4")
SPLITS = (("b", "a1", "a2"), ("b", "a3", "a4"), ("a1", "a2"), ("a3", "a4"), ("a1", "a3"), ("b", "a1", "a3"))
_ONLY = (("a1", "a2"), ("a3", "a4"), ("a1", "a3"))
# Кандидат считает по составу (шаг 0 — по действующему, дальше — по обоим), где большинства «нет» нет: решения нет.
# На шаге 2 лидер считает только по предложенному и пробам a1, a2 уже не отвечает: они говорят «нет» сами, и
# большинство в действующем составе у кандидата есть без всякого отказа — решает один предложенный состав.
NO_TAKE = {(0, _ONLY[1]), (0, _ONLY[2]), (1, _ONLY[0]), (1, _ONLY[1]), (1, _ONLY[2]), (2, _ONLY[0]), (2, _ONLY[2])}
TAKE = {(0, _ONLY[0]), (2, _ONLY[1])}                      # лидер к решению ограждён: «да» по своему составу нет


def _change(rule: str, brk: int, lost: tuple[str, ...], way: float = 1.4) -> World:
    """Действующий состав — «b», a1, a2; предложенный — «b», a3, a4. Канал пары рвётся на шаге `brk`; узлы `lost`
    теряют лидера и говорят «нет» кандидату, остальные лидера видят."""
    w = World(130 + brk, 3, extra=("a3", "a4"), rule=rule, way=way)
    if brk == 0:
        w.plan(70.0, "pair_cut")
    w.plan(80.0, "propose", NEXT, brk)
    for n in lost:
        w.plan(120.0, "cut_link", n)
    return w


@pytest.mark.parametrize("lost", SPLITS, ids="-".join)
@pytest.mark.parametrize("brk", (0, 1, 2))
def test_pair_channel_break_in_change_window_keeps_one_writer(brk: int, lost: tuple[str, ...]) -> None:
    w = _change("now", brk, lost)
    w.go(400.0)
    a, b = w.disk["a"], w.disk["b"]
    # стороны стоят на своём шаге, сколько бы ни длился обрыв
    assert (a["prop"] is not None, b["next"] is not None, a["act"].g, b["act"].g) == {
        0: (True, False, M.G, M.G), 1: (True, True, M.G, M.G), 2: (False, True, M.G + 1, M.G)}[brk]
    assert not (w.took and w.writes)
    if (brk, lost) in NO_TAKE:
        assert not w.takes, w.report("решение без большинства «нет» в составе, по которому считает кандидат")
    if (brk, lost) in TAKE:
        assert w.takes and any(t < w.takes[0] for t in w.fences), w.report("решения нет")
    w.pair_mend()
    w.go(max(w.t, w.end) + 60.0)
    assert a["prop"] is None and b["next"] is None and a["act"] == b["act"] and a["act"].voters == NEXT


@pytest.mark.parametrize("rule,brk,lost", (("lead_b", 0, ("b", "a1", "a2")), ("cand_b", 1, ("b", "a3", "a4"))))
def test_pair_channel_break_with_single_ensemble_switch_is_caught(rule: str, brk: int, lost: tuple[str, ...]) -> None:
    w = _change(rule, brk, lost)
    with pytest.raises(TwoWriters):
        w.go(400.0)


# ── шлюз перезапущен посреди окна ────────────────────────────────────────────
def test_gateway_restart_with_majority_without_it_takes_in_time() -> None:
    w = World(81, 3)
    w.plan(T0, "kill_leader")
    w.plan(T0 + 45.0, "kill_gw", "a1")
    w.plan(T0 + 48.0, "start_gw", "a1")
    w.go(T0 + 130.0)
    assert len(w.takes) == 1 and w.takes[0] - T0 <= 100.0 * (1.0 + 2 * SKEW) + 1.0, w.report("решение не в срок")


def test_gateway_restart_without_majority_starts_its_window_anew() -> None:
    w = World(82, 3)
    for g in w.gws:
        w.plan(T0, "cut_link", g)                          # «b» лидера видит: большинство — только оба шлюза
    w.plan(T0 + 45.0, "kill_gw", "a2")
    w.plan(T0 + 48.0, "start_gw", "a2")
    w.go(T0 + 260.0)
    assert w.firsts and w.firsts[0] >= T0 + 48.0 + M.T.up_s * (1.0 - 2 * SKEW), w.report("окно шлюза не с нуля")
    assert w.takes, w.report("решения нет")


# ── кандидат перезапущен посреди окна и посреди подтверждения ────────────────
def test_candidate_restart_in_window_waits_from_its_start() -> None:
    w = World(91, 3)
    w.plan(T0, "kill_leader")
    w.plan(T0 + 45.0, "kill_cand")
    w.plan(T0 + 50.0, "start_cand")
    w.go(T0 + 180.0)
    assert len(w.takes) == 1, w.report("решения нет")
    assert M.T.hold_s * (1.0 - SKEW) <= w.takes[0] - (T0 + 50.0) <= 100.0, w.report("срок не от старта кандидата")


def test_candidate_restart_in_confirmation_releases_decision() -> None:
    w = World(92, 3)
    w.drop = lambda node, d, word: word[0] == "qtake_ok" and not w.rels and w.alive["b"] and len(w.firsts) < 2
    w.plan(T0, "kill_leader")
    w.run(T0 + 60.0)
    _step(w, lambda: bool(w.firsts), 60.0)
    w.run(w.t + 2.0)                                       # шлюзы записали эпоху и ответили; ответы пропали
    assert "dec" in w.disk["b"] and not w.takes
    assert any(w.vt[g].epoch() == M.EPOCH + 1 for g in w.gws), w.report("ни один шлюз эпоху не поднял")
    w.kill_cand()
    w.run(w.t + 3.0)
    up = w.t
    w.start_cand()
    assert "dec" not in w.disk["b"]
    w.run(w.t + 5.0)
    assert all(w.vt[g].epoch() == M.EPOCH and "e_take" not in w.disk[g] for g in w.gws), w.report("эпоха не откатилась")
    assert w.vt["b"].epoch() == M.EPOCH
    w.go(up + 110.0)
    assert len(w.takes) == 1 and w.takes[0] >= up + M.T.hold_s * (1.0 - SKEW), w.report("срок не от старта")


# ── дребезг ──────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("seed", range(5))
def test_flapping_faster_than_window_never_takes(seed: int) -> None:
    w = World(140 + seed, 3)
    for k in range(10):
        for n in ("b",) + w.gws:
            w.plan(60.0 + 50.0 * k, "cut_link", n)
            w.plan(80.0 + 50.0 * k, "mend_link", n)
    w.go(600.0)
    assert not w.firsts and not w.takes, w.report("дребезг дал решение")
    assert any(v == "uns" for _, _, what, v in w.log if what == "взгляд"), "дребезг до «не вижу» не дошёл"
    assert w.writes, w.report("лидер после дребезга право записи не вернул")


# ── подтверждение части шлюзов потеряно ──────────────────────────────────────
def _lost_ok(seed: int) -> World:
    """v = 4, лидер убит: большинство — свой голос и два шлюза; подтверждения a1 и a2 пропадают."""
    w = World(seed, 4)
    w.plan(T0, "kill_leader")
    w.run(T0 + 60.0)
    return w


def test_lost_take_ok_releases_and_next_round_decides_again() -> None:
    w = _lost_ok(161)
    w.drop = lambda node, d, word: word[0] == "qtake_ok" and node in ("a1", "a2") and not w.rels
    _step(w, lambda: bool(w.rels), 80.0)
    first, rel = w.firsts[0], w.rels[0]
    assert not w.takes
    assert M.T.confirm_s * (1.0 - SKEW) <= rel - first <= M.T.confirm_s * (1.0 + SKEW) + 1.0, w.report("срок снятия")
    assert len([t for t in w.confirms if t < rel]) >= 2, w.report("подтверждение кругами не повторялось")
    w.go(rel + 30.0)
    # окна узлов целы: новое решение — ближайшим кругом, а не через новое окно
    assert len(w.firsts) >= 2 and w.firsts[1] - rel <= 1.4 * M.T.ask_repeat_s * (1.0 + SKEW) + 1.0, w.report("круг")
    assert len(w.takes) == 1 and w.takes[0] - rel <= 20.0, w.report("повторного решения нет")


def test_confirmed_gateway_without_qrel_rolls_back_on_idle() -> None:
    w = _lost_ok(162)
    w.drop = lambda node, d, word: (word[0] == "qtake_ok" and node in ("a1", "a2")) or (word[0] == "qrel"
                                                                                       and node == "a3")
    _step(w, lambda: bool(w.rels), 80.0)
    assert w.vt["a3"].epoch() == M.EPOCH + 1 and w.disk["a3"].get("e_take") == M.EPOCH + 1
    w.open("a3")                                           # новое соединение: первое слово кандидата без решения
    w.run(w.t + 2.0)
    assert w.vt["a3"].epoch() == M.EPOCH and "e_take" not in w.disk["a3"], w.report("эпоха не откатилась")
    assert not w.takes


# ── шлюз увидел лидера между голосом и подтверждением ────────────────────────
def test_gateway_seeing_leader_before_qtake_refuses() -> None:
    w = World(171, 3)
    for g in w.gws:
        w.plan(T0, "cut_link", g)                          # «b» лидера видит: большинство — только оба шлюза
    w.hold("a1", "down", lambda word: word[0] == "qtake")  # просьба к a1 застряла в пути
    w.run(T0 + 60.0)
    _step(w, lambda: bool(w.firsts), 80.0)
    w.hold("a1", "up")                                     # и его слова кандидату идут долго
    w.mend_link("a1")
    _step(w, lambda: w.vt["a1"].view() == "see", 60.0)
    w.release("a1", "down")
    w.release("a1", "up")
    w.run(w.t + 25.0)
    said = [d for _, who, what, d in w.log if who == "a1" and what == "up:a1" and d[0] == "qtake_no"]
    # лидер, которого видит «b», уже принял поднятую его пробой эпоху и отвечает ею: шлюз, успевший узнать её из
    # ответа, отказывает `epoch`, не успевший — `seen`
    assert said and all(d[3] in ("seen", "epoch") for d in said), w.report("шлюз, видящий лидера, не отказал")
    assert w.adopts, w.report("лидер поднятую кандидатом эпоху не принял")
    assert w.rels and not w.takes, w.report("решение не снято")
    # своей записью шлюз эпоху не поднимал: она у него только по фактам — та, которой отвечает лидер
    assert "e_take" not in w.disk["a1"] and w.vt["a1"].epoch() == w.disk["a1"]["e"]
