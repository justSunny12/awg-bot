"""Эпизод: пользователи второго сервера ходят через мои шлюзы (`reserve/rfpeer`, такт по её `st.rfp.use`): начало и
конец событиями, объём дельтами счётчиков транзита по поколению таблицы, ресурс экрана.

Цена ошибки: «через твои шлюзы ходят пользователи второго сервера» на каждом такте или после каждого перезапуска —
шум у администратора; конец эпизода без объёма или с отрицательным объёмом после перезагрузки хоста — итог, которому
нельзя верить; новый эпизод, склеенный с прежним, — объём и момент «с какого» неверны; итог, сказанный дважды или ни
разу, — администратор не знает, закончилось ли.
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.rfpeer.model import REASSERT_TICKS
from tests5.reserve.rfpeer import _make as M
from tests5.reserve.rfpeer._make import PEER

IN_USE = "evt_reserveSwitch_rf_peer_in_use"
DONE = "evt_reserveSwitch_rf_peer_done"


@pytest.fixture
def rig(tmp_path) -> M.Rig:
    return M.make(tmp_path)


def _start(rig: M.Rig) -> str:
    use = rig.clock.moment()
    rig.peer_says(use=use)
    rig.tick()
    return use


def test_the_episode_start_is_told_once(rig):
    use = _start(rig)
    (ev,) = rig.emitted(IN_USE)
    assert ev.fields["peer"] == PEER and ev.fields["since"] == use, "начало эпизода не о том эпизоде"
    rig.clock.shift(minutes=5)
    rig.tick(REASSERT_TICKS + 2)
    assert len(rig.emitted(IN_USE)) == 1, "начало эпизода сказано повторно"
    assert rig.emitted(DONE) == []


def test_the_peers_episode_does_not_change_my_st(rig):
    """`st.rfp.use` — мой факт пользования её шлюзами; её эпизод через мои его не меняет и `st` заново не говорит
    (как в 4.2.0)."""
    rig.tick()
    said = rig.st_said()
    _start(rig)
    part = rig.rf.st_part()
    assert part is not None and part.use == "", "её эпизод прочитан как мой"
    assert rig.st_said() == said


def test_a_restart_inside_the_episode_does_not_repeat_the_start(rig):
    _start(rig)
    rig.rebuild()
    rig.tick(2)
    assert len(rig.emitted(IN_USE)) == 1, "перезапуск повторил «ходят через твои шлюзы»"


def test_no_episode_no_notice(rig):
    rig.tick(REASSERT_TICKS + 1)
    assert rig.emitted(IN_USE) == [] and rig.emitted(DONE) == []


def test_the_episode_end_tells_the_volume_once(rig):
    rig.set(rig.transit, "rf_transit", (100, 1000, "g1"))
    use = _start(rig)
    rig.set(rig.transit, "rf_transit", (300, 5000, "g1"))
    rig.clock.shift(minutes=30)
    rig.peer_says(use="")
    rig.tick()
    (ev,) = rig.emitted(DONE)
    assert ev.fields["peer"] == PEER and ev.fields["since"] == use
    assert (ev.fields["up"], ev.fields["down"]) == (200, 4000), "объём не по дельтам счётчиков или «↑» и «↓» перепутаны"
    rig.tick(REASSERT_TICKS + 1)
    assert len(rig.emitted(DONE)) == 1, "итог эпизода сказан дважды"


def test_a_reboot_inside_the_episode_keeps_the_volume_before_it(rig):
    """Поколение таблицы сменилось (перезагрузка, сброс правил) — счётчики с нуля, объём до неё не теряется и не
    уходит в минус."""
    rig.set(rig.transit, "rf_transit", (100, 1000, "g1"))
    _start(rig)
    rig.set(rig.transit, "rf_transit", (150, 1500, "g1"))
    rig.tick(REASSERT_TICKS)
    rig.set(rig.transit, "rf_transit", (20, 30, "g2"))
    rig.tick(REASSERT_TICKS)
    rig.peer_says(use="")
    rig.tick()
    (ev,) = rig.emitted(DONE)
    up, down = ev.fields["up"], ev.fields["down"]
    assert up >= 0 and down >= 0, "отрицательный объём после перезагрузки"
    assert (up, down) == (70, 530), "объём до перезагрузки потерян или посчитан дважды"


def test_counters_without_a_generation_change_are_the_plain_difference(rig):
    rig.set(rig.transit, "rf_transit", (10, 20, "g1"))
    _start(rig)
    for step in range(1, 4):
        rig.set(rig.transit, "rf_transit", (10 + step * 5, 20 + step * 50, "g1"))
        rig.tick(REASSERT_TICKS)
    rig.peer_says(use="")
    rig.tick()
    (ev,) = rig.emitted(DONE)
    assert (ev.fields["up"], ev.fields["down"]) == (15, 150)


def test_another_start_moment_ends_the_old_episode_and_starts_a_new_one(rig):
    first = _start(rig)
    rig.clock.shift(minutes=10)
    second = rig.clock.moment()
    rig.peer_says(use=second)
    rig.tick()
    assert [e.fields["since"] for e in rig.emitted(DONE)] == [first], "прежний эпизод не закрыт итогом"
    assert [e.fields["since"] for e in rig.emitted(IN_USE)] == [first, second], "новый эпизод не начат"


def test_the_view_carries_the_episode_and_the_offer(rig):
    rig.set(rig.transit, "rf_transit", (0, 0, "g1"))
    use = _start(rig)
    view = rig.rf.view()
    assert view.peer_since == use, "экран не знает, с какого момента её пользователи ходят через мои"
    assert view.offer is True
    rig.peer_says(use="")
    rig.tick()
    assert rig.rf.view().peer_since is None
