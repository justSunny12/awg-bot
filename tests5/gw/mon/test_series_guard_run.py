"""Упавшая обвязка с самоперезапуском: красная `guard` пропадает на время каждого нового прогона (прогон идёт —
не «не удался») и возвращается, когда он снова падает. Взведённая тревога обвязки от этого не повторяется и
отбоем не сменяется: отбой ждёт серии нормы, а не одного такта.

Цена ошибки: при обвязке, падающей раз в минуту, — тревога и отбой по кругу на каждом такте, заставшем прогон."""
from __future__ import annotations

from awgbot.agent.gw.model import Note

from ._make import ARMED, ack, chk, mon_stand, tick, warm

ALARM = "evt_gateway_plumbing_broken"
RED = (chk("guard", False, note=Note("failed", names=("awg-link-gw.service",))), chk("chains", True),
       chk("ip_forward", True))
RUNNING = (chk("chains", True), chk("ip_forward", True))       # прогон идёт: строки `guard` нет


def test_a_gateway_not_connected_yet_raises_no_alarm_and_counts_nothing(tmp_path):
    """Обвязки до подключения нет: тревога дождалась бы его в очереди и пришла бы вслед за «✅ подключён». Серия считается
    с подключения."""
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    scene.checks, scene.connected = RED, False
    for _ in range(scene.streak * 2):
        tick(st, scene)
    assert st.events.kinds() == []
    scene.connected = True
    for _ in range(scene.streak - 1):
        tick(st, scene)
    assert st.events.kinds() == [], "засчитаны замеры до подключения"
    tick(st, scene)
    assert [k for k, _ in st.events.kinds()] == [ALARM]


def test_a_guard_line_gone_for_one_run_neither_repeats_nor_clears_the_armed_plumbing_alarm(tmp_path):
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    scene.checks = RED
    for _ in range(scene.streak):
        tick(st, scene)
    assert [k for k, _ in st.events.kinds()] == [ALARM], st.events.kinds()
    ack(st, ARMED, ALARM, "", dict(st.events.of(ALARM)[-1].fields))
    st.events.clear()
    for checks in (RUNNING, RED, RUNNING, RED, RED, RUNNING, RED):
        scene.checks = checks
        tick(st, scene)
    assert st.events.kinds() == [], "прогон обвязки посреди отказа дал повтор тревоги или отбой"
