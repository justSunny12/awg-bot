"""Цель, на которую ставится только с минимума (`requires`): ступень своей линии ниже цели; её нет — сам минимум, а
на него самого не встать без его минимума — ещё ниже по цепочке; ни той ни другого — `refused{no_step}`.

Цена ошибки: первый выпуск с минимумом шлюзы либо не принимают вовсе, либо встают на него прыжком мимо ступени, либо
ступенью получают снятый выпуск. Код стоящего шлюза после выпуска не поправить: он сам решает, чем обновиться.
"""
from __future__ import annotations

import pytest

from awgbot.agent.updates.model import Gate
from awgbot.agent.wire.gwchan import reasons
from tests5.service.updates._make import ports, updates_stand

from ._make import SERVER, STAND, UPD_ID, bare, installed_as, release_ref, restart, upd_word


def up(n: int) -> str:
    """Выпуск своей линии на `n` выше установленного."""
    a, b, c = STAND.split(".")
    return f"{a}.{b}.{int(c) + n}"


LOW, FLOOR, WANT, ABOVE, FAR = (up(n) for n in range(1, 6))
BELOW = STAND.rsplit(".", 1)[0] + "." + str(int(STAND.rsplit(".", 1)[1]) - 1)
LOW_FIX = LOW + ".1"                             # хотфикс поверх `LOW`


def _order(w, target: str = WANT) -> None:
    w.p.word("upd", upd_word(target="v" + target, digest=""))


def _step(w) -> str:
    """Ступень, отданная установщику (она же названа серверу ответом `accepted`)."""
    assert w.p.until(lambda: bool(w.scene.applies()) or any(a[1] != "accepted" for a in w.scene.acks())), \
        "команда не решена"
    assert w.scene.applies(), f"ступени нет: {w.scene.acks()}"
    (call,) = w.scene.applies()
    (told,) = w.scene.ack_bodies()
    assert (told["state"], told["step"]) == ("accepted", call["target"].tag)
    assert call["hold"] == UPD_ID, "ступень не держит прежнее до фиксации набора"
    return bare(call["target"].tag)


def _refused_no_step(w, need: str) -> None:
    assert w.p.until(lambda: bool(w.scene.applies()) or any(a[1] != "accepted" for a in w.scene.acks()))
    assert w.scene.applies() == [], f"поставлено то, на что вставать нельзя: {w.scene.applies()}"
    assert w.scene.acks() == [(UPD_ID, "refused", "no_step")]
    assert bare(reasons.parse_reason("upd", w.scene.ack_bodies()[-1]["why"]).k) == need
    got = w.p.api.state()
    assert (got.state, got.why, got.need) == ("refused", "no_step", need)


# ── решение ступени: `updates` подставной ───────────────────────────────────
def _rules(w, *, pick: str | None, need: str = FLOOR, gates: dict[str, Gate] | None = None,
           listed: tuple[str, ...] = (STAND, LOW, FLOOR, WANT, ABOVE)) -> None:
    """Список выпусков; цель ставится только с `need`; ступень своей линии — `pick`; на прочие встать можно, если
    `gates` не говорит обратного."""
    said = {"v" + WANT: Gate(why="requires", need=need), **{"v" + v: g for v, g in (gates or {}).items()}}
    w.scene.releases = [release_ref(v) for v in listed]
    w.scene.updates.reset("gate").answer_with("gate", lambda target: said.get(target))
    w.scene.updates.reset("pick").answer_with("pick", lambda: None if pick is None else release_ref(pick))


def test_the_step_of_the_own_line_below_the_target_goes_first(w):
    _rules(w, pick=LOW)
    _order(w)
    assert _step(w) == LOW


@pytest.mark.parametrize("pick", [None, WANT, ABOVE, STAND], ids=["none", "the_target", "above_the_target", "installed"])
def test_without_a_step_between_it_is_the_minimum_itself(w, pick):
    """Ступени линии нет, она не ниже цели или не выше стоящего — шлюз встаёт на сам минимум."""
    _rules(w, pick=pick)
    _order(w)
    assert _step(w) == FLOOR


def test_a_step_the_gateway_cannot_take_is_replaced_by_the_minimum(w):
    _rules(w, pick=LOW, gates={LOW: Gate(why="generation", need="3")})
    _order(w)
    assert _step(w) == FLOOR


@pytest.mark.parametrize("gate", [Gate(why="generation", need="3"), Gate(why="line", need=LOW)],
                         ids=["generation", "line"])
def test_a_minimum_the_gateway_cannot_take_is_no_step(w, gate):
    """Ниже по цепочке ведёт только минимум: линия в отказе — не выпуск, на который вставать."""
    _rules(w, pick=None, gates={FLOOR: gate})
    _order(w)
    _refused_no_step(w, FLOOR)


def test_a_minimum_out_of_the_list_is_no_step(w):
    _rules(w, pick=None, listed=(STAND, LOW, WANT))
    _order(w)
    _refused_no_step(w, FLOOR)


