"""Опрос счётчиков не идёт вдвоём: второй вызов ждёт конца первого и снимает свои показания уже после его записи.

Цена ошибки: такт опроса и опрос по требованию (кнопка, шаг переезда) читают одни и те же показания ядра от одной
базы и оба кладут прирост — трафик пользователя засчитан дважды, предел срабатывает раньше срока, второму серверу
пары уходит удвоенный расход.
"""
from __future__ import annotations

import threading

CEILING_S = 10.0          # потолок ожидания потока: срабатывает только при зависании, тест его не ждёт


def test_two_polls_at_once_count_the_growth_once_and_the_second_ends_after_the_first(w):
    p = w.user(700)
    d = w.dev(p)
    w.counters(d, 0, 0)
    w.poll()                                             # база
    w.counters(d, 600, 200)

    entered, release = threading.Event(), threading.Event()
    reads: list[str] = []
    real_show = w.wg._show

    def gated(iface: str):
        name = threading.current_thread().name
        reads.append(name)
        if name == "first" and not entered.is_set():
            entered.set()                                # первый опрос читает счётчики — и держится на воротах
            assert release.wait(CEILING_S), "ворота первого опроса не открыты"
        return real_show(iface)

    w.wg.api.reset("show").answer_with("show", gated)
    done: list[str] = []
    errors: list[BaseException] = []

    def run() -> None:
        try:
            w.poll()
            done.append(threading.current_thread().name)
        except BaseException as e:                       # noqa: BLE001 — отказ потока — провал теста
            errors.append(e)

    first = threading.Thread(target=run, name="first")
    second = threading.Thread(target=run, name="second")
    first.start()
    assert entered.wait(CEILING_S), "первый опрос не дошёл до чтения счётчиков"
    second.start()
    second.join(timeout=0.3)                             # потолок: дойти до чтения второй не должен вовсе
    assert "second" not in reads, "второй опрос читает счётчики, пока первый не кончился"
    assert second.is_alive(), "второй опрос кончился, не дождавшись первого"
    release.set()
    first.join(CEILING_S)
    second.join(CEILING_S)
    assert not first.is_alive() and not second.is_alive(), "опрос завис"
    assert errors == [], f"опрос в потоке отказал: {errors!r}"
    assert done == ["first", "second"], f"второй опрос вернулся раньше первого: {done}"
    assert w.month(d) == (600, 200), f"прирост за два одновременных опроса учтён не один раз: {w.month(d)}"
