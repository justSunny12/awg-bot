"""Внеочередной опрос (`traffic.poll_now`) — то же тело, что такт опроса: отметки связи, прирост, пределы; опрос
моложе порога не повторяется.

Цена ошибки: переезд перед завершением перечитывает связь своей копией чтения — отметки расходятся с тактом, а
переехавшее только что устройство называется среди тех, кто перестанет работать; внеочередной опрос рядом с тактом
кладёт один прирост дважды — предел срабатывает раньше срока; опрос записал расход, а исчерпанный предел не закрыл
устройство до следующего такта; листание страниц плана гоняет опрос службы хоста на каждое нажатие.
"""
from __future__ import annotations

import threading

from awgbot.agent.traffic._poll import FRESH_S

from ._make import GB, moment

CEILING_S = 10.0          # потолок ожидания потока: срабатывает только при зависании, тест его не ждёт


def _extra(w) -> None:
    with w.admin_acts():
        w.traffic.poll_now()


def _shows(w) -> int:
    return len(w.wg.api.calls_of("show"))


def _after_threshold(w) -> None:
    w.clock.shift(seconds=FRESH_S + 1)


def test_the_extra_poll_writes_the_handshake_and_the_growth_like_the_tick(w):
    p = w.user(700)
    d = w.dev(p)
    w.counters(d, 0, 0)
    w.poll()                                             # база
    _after_threshold(w)
    hs = moment(w.clock.now())
    w.counters(d, 600, 200, hs)
    _extra(w)
    assert {h.device: h.at for h in w.traffic.handshakes([d])} == {d: hs}, "внеочередной опрос не записал связь"
    assert w.month(d) == (600, 200), "внеочередной опрос не положил прирост в месяц"


def test_the_extra_poll_checks_the_limits_like_the_tick(w):
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.traffic.limit_device_put(d, GB)
    w.counters(d, 0, 0)
    w.poll()
    _after_threshold(w)
    w.counters(d, 2 * GB, 0)
    _extra(w)
    assert "traffic_device" in w.reasons(d), "исчерпанный предел не закрыл устройство внеочередным опросом"


def test_a_second_extra_poll_within_the_threshold_does_not_ask_the_host(w):
    p = w.user(700)
    d = w.dev(p)
    w.counters(d, 0, 0)
    _extra(w)                                            # опроса не было — опрашивает
    n = _shows(w)
    assert n > 0
    w.counters(d, 600, 200)
    w.clock.shift(seconds=FRESH_S - 1)
    _extra(w)
    assert _shows(w) == n, "внеочередной опрос в пределах порога снова спросил службу хоста"
    assert w.month(d) == (0, 0)
    w.clock.shift(seconds=2)
    _extra(w)
    assert _shows(w) > n, "после порога внеочередной опрос не опросил"
    assert w.month(d) == (600, 200)


def test_the_extra_poll_beside_the_tick_counts_the_growth_once(w):
    """Внеочередной опрос первым снимает меньшее показание и держится; такт за ним видит большее. Без общего замка
    такт записал бы большее как базу, а внеочередной следом — меньшее, и прирост лёг бы дважды."""
    p = w.user(700)
    d = w.dev(p)
    w.counters(d, 0, 0)
    w.poll()
    _after_threshold(w)
    w.counters(d, 600, 200)

    entered, release = threading.Event(), threading.Event()
    reads: list[str] = []
    real_show = w.wg._show

    def gated(iface: str):
        name = threading.current_thread().name
        got = real_show(iface)
        reads.append(name)
        if name == "extra" and not entered.is_set():
            entered.set()                                # внеочередной снял 600 — и держится на воротах
            assert release.wait(CEILING_S), "ворота внеочередного опроса не открыты"
        return got

    w.wg.api.reset("show").answer_with("show", gated)
    errors: list[BaseException] = []

    def run(fn) -> None:
        try:
            fn()
        except BaseException as e:                       # noqa: BLE001 — отказ потока — провал теста
            errors.append(e)

    extra = threading.Thread(target=run, args=(lambda: _extra(w),), name="extra")
    tick = threading.Thread(target=run, args=(w.poll,), name="tick")
    extra.start()
    assert entered.wait(CEILING_S), "внеочередной опрос не дошёл до чтения счётчиков"
    w.counters(d, 900, 300)                              # такт увидит большее показание
    tick.start()
    tick.join(timeout=0.3)                               # потолок: дойти до чтения такт не должен вовсе
    release.set()
    extra.join(CEILING_S)
    tick.join(CEILING_S)
    assert not tick.is_alive() and not extra.is_alive(), "опрос завис"
    assert errors == [], f"опрос в потоке отказал: {errors!r}"
    assert reads[0] == "extra" and "tick" in reads
    assert w.month(d) == (900, 300), f"прирост такта и внеочередного опроса учтён не один раз: {w.month(d)}"
