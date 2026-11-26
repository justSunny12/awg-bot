"""Три машины кворума в одном мире: «двух писателей не бывает» на случайных расписаниях отказов и шкалы времени.

Свойства (два писателя, запас к моменту решения, «вперёд» после решения) мир сверяет сам на каждом событии и
бросает исключение с семенем, расписанием и трассой; тест прогона — сам прогон. Шкалы сверяются по истинному
времени с поправками модели: ход часов участников расходится до 2 %, датаграмма идёт до `way` секунд в каждую
сторону (последняя отвеченная проба могла уйти за два пути до отказа).
"""
from __future__ import annotations

import random
from typing import Callable

import pytest

from tests5.reserve.quorum import _make as M
from tests5.reserve.quorum._world import NoMargin, TwoWriters, World

SEEDS = 600
OLD_SEEDS = 300
SPAN = 600.0
SKEW = 0.011                    # ход часов одного участника против истинного времени, с запасом на округление


def world_of(seed: int) -> World:
    """Мир со случайным расписанием: главный отказ (лидер убит / отрезан от всех / отрезан от шлюзов / отрезан, а
    потом каналы слов полуоткрыты / нет) и шум — разрывы по парам и направлениям, потери, каналы слов, перезапуски,
    смена состава."""
    r = random.Random(seed * 7919 + 13)
    v = r.randint(2, 5)
    extra = ("a7",) if r.random() < 0.35 else ()
    w = World(seed, v, extra=extra, heal=r.random() < 0.4, lead_beat_only=r.random() < 0.3,
              way=r.choice((0.3, 1.4, 1.4, 2.9)),
              wake_lag=r.choice((0.0, 0.0, 1.0)), word_lag=r.choice((0.2, 0.2, 0.5, 1.0, 3.0, 20.0)))
    nodes = ("b",) + w.all_gws
    kind, t0 = r.random(), r.uniform(70.0, 300.0)
    if kind < 0.3:
        w.plan(t0, "kill_leader")
        if r.random() < 0.5:
            w.plan(t0 + r.uniform(5.0, 250.0), "start_leader")
    elif kind < 0.55:
        back = t0 + r.uniform(20.0, 300.0) if r.random() < 0.5 else None
        for n in nodes:
            w.plan(t0, "cut_link", n)
            if back is not None:
                w.plan(back + r.uniform(0.0, 5.0), "mend_link", n)
    elif kind < 0.7:
        for n in w.gws:
            w.plan(t0 + r.uniform(0.0, 10.0), "cut_link", n, r.choice(("both", "both", "in", "out")))
    elif kind < 0.82:
        # шлюзы сказали «нет», вернули связь с лидером, а их слова кандидату больше не доходят
        t1 = t0 + r.uniform(20.0, 70.0)
        for n in nodes:
            w.plan(t0, "cut_link", n)
        for n in w.gws:
            w.plan(t1 + r.uniform(0.0, 5.0), "half", n, "up")
            w.plan(t1 + r.uniform(0.0, 10.0), "mend_link", n)
        if r.random() < 0.3:
            w.plan(t1 + r.uniform(0.0, 60.0), "mend_link", "b")
    for _ in range(r.randint(0, 10)):
        t, what, n = r.uniform(30.0, SPAN - 40.0), r.random(), r.choice(nodes)
        g = r.choice(w.all_gws)
        if what < 0.2:
            d = r.choice(("both", "in", "out"))
            w.plan(t, "cut_link", n, d)
            w.plan(t + r.uniform(5.0, 120.0), "mend_link", n, d)
        elif what < 0.3:
            w.plan(t, "set_loss", r.uniform(0.05, 0.5))
            w.plan(t + r.uniform(10.0, 100.0), "set_loss", 0.0)
        elif what < 0.4:
            w.plan(t, "close", g)
            w.plan(t + r.uniform(1.0, 60.0), "open", g)
        elif what < 0.55:
            w.plan(t, "half", g, r.choice(("up", "down", "gw")))
            w.plan(t + r.uniform(10.0, 120.0), "open", g)
        elif what < 0.65:
            w.plan(t, "kill_gw", g)
            w.plan(t + r.uniform(0.0, 30.0), "start_gw", g)
        elif what < 0.75:
            w.plan(t, "kill_cand")
            w.plan(t + r.uniform(0.0, 30.0), "start_cand")
        elif what < 0.8:
            w.plan(t, "sock_fail", n, r.randint(1, 4))
        elif what < 0.88:
            w.plan(t, "kill_leader")
            w.plan(t + r.uniform(1.0, 60.0), "start_leader")
        else:
            new = ("b",) + w.gws[:-1] + extra
            if len(new) >= 2:
                brk = r.choice((None, 0, 1, 2))
                if brk == 0:
                    w.plan(t - 1.0, "pair_cut")
                w.plan(t, "propose", new, brk)
                if r.random() < 0.6:
                    w.plan(t + r.uniform(5.0, 200.0), "pair_mend")
    return w


