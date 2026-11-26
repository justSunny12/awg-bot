"""Оборот стороны кандидата своей линии (`QBackSide.due`) не ждёт замка входов: пока такт стоит в канале
конфигурации своего шлюза, оборот из другого потока возвращается, ничего не сделав; после такта — делает оборот."""
from __future__ import annotations

import threading
from pathlib import Path

from tests5.reserve.qback._side import make

WAIT_S = 30


def test_the_turn_does_not_wait_for_a_tick_standing_in_the_gateway_channel(tmp_path: Path) -> None:
    """Цена ошибки: такт стоит в `OwnGw.say` под замком входов, оборот долгой задачи ждёт его — вместе с ним стоят
    ответчик проб и срок машины лидера."""
    rig = make(tmp_path)
    entered, release = threading.Event(), threading.Event()
    failed: list[BaseException] = []

    def hold() -> None:
        if threading.current_thread().name == "ticking" and not release.is_set():
            entered.set()
            release.wait(WAIT_S)

    def tick() -> None:
        try:
            rig.side.tick()
        except BaseException as e:                       # noqa: BLE001 — исход потока сверяет тест
            failed.append(e)

    rig.hooks["gw.say"] = hold
    ticking = threading.Thread(target=tick, name="ticking", daemon=True)
    ticking.start()
    try:
        assert entered.wait(WAIT_S), "такт не дошёл до слова своему шлюзу"
        before = (len(rig.asked), len(rig.log), len(rig.sent))
        turning = threading.Thread(target=rig.side.due, name="turning", daemon=True)
        turning.start()
        turning.join(WAIT_S)
        assert not turning.is_alive(), "оборот ждал замка входов, пока такт стоял в канале"
        assert (len(rig.asked), len(rig.log), len(rig.sent)) == before, "оборот без замка шагов не делал"
    finally:
        release.set()
        ticking.join(WAIT_S)
    assert not ticking.is_alive() and failed == []
    asked = len(rig.asked)
    rig.side.due()
    assert len(rig.asked) > asked, "после такта оборот делает сверку"
