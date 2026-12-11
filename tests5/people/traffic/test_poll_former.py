"""Опрос трафика читает интерфейсы, на которых живут записи (основной и окно переезда), а не прежний основной после
финала переезда: тот не интерфейс сервера, а хвост к уборке.

Цена ошибки: каждые пять минут опрос спрашивает службу хоста о погашенном интерфейсе по имени (заводя у неё его
модель из оставшегося конфига заново) и пишет предупреждение в журнал на каждый такт.
"""
from __future__ import annotations

from ._make import FORMER, MAIN, NEXT


def test_the_poll_reads_the_main_and_the_window_but_not_the_former_main(w):
    w.wg.moving = w.wg.former = True
    w.poll()
    asked = {str(c["iface"]) for c in w.wg.api.calls_of("show")}
    assert FORMER not in asked and asked == {MAIN, NEXT}, f"опрос читал не те интерфейсы: {sorted(asked)}"