@pytest.mark.parametrize("seed", range(SEEDS))
def test_random_schedule_never_has_two_writers(seed: int) -> None:
    w = world_of(seed)
    w.go(SPAN)
    assert w.stuck.get("C", 0) == 0, w.report("срок кандидата после побудки остался не позже «сейчас»")
    for t in w.takes:                                      # после решения прогон шёл ещё не меньше двух минут
        assert w.t >= t + 120.0


def test_random_schedules_do_take() -> None:
    """Не пустота: среди случайных расписаний есть дошедшие до решения — свойство проверялось не на пустом месте."""
    took = 0
    for seed in range(40):
        w = world_of(seed)
        w.go(SPAN)
        took += bool(w.takes)
    assert took > 0


def test_random_schedules_catch_old_rules() -> None:
    """Зубы поиска: те же расписания с потребителем прежних правил (устаревший голос — свежим, подтверждение без
    шлюза) дают нарушение хотя бы на одном семени."""
    caught = 0
    for seed in range(OLD_SEEDS):
        w = world_of(seed)
        w.rule = "old"
        try:
            w.go(SPAN)
        except (TwoWriters, NoMargin):
            caught += 1
    assert caught > 0


@pytest.mark.parametrize("v", (2, 3, 4, 5))
@pytest.mark.parametrize("seed", (1, 2, 3))
def test_dead_leader_is_taken(v: int, seed: int) -> None:
    w = World(1000 * v + seed, v)
    w.plan(100.0, "kill_leader")
    w.go(260.0)
    assert len(w.takes) == 1 and not w.rels, w.report("лидер убит, решения нет")


@pytest.mark.parametrize("beat_only", (False, True))
@pytest.mark.parametrize("seed", range(5))
def test_net_healed_right_after_take_does_not_bring_leader_back(seed: int, beat_only: bool) -> None:
    """«Вперёд»: лидер жив и ограждён, кандидат забрал, и сразу вся сеть починена. Пока решение не снято, лидер
    право записи не возвращает, а первая же проба подтвердившего узла несёт ему новую эпоху. Снятое решение
    (узлы снова видят лидера — большинство «нет» распалось) машину лидера уже не держит: её возврат после снятия
    — не нарушение."""
    t0 = 100.0 + seed
    w = World(5000 + seed, 3, heal=True, lead_beat_only=beat_only)
    for n in ("b",) + w.gws:
        w.plan(t0, "cut_link", n)
    w.go(t0 + 130.0)
    assert len(w.takes) >= 1 and w.t >= w.takes[0] + 120.0, w.report("решения нет")
    assert not w.cut and any(t >= w.takes[0] for t in w.adopts), w.report("лидер новую эпоху не принял")
    held_until = min((t for t in w.rels if t > w.takes[0]), default=w.t)
    assert not any(w.takes[0] < t <= held_until for t in w.unfences), w.report("лидер вернулся при решении в силе")


# ── принятая эпоха: кто возвращает лидеру право записи ───────────────────────
def _until(w: World, cond: Callable[[], object], limit: float, what: str) -> None:
    while not cond():
        assert w.t < limit, w.report(f"не дождался: {what}")
        w.run(w.t + 0.25)


