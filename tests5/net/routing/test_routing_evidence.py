"""Улики несущего слота по счётчикам линка (`slots.link_state`): перезапуск — по сырым счётчикам ядра, прирост — за
вычетом байт канала конфигурации; пира нет — зонд.

Цена ошибки: в простое каждое служебное слово канала снижает разность «ядро минус канал», и как сырые она зовёт
зонд перезапуском каждый такт — строго периодический коннект наружу с адреса шлюза (сигнатура) и лишний расход;
обрезка разности нулём после переподъёма прячет трафик пользователей; нули вместо «пира нет» дают ложное «в порядке»
следующему пиру без зонда.
"""
from __future__ import annotations

from dataclasses import replace

from awgbot.agent.slots.model import LinkState

from ._make import FWMARK, ON, seen, slot, two

QUIET = {**ON, "app.routing.probe_seconds": 30, "app.routing.probe_idle_multiplier": 20}     # зонд в простое — 600 с


class Link:
    """Линк несущего слота 1: сырые счётчики ядра, счёт канала, есть ли пир."""

    def __init__(self, w) -> None:
        self.w = w
        self.rx = self.tx = self.ch_rx = self.ch_tx = 0
        self.peer = True
        w.slots._script.reset("link_state")
        w.slots.answer_with("link_state", self.state)

    def state(self, slot: int) -> LinkState:
        if int(slot) != 1:
            return self.w._link_state(slot)
        if not self.peer:
            return LinkState(handshake=None, rx=None, tx=None, channel_rx=self.ch_rx, channel_tx=self.ch_tx)
        return LinkState(handshake=self.w.clock.now().isoformat(), rx=self.rx, tx=self.tx, channel_rx=self.ch_rx,
                         channel_tx=self.ch_tx)

    def word(self, size: int = 300) -> None:
        """Одно слово канала от шлюза: счёт канала берёт накладные с запасом, ядро — настоящие."""
        self.ch_rx += size + 200
        self.ch_tx += 200
        self.rx += size + 110
        self.tx += 90


def _probes(w) -> int:
    return sum(1 for op, a in w.route.journal if op == "route.probe" and a["mark"] == FWMARK)


def _tick(w) -> None:
    w.tick("routing.liveness")
    w.clock.shift(seconds=31)


def _busy(w, link) -> None:
    """Пользователи ходят: прирост ответов — улика, зонд отодвинут на свой срок."""
    link.rx += 10_000_000
    link.tx += 1_000_000
    _tick(w)


def test_channel_words_in_the_quiet_do_not_call_a_probe_every_tick(make):
    w = two(make, settings=QUIET)
    link = Link(w)
    _busy(w, link)
    before = _probes(w)
    for _ in range(8):
        link.word()
        _tick(w)
    assert _probes(w) == before, f"простой со словами канала звал зонд {_probes(w) - before} раз из 8 тактов"
    assert w.rt.active().slot == 1


def test_a_large_channel_word_on_a_failing_link_is_not_users_traffic(make):
    # слово канала крупнее порога улики: не вычти его — рост приёма сошёл бы за ответы пользователям, и лежащий
    # наружу шлюз получил бы «в порядке» без зонда
    w = two(make, alive=(), settings=QUIET)
    link = Link(w)
    _tick(w)
    assert w.rt.active().slot == 1 and w.rt.slot(1).verdict != "ok"
    before = _probes(w)
    link.word(12_000)
    _tick(w)
    assert w.rt.slot(1).verdict != "ok", "слово канала засчитано трафиком пользователей"
    assert _probes(w) == before, "простой без улик звал зонд раньше срока"


def test_a_restart_of_the_link_is_probed_and_the_users_traffic_after_it_counts_at_once(make):
    w = two(make, settings=QUIET)
    link = Link(w)
    link.ch_rx = 20_000_000
    link.rx, link.tx = 30_000_000, 5_000_000
    _busy(w, link)
    before = _probes(w)
    link.rx, link.tx = 1_000, 1_000                     # линк переподнят: счётчики ядра с нуля, счёт канала — нет
    _tick(w)
    assert _probes(w) == before + 1, "перезапуск линка не проверен зондом"
    link.rx += 5_000_000                                # ответы пользователям — меньше счёта канала за жизнь
    link.tx += 1_000_000
    _tick(w)
    assert _probes(w) == before + 1, "трафик пользователей после переподъёма не засчитан уликой"


def test_no_peer_then_a_peer_with_counters_is_not_ok_without_a_probe(make):
    w = two(make, settings=QUIET)
    link = Link(w)
    _busy(w, link)
    link.peer = False
    before = _probes(w)
    _tick(w)
    assert _probes(w) == before + 1, "линк без пира не проверен зондом"
    link.peer = True
    link.rx, link.tx = 50_000_000, 5_000_000            # новый пир со своими счётчиками
    _tick(w)
    assert _probes(w) == before + 2, "счётчики нового пира засчитаны приростом от прежнего замера"


class Dark(Link):
    """Линк, который может молчать: рукопожатия нет, пир и счётчики на месте."""

    def __init__(self, w) -> None:
        super().__init__(w)
        self.dark = False

    def state(self, slot: int) -> LinkState:
        got = super().state(slot)
        return replace(got, handshake=None) if int(slot) == 1 and self.dark else got


def _lone(make, *, up: bool):
    """Один шлюз, сервер перезагружен: память зондов пуста; `up` — поднялся ли линк к первому замеру."""
    w = two(make, settings=QUIET)
    w.slot_list = [slot(1)]
    link = Dark(w)
    w.restart()
    w.route.alive = {1} if up else set()
    link.dark = not up
    return w, link


def test_a_link_that_came_up_after_the_first_probe_is_probed_at_once(make):
    """Перезагрузка сервера: первый зонд ушёл раньше рукопожатия. Не перемерь его — неудача живёт до срока зонда в
    простое, маркировка гаснет, и РФ-доступ лежит минуты при живом шлюзе."""
    w, link = _lone(make, up=False)
    _tick(w)
    assert w.rt.slot(1).verdict == "down"
    w.route.alive, link.dark = {1}, False
    before = _probes(w)
    _tick(w)
    assert _probes(w) == before + 1 and w.rt.slot(1).verdict == "ok"
    for _ in range(4):
        _tick(w)
    assert _probes(w) == before + 1, "удачный зонд повторяется раньше срока"
    assert not seen(w, "evt_regionalRouting_unavailable"), "живой шлюз объявлен молчащим"


def test_a_link_that_is_back_but_has_no_way_out_is_probed_once(make):
    w, link = _lone(make, up=False)
    _tick(w)
    link.dark = False                                   # связь есть, наружу не ходит
    before = _probes(w)
    for _ in range(5):
        _tick(w)
    assert _probes(w) == before + 2, "зонд без выхода наружу — две попытки один раз, не каждый такт"
    assert w.rt.slot(1).verdict == "path"


def test_a_silence_after_a_good_probe_asks_no_probe_when_it_ends(make):
    w, link = _lone(make, up=True)
    _tick(w)
    before = _probes(w)
    link.dark = True
    _tick(w)
    assert w.rt.slot(1).verdict == "down"
    link.dark = False
    _tick(w)
    assert _probes(w) == before and w.rt.slot(1).verdict == "ok"


def test_a_link_that_stays_silent_is_not_probed_every_tick(make):
    w, link = _lone(make, up=False)
    _tick(w)
    before = _probes(w)
    for _ in range(5):
        _tick(w)
    assert _probes(w) == before and w.rt.slot(1).verdict == "down"