@pytest.mark.parametrize("need", [WANT, ABOVE, STAND, BELOW], ids=["the_target", "above", "installed", "below"])
def test_a_minimum_not_between_the_installed_and_the_target_is_no_step(w, need):
    """Минимум не ниже цели увёл бы шлюз выше сервера, не выше стоящего — ничего не меняет или ведёт вниз."""
    _rules(w, pick=None, need=need, listed=(BELOW, STAND, LOW, FLOOR, WANT, ABOVE),
           gates={WANT: Gate(why="requires", need=need)})
    _order(w)
    _refused_no_step(w, need)


def test_minimums_that_point_at_each_other_are_no_step(w):
    """Описания выпусков противоречивы — отказ, а не бесконечный спуск."""
    _rules(w, pick=None, gates={FLOOR: Gate(why="requires", need=FLOOR)})
    _order(w)
    _refused_no_step(w, FLOOR)


# ── настоящие выпуски: `updates` шлюза над списком GitHub ───────────────────
@pytest.fixture
def gh(w, tmp_path):
    """Выпуски, проверку, выбор ступени и сверку цели отвечает настоящий модуль `updates` роли шлюза; ответ —
    подставной GitHub. Установка — по-прежнему сцена."""
    root = tmp_path / "updates"
    root.mkdir()
    st, p = updates_stand(root, w.mp, role="gateway", p=ports(root))
    st.start()
    for op in ("check", "releases", "pick", "gate"):
        w.scene.updates.reset(op).answer_with(op, getattr(st.api, op))
    installed_as(w.mp, w.scene, STAND)
    p.gh.add(STAND)
    return p.gh


def _withdraw(gh, version: str) -> None:
    (rel,) = [r for r in gh.releases if r["tag_name"] == "v" + version]
    rel.update(prerelease=True, name=f"v{version} — снят: DUMMY")


def test_the_gateway_reaches_the_target_through_the_minimum(w, gh):
    """Вся лестница одной командой: ступень, новый процесс, цель, «готово»; номер удержания — один."""
    gh.add(LOW)
    gh.add(WANT, requires=LOW)
    _order(w)
    assert _step(w) == LOW
    installed_as(w.mp, w.scene, LOW)
    p2 = restart(w.st, w.scene, w.p)
    p2.part.opened(SERVER)
    assert p2.until(lambda: len(w.scene.applies()) == 2), f"после ступени шлюз не пошёл к цели: {w.scene.acks()}"
    installed_as(w.mp, w.scene, WANT)
    p3 = restart(w.st, w.scene, p2)
    p3.part.opened(SERVER)
    assert p3.until(lambda: w.scene.acks()[-1][1] == "done"), w.scene.acks()
    p3.halt()
    assert [(bare(c["target"].tag), c["hold"]) for c in w.scene.applies()] == [(LOW, UPD_ID), (WANT, UPD_ID)]
    assert [(b["state"], bare(str(b["step"]))) for b in w.scene.ack_bodies()] == \
        [("accepted", LOW), ("accepted", WANT), ("done", WANT)]


def test_a_chain_of_minimums_starts_from_the_lowest(w, gh):
    gh.add(LOW)
    gh.add(FLOOR, requires=LOW)
    gh.add(WANT, requires=FLOOR)
    _order(w)
    assert _step(w) == LOW


@pytest.mark.parametrize("mark", ["withdrawn", "prerelease"])
def test_a_withdrawn_minimum_is_not_a_step(w, gh, mark):
    """Снятый и предварительный выпуск — не ступень вверх: шлюз остаётся на своём, сервер узнаёт причину."""
    gh.add(FLOOR, prerelease=mark == "prerelease")
    gh.add(WANT, requires=FLOOR)
    if mark == "withdrawn":
        _withdraw(gh, FLOOR)
    _order(w)
    _refused_no_step(w, FLOOR)


def test_a_withdrawn_minimum_is_replaced_by_the_next_release_of_the_line(w, gh):
    gh.add(LOW)
    gh.add(LOW_FIX)
    gh.add(WANT, requires=LOW)
    _withdraw(gh, LOW)
    _order(w)
    assert _step(w) == LOW_FIX


def test_a_release_above_the_target_does_not_hide_the_minimum(w, gh):
    """Выше цели вышел выпуск со своим недостижимым минимумом: ступень линии ведёт мимо цели, минимум цели — на
    месте."""
    gh.add(LOW)
    gh.add(WANT, requires=LOW)
    gh.add(FAR, requires=ABOVE)
    _order(w)
    assert _step(w) == LOW


def test_a_release_above_the_target_does_not_hide_the_chain_of_minimums(w, gh):
    gh.add(LOW)
    gh.add(FLOOR, requires=LOW)
    gh.add(WANT, requires=FLOOR)
    gh.add(FAR, requires=ABOVE)
    _order(w)
    assert _step(w) == LOW


def test_a_target_whose_minimum_is_not_published_is_no_step(w, gh):
    gh.add(WANT, requires=FLOOR)
    _order(w)
    _refused_no_step(w, FLOOR)