def _taken_released_returned_taken(w: World) -> None:
    """Лидер отрезан — решение; сеть починена — узлы несут лидеру поднятую эпоху, он её принимает, решение снято
    (узлы снова видят лидера); лидер снова держатель с правом записи — и в тот же миг снова отрезан от всех: о его
    новой эпохе узнали не все; второе решение, открытие запущено; сеть починена."""
    nodes = ("b",) + w.gws
    for n in nodes:
        w.cut_link(n)
    _until(w, lambda: w.takes, 400.0, "первое решение")
    w.mend_all()
    _until(w, lambda: w.adopts and w.rels and not w.took, w.t + 200.0, "лидер принял эпоху, решение снято")
    _until(w, lambda: w.writes, w.t + 300.0, "лидер снова пишет")
    assert w.returns, w.report("право записи вернулось без возврата эпохи")
    for n in nodes:
        w.cut_link(n)
    w.launch = 0.0
    _until(w, lambda: len(w.takes) >= 2, w.t + 400.0, "второе решение")
    assert w.launched and not w.writes
    w.mend_all()
    w.run(w.t + 200.0)


@pytest.mark.parametrize("seed", range(6))
def test_leader_taking_adopted_epoch_back_by_itself_gets_two_writers(seed: int) -> None:
    """Прежнее правило возврата (кворум «да» под принятой эпохой и слово «не несу» — эпоха + 1 своим счётом): номер
    эпохи лидера совпадает с номером, до которого узлы поднимутся следующим решением, — их пробы после решения
    лидер считает «да» под своей эпохой и возвращает право записи при открытом госте."""
    w = World(7700 + seed, 3, rule="selfpass")
    w.run(100.0 + seed)
    with pytest.raises(TwoWriters):
        _taken_released_returned_taken(w)


@pytest.mark.parametrize("v", (3, 4, 5))
@pytest.mark.parametrize("seed", range(6))
def test_epoch_returned_by_candidate_word_keeps_one_writer(seed: int, v: int) -> None:
    """То же расписание, эпоху возвращает слово кандидата: её номер кандидат знает раньше лидера, второе решение
    идёт под ней, узлы поднимаются выше — первая же проба после решения заставляет лидера следовать."""
    w = World(7700 + 10 * v + seed, v)
    w.run(100.0 + seed)
    _taken_released_returned_taken(w)
    assert w.follow and not w.writes, w.report("лидер после второго решения не следует")
    assert w.adopts[-1] >= w.takes[-1]


def _epoch_named_and_leader_dead(w: World) -> None:
    """Лидер отрезан — решение; сеть починена — лидер принимает поднятую эпоху, решение снято; кандидат называет
    лидеру эпоху линии, и лидер умирает, едва взяв её: шлюзы о ней от него не слышали ни разу."""
    for n in ("b",) + w.gws:
        w.cut_link(n)
    _until(w, lambda: w.takes, 400.0, "первое решение")
    back = w._back

    def back_and_die(e: int, *, fenced: bool) -> None:
        back(e, fenced=fenced)
        w.kill_leader()
    w._back = back_and_die                                # type: ignore[method-assign]
    w.mend_all()
    _until(w, lambda: w.returns, w.t + 500.0, "эпоха названа лидеру")
    assert not w.alive["a"] and not w.took, w.report("подготовка: лидер жив либо решение в силе")


@pytest.mark.parametrize("v", (3, 4, 5))
@pytest.mark.parametrize("seed", range(6))
def test_leader_dead_with_the_epoch_just_named_to_it_is_taken(seed: int, v: int) -> None:
    """Кандидат решает под эпохой, которую назвал лидеру сам, а шлюзы знают прежнюю: круг опроса несёт им эпоху
    линии, их «нет» ложится обязательством под ней — подтверждения собираются, решение есть."""
    w = World(7900 + 10 * v + seed, v)
    w.run(100.0 + seed)
    _epoch_named_and_leader_dead(w)
    n = len(w.takes)
    _until(w, lambda: len(w.takes) > n, w.t + 300.0, "решение после смерти лидера")


@pytest.mark.parametrize("seed", range(6))
def test_round_without_the_epoch_never_takes_the_dead_leader(seed: int) -> None:
    """Прежнее слово опроса (без эпохи): обязательства шлюзов — под прежней эпохой, `qtake` под названной лидеру
    подтверждений не собирает — автоматического решения нет, сколько ни ждать."""
    w = World(7900 + 30 + seed, 3, rule="ask_bare")
    w.run(100.0 + seed)
    _epoch_named_and_leader_dead(w)
    n = len(w.takes)
    w.run(w.t + 600.0)
    assert len(w.takes) == n, w.report("решение собралось без эпохи в опросе — мир случая не воспроизводит")


@pytest.mark.parametrize("seed", range(SEEDS))
def test_random_schedule_with_launched_take_never_has_two_writers(seed: int) -> None:
    """Те же случайные расписания, решение необратимо после запуска открытия (сразу либо через несколько секунд):
    снятие машиной и перезапуск кандидата его не отменяют, узлы остаются с поднятой эпохой."""
    w = world_of(seed)
    w.launch = random.Random(seed * 31 + 7).choice((0.0, 0.0, 6.0))
    w.go(SPAN)


def test_random_schedules_do_return_epoch() -> None:
    """Не пустота: среди случайных расписаний есть возврат эпохи лидеру словом кандидата."""
    back = 0
    for seed in range(120):
        w = world_of(seed)
        w.go(SPAN)
        back += bool(w.returns)
    assert back > 0


# ── шкалы ────────────────────────────────────────────────────────────────────
def _low(way: float, seconds: float) -> float:
    """Нижняя граница шкалы в модели: каждый срок идёт на часах одного участника со своим ходом, отсчёт — от первой
    пробы без ответа, а она ушла до отказа не раньше чем за один путь датаграммы."""
    return seconds * (1.0 - SKEW) - way


@pytest.mark.parametrize("way", (0.3, 1.4))
@pytest.mark.parametrize("seed", range(8))
def test_scale_dead_leader(seed: int, way: float) -> None:
    t0 = 100.0 + seed
    w = World(2000 + seed, 3, way=way)
    w.plan(t0, "kill_leader")
    w.go(t0 + 130.0)
    assert len(w.takes) == 1, w.report("решения нет")
    assert _low(way, 66.0) <= w.takes[0] - t0 <= 100.0 * (1.0 + 2 * SKEW) + 1.0, w.report("решение вне шкалы")


@pytest.mark.parametrize("beat_only", (False, True))
@pytest.mark.parametrize("way", (0.3, 1.4))
@pytest.mark.parametrize("seed", range(6))
def test_scale_leader_cut_from_everyone(seed: int, way: float, beat_only: bool) -> None:
    t0 = 100.0 + seed
    w = World(3000 + seed, 3, way=way, lead_beat_only=beat_only)
    for n in ("b",) + w.gws:
        w.plan(t0, "cut_link", n)
    w.go(t0 + 130.0)
    fenced = [t for t in w.fences if t >= t0]
    assert fenced and fenced[0] <= t0 + 47.0 * (1.0 + SKEW), w.report("лидер ограждён позже шкалы")
    assert len(w.takes) == 1 and w.takes[0] >= t0 + _low(way, 66.0), w.report("решение раньше шкалы")
    assert w.takes[0] - fenced[0] >= 14.0


@pytest.mark.parametrize("beat_only", (False, True))
@pytest.mark.parametrize("seed", range(8))
def test_scale_reserve_sees_gateways_do_not(seed: int, beat_only: bool) -> None:
    t0 = 100.0 + seed
    w = World(4000 + seed, 3, lead_beat_only=beat_only)
    for n in w.gws:
        w.plan(t0, "cut_link", n)
    w.go(t0 + 140.0)
    assert w.firsts, w.report("подтверждения не просили")
    m = max(t for t in w.marks if t < w.firsts[0])         # последняя отметка удержания
    fenced = [t for t in w.fences if t >= m]
    assert m >= t0 - M.T.fresh_s, w.report("отметки кончились до отказа")
    assert fenced and fenced[0] <= m + 50.0 * (1.0 + SKEW), w.report("лидер ограждён позже шкалы")
    assert w.firsts[0] >= m + 65.0 * (1.0 - SKEW), w.report("подтверждение раньше шкалы")
